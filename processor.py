"""
processor.py
------------
Core image-processing pipeline and batch runner for the KNEC Passport
Photo Processor.

Each of the three main steps -- background removal, passport resize/crop,
and file-size compression -- can be independently switched on or off via
ProcessingSettings, so a batch can do any combination (e.g. compression
only, background removal only, all three, etc).

Pipeline per image (steps skipped per ProcessingSettings):
    1. Load image, correct EXIF rotation.
    2. [optional] Remove background; replace with solid white/light-blue,
       or keep it transparent (PNG output).
    3. [optional] Detect the largest face with MediaPipe and crop into
       passport proportions (face centred, eyes ~1/3 from top, small
       margin above the hair, shoulders visible, chin/hair never cut),
       then resize to the exact target dimensions.
    4. [optional] Compress to the chosen file-size limit. If skipped,
       saves at a fixed high quality instead.
    5. Save to the output folder (as .png if the final image is
       transparent, otherwise under the original filename).

Runs inside a worker thread (see gui.py) so the GUI never freezes.
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import numpy as np
from PIL import Image

from background import apply_solid_background, process_background, remove_background
from face import DetectedFace, FaceDetector
from jpeg_compression import compress_to_target
from utils import (
    discover_images,
    format_time,
    load_image_with_exif_rotation,
    make_output_subfolder,
    setup_logger,
)

# Preset passport photo sizes (width, height) in pixels.
PASSPORT_SIZES: Dict[str, Tuple[int, int]] = {
    "413x531": (413, 531),
    "300x400": (300, 400),
    "600x600": (600, 600),
}

# Preset compression targets in bytes.
COMPRESSION_TARGETS: Dict[str, int] = {
    "100 KB": 100 * 1024,
    "200 KB": 200 * 1024,
    "300 KB": 300 * 1024,
    "500 KB": 500 * 1024,
    "1 MB": 1024 * 1024,
}

# Empirical constants for estimating crown (hair top) and chin position from
# the MediaPipe face bounding box + eye level, since the raw bbox typically
# spans roughly eyebrows-to-mouth rather than true hair-to-chin.
CROWN_OFFSET_FACTOR = 0.45   # extra height above bbox top, in units of bbox height
CHIN_OFFSET_FACTOR = 1.15    # bbox bottom * this factor approximates chin

# Target proportion of the final frame height occupied by crown-to-chin.
HEAD_HEIGHT_RATIO = 0.75
# Where the eye line should sit, as a fraction of frame height from the top.
EYE_LINE_RATIO = 1 / 3

# Extra breathing room reserved above the estimated crown/hair line, as a
# fraction of head_height. Without this, the crop-growth logic only grows
# the frame *just enough* to avoid cropping the hair, which can land with
# effectively zero margin above it (hair touching the top edge). This
# constant guarantees real headroom regardless of face proportions.
CROWN_MARGIN_RATIO = 0.06


@dataclass
class ProcessingSettings:
    """All user-chosen options for a single batch run."""

    input_dir: Path
    output_dir: Path
    background: str = "white"          # "white" or "light_blue"
    target_size: Tuple[int, int] = (413, 531)
    compression_bytes: int = 200 * 1024


@dataclass
class ProcessingResult:
    """Summary statistics returned once a batch run completes."""

    total: int = 0
    successful: int = 0
    skipped: int = 0
    failed: int = 0
    elapsed_seconds: float = 0.0


@dataclass
class ProgressUpdate:
    """A single progress event sent to the GUI thread."""

    current_index: int
    total: int
    current_filename: str
    estimated_remaining_seconds: float


ProgressCallback = Callable[[ProgressUpdate], None]
LogCallback = Callable[[str], None]


def _estimate_head_bounds(face: DetectedFace) -> Tuple[float, float]:
    """Estimate crown (hair top) and chin y-coordinates in pixels from a
    detected face's bounding box and eye level."""
    crown_y = face.y - face.height * CROWN_OFFSET_FACTOR
    chin_y = face.y + face.height * CHIN_OFFSET_FACTOR
    return crown_y, chin_y


def crop_passport(
    image: Image.Image,
    face: DetectedFace,
    background: str,
    target_w: int,
    target_h: int,
) -> Image.Image:
    """Crop ``image`` into passport-photo proportions around the detected
    face, then resize to exactly (target_w, target_h).

    The crop frame is computed so that:
      - the face is horizontally centred,
      - the eye line sits at roughly 1/3 from the top of the frame,
      - there is a small margin above the hair (crown never cropped),
      - the chin is never cropped and shoulders remain visible,
      - the frame matches the requested aspect ratio exactly.

    Any part of the computed frame that falls outside the source image is
    filled with the chosen solid background colour, since the background
    has already been replaced with a uniform colour in an earlier pipeline
    step -- this avoids distortion or awkward re-cropping near edges.
    """
    from background import BACKGROUND_COLORS

    img_w, img_h = image.size
    crown_y, chin_y = _estimate_head_bounds(face)
    head_height = max(1.0, chin_y - crown_y)

    # Reserve a small buffer above the estimated crown so the frame never
    # ends up touching the hair with zero margin (see CROWN_MARGIN_RATIO).
    crown_y -= head_height * CROWN_MARGIN_RATIO

    aspect_ratio = target_w / target_h
    frame_height = head_height / HEAD_HEIGHT_RATIO
    frame_width = frame_height * aspect_ratio

    # Ensure the frame is never narrower than the face itself plus a small
    # margin (covers cases with a very flat/short estimated head height).
    min_frame_width = face.width * 1.6
    if frame_width < min_frame_width:
        frame_width = min_frame_width
        frame_height = frame_width / aspect_ratio

    eye_y = face.eye_level_y
    frame_top = eye_y - frame_height * EYE_LINE_RATIO
    frame_bottom = frame_top + frame_height

    # Guarantee hair/crown and chin are not cropped; expand the frame
    # (keeping aspect ratio) if the initial placement would cut either.
    needs_growth = False
    if crown_y < frame_top:
        needs_growth = True
    if chin_y > frame_bottom:
        needs_growth = True

    if needs_growth:
        required_height = max(
            frame_height,
            (eye_y - crown_y) / EYE_LINE_RATIO,
            (chin_y - eye_y) / (1 - EYE_LINE_RATIO),
        )
        frame_height = required_height
        frame_width = frame_height * aspect_ratio
        frame_top = eye_y - frame_height * EYE_LINE_RATIO
        frame_bottom = frame_top + frame_height

    frame_left = face.center_x - frame_width / 2
    frame_right = frame_left + frame_width

    # Build the output canvas, filling with the background colour, then
    # paste in whatever portion of the source image overlaps the frame.
    color = BACKGROUND_COLORS.get(background, BACKGROUND_COLORS["white"])
    canvas = Image.new("RGB", (int(round(frame_width)), int(round(frame_height))), color)

    src_left = max(0, int(round(frame_left)))
    src_top = max(0, int(round(frame_top)))
    src_right = min(img_w, int(round(frame_right)))
    src_bottom = min(img_h, int(round(frame_bottom)))

    if src_right > src_left and src_bottom > src_top:
        region = image.crop((src_left, src_top, src_right, src_bottom))
        dest_x = src_left - int(round(frame_left))
        dest_y = src_top - int(round(frame_top))
        canvas.paste(region, (dest_x, dest_y))

    return canvas.resize((target_w, target_h), Image.LANCZOS)


def _jpeg_output_path(source_path: Path, output_dir: Path) -> Path:
    """Return a collision-safe .jpg path for bytes encoded as JPEG."""
    filename = (
        source_path.name
        if source_path.suffix.lower() in {".jpg", ".jpeg"}
        else f"{source_path.stem}.jpg"
    )
    candidate = output_dir / filename
    index = 2
    while candidate.exists():
        candidate = output_dir / f"{Path(filename).stem}_{index}.jpg"
        index += 1
    return candidate


class BatchProcessor:
    """Orchestrates a full batch run over every supported image in the
    input folder, reporting progress and writing a processing log."""

    def __init__(
        self,
        settings: ProcessingSettings,
        progress_callback: Optional[ProgressCallback] = None,
        log_callback: Optional[LogCallback] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        self.settings = settings
        self.progress_callback = progress_callback
        self.log_callback = log_callback
        self.stop_event = stop_event or threading.Event()
        self._face_detector: Optional[FaceDetector] = None

    def _emit_log(self, logger, message: str) -> None:
        logger.info(message)
        if self.log_callback:
            self.log_callback(message)

    def process_single(self, path: Path, output_dir: Path, logger) -> str:
        """Process a single image end-to-end. Returns one of
        "success", "skipped", or "failed". Never raises -- all errors are
        caught, logged, and treated as a skip so the batch keeps going."""
        try:
            image = load_image_with_exif_rotation(path)
        except Exception as exc:  # noqa: BLE001 - must never crash the batch
            self._emit_log(logger, f"{path.name} | FAILED | Could not open image: {exc}")
            return "failed"

        try:
            image = process_background(image, self.settings.background)
        except Exception as exc:  # noqa: BLE001
            self._emit_log(logger, f"{path.name} | FAILED | Background removal error: {exc}")
            return "failed"

        try:
            # Detect on a bounded preview, then map face coordinates back
            # to the original image to avoid huge temporary NumPy buffers.
            detect_image = image.copy()
            detect_image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            scale_x = image.width / detect_image.width
            scale_y = image.height / detect_image.height
            image_np = np.asarray(detect_image)
            assert self._face_detector is not None
            face = self._face_detector.detect_largest(image_np)
            if face is not None and (scale_x != 1.0 or scale_y != 1.0):
                face = DetectedFace(
                    x=round(face.x * scale_x), y=round(face.y * scale_y),
                    width=max(1, round(face.width * scale_x)),
                    height=max(1, round(face.height * scale_y)),
                    left_eye=(round(face.left_eye[0] * scale_x), round(face.left_eye[1] * scale_y)),
                    right_eye=(round(face.right_eye[0] * scale_x), round(face.right_eye[1] * scale_y)),
                )
        except Exception as exc:  # noqa: BLE001
            self._emit_log(logger, f"{path.name} | FAILED | Face detection error: {exc}")
            return "failed"

        if face is None:
            self._emit_log(logger, f"{path.name} | SKIPPED | No face detected")
            return "skipped"

        try:
            target_w, target_h = self.settings.target_size
            cropped = crop_passport(
                image, face, self.settings.background, target_w, target_h
            )
        except Exception as exc:  # noqa: BLE001
            self._emit_log(logger, f"{path.name} | FAILED | Cropping error: {exc}")
            return "failed"

        try:
            result = compress_to_target(cropped, self.settings.compression_bytes)
            output_path = _jpeg_output_path(path, output_dir)
            with open(output_path, "wb") as fh:
                fh.write(result.data)
        except Exception as exc:  # noqa: BLE001
            self._emit_log(logger, f"{path.name} | FAILED | Save/compression error: {exc}")
            return "failed"

        note = " (downscaled to meet size target)" if result.downscaled else ""
        self._emit_log(
            logger,
            f"{path.name} | SUCCESS | quality={result.quality} "
            f"size={result.size_bytes}B{note}",
        )
        return "success"

    def run(self) -> ProcessingResult:
        start_time = time.monotonic()
        output_dir = make_output_subfolder(self.settings.input_dir, self.settings.output_dir)
        logger = setup_logger(output_dir / "processing.log")

        files = discover_images(self.settings.input_dir)
        total = len(files)
        result = ProcessingResult(total=total)

        if total == 0:
            self._emit_log(logger, "No supported images (.jpg/.jpeg/.png) found in input folder.")
            result.elapsed_seconds = time.monotonic() - start_time
            return result

        self._face_detector = FaceDetector()
        try:
            for index, path in enumerate(files, start=1):
                if self.stop_event.is_set():
                    self._emit_log(logger, "Processing stopped by user.")
                    break

                status = self.process_single(path, output_dir, logger)
                if status == "success":
                    result.successful += 1
                elif status == "skipped":
                    result.skipped += 1
                else:
                    result.failed += 1

                if self.progress_callback:
                    elapsed = time.monotonic() - start_time
                    avg_per_file = elapsed / index
                    remaining = avg_per_file * (total - index)
                    self.progress_callback(
                        ProgressUpdate(
                            current_index=index,
                            total=total,
                            current_filename=path.name,
                            estimated_remaining_seconds=remaining,
                        )
                    )
        finally:
            self._face_detector.close()
            self._face_detector = None

        result.elapsed_seconds = time.monotonic() - start_time
        self._emit_log(
            logger,
            f"Batch complete | processed={result.successful + result.skipped + result.failed} "
            f"successful={result.successful} skipped={result.skipped} failed={result.failed} "
            f"time={format_time(result.elapsed_seconds)}",
        )
        return result