"""
face.py
-------
Face detection using Google MediaPipe (NOT OpenCV Haar Cascades, per spec).

MediaPipe removed the old ``mp.solutions.face_detection`` API in favour of
the newer "Tasks" API (``mediapipe.tasks.python.vision.FaceDetector``)
starting with the 0.10.31+ wheel builds. This module wraps that new API but
keeps the exact same public interface (``DetectedFace``, ``FaceDetector``
with ``detect_largest`` / ``close``) so nothing else in the app needs to
change.

The Tasks API requires a small (~230 KB) .tflite model file on disk. This
module looks for it in, in order:
  1. An ``assets/blazeface_short_range.tflite`` next to the application
     (so it can be bundled into a PyInstaller build with no internet
     needed at all on the target machine).
  2. A cached copy at ``~/.knec_passport_processor/models/``.
  3. If neither exists, it is downloaded once from Google's official model
     hub and cached at (2) for all future runs.
"""

from __future__ import annotations

import sys
import urllib.request
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

# MediaPipe is imported only when a batch starts, not during web startup.
mp = None
BaseOptions = None
_MPFaceDetector = None
FaceDetectorOptions = None
RunningMode = None
_mediapipe_import_attempted = False


MODEL_FILENAME = "blaze_face_short_range.tflite"
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_detector/"
    "blaze_face_short_range/float16/1/blaze_face_short_range.tflite"
)
CACHE_DIR = Path.home() / ".knec_passport_processor" / "models"


def _bundled_asset_dir() -> Path:
    """Return the ``assets/`` directory next to the running application,
    whether running as a plain script or a PyInstaller-frozen .exe."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parent
    return base / "assets"


def _ensure_model_path() -> Path:
    """Locate the face-detector .tflite model, downloading it once to a
    local cache if it isn't bundled or already cached. Raises RuntimeError
    with an actionable message if it cannot be found or downloaded."""
    bundled = _bundled_asset_dir() / MODEL_FILENAME
    if bundled.is_file():
        return bundled

    cached = CACHE_DIR / MODEL_FILENAME
    if cached.is_file():
        return cached

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = cached.with_suffix(".tmp")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp_path)
        tmp_path.replace(cached)
        return cached
    except (urllib.error.URLError, OSError) as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            "Could not download the face detection model file "
            f"('{MODEL_FILENAME}'). This is a ~230 KB one-time download "
            f"from {MODEL_URL} and requires an internet connection the "
            "first time the app runs.\n\n"
            f"If this computer has no internet access, download that file "
            f"on another computer and place it at:\n{cached}\n"
            f"(or inside an 'assets' folder next to the app).\n\n"
            f"Original error: {exc}"
        ) from exc


@dataclass
class DetectedFace:
    """A single detected face, in pixel coordinates of the source image."""

    x: int
    y: int
    width: int
    height: int
    left_eye: Tuple[int, int]
    right_eye: Tuple[int, int]

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2

    @property
    def eye_level_y(self) -> float:
        return (self.left_eye[1] + self.right_eye[1]) / 2


class FaceDetector:
    """Thin, reusable wrapper around MediaPipe's Tasks-API FaceDetector.

    Uses the BlazeFace short-range model in single-image (IMAGE) running
    mode, which matches how the batch processor calls it (one still photo
    at a time).
    """

    def __init__(self, min_detection_confidence: float = 0.5) -> None:
        global mp, BaseOptions, _MPFaceDetector, FaceDetectorOptions, RunningMode
        global _mediapipe_import_attempted
        if not _mediapipe_import_attempted:
            _mediapipe_import_attempted = True
            try:
                import mediapipe as _mp
                from mediapipe.tasks.python import BaseOptions as _BaseOptions
                from mediapipe.tasks.python.vision import (
                    FaceDetector as _Detector,
                    FaceDetectorOptions as _Options,
                    RunningMode as _RunningMode,
                )
                mp, BaseOptions = _mp, _BaseOptions
                _MPFaceDetector = _Detector
                FaceDetectorOptions, RunningMode = _Options, _RunningMode
            except ImportError as exc:
                raise ImportError(
                    "mediapipe is not installed. Install it with "
                    "'pip install mediapipe' to enable face detection."
                ) from exc
        if mp is None or _MPFaceDetector is None:
            raise ImportError("MediaPipe face detection is unavailable.")
        model_path = _ensure_model_path()
        options = FaceDetectorOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)),
            running_mode=RunningMode.IMAGE,
            min_detection_confidence=min_detection_confidence,
        )
        self._detector = _MPFaceDetector.create_from_options(options)

    def detect_largest(self, image_rgb: np.ndarray) -> Optional[DetectedFace]:
        """Detect all faces in an RGB numpy image and return the largest one.

        Returns ``None`` if no face was detected.
        """
        height, width = image_rgb.shape[:2]

        # mediapipe.Image requires a contiguous uint8 array.
        if image_rgb.dtype != np.uint8:
            image_rgb = image_rgb.astype(np.uint8)
        if not image_rgb.flags["C_CONTIGUOUS"]:
            image_rgb = np.ascontiguousarray(image_rgb)

        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=image_rgb)
        result = self._detector.detect(mp_image)

        if not result.detections:
            return None

        faces: List[DetectedFace] = []
        for detection in result.detections:
            box = detection.bounding_box  # already absolute pixel coords
            keypoints = detection.keypoints
            # Same keypoint order as the legacy solutions API: right_eye(0),
            # left_eye(1), nose_tip(2), mouth_center(3), right_ear(4),
            # left_ear(5). "right"/"left" are from the subject's own
            # perspective.
            right_eye_kp = keypoints[0]
            left_eye_kp = keypoints[1]

            x = max(0, int(box.origin_x))
            y = max(0, int(box.origin_y))
            w = max(1, min(int(box.width), width - x))
            h = max(1, min(int(box.height), height - y))

            left_eye = (int(left_eye_kp.x * width), int(left_eye_kp.y * height))
            right_eye = (int(right_eye_kp.x * width), int(right_eye_kp.y * height))

            faces.append(
                DetectedFace(
                    x=x, y=y, width=w, height=h,
                    left_eye=left_eye, right_eye=right_eye,
                )
            )

        return max(faces, key=lambda f: f.area)

    def close(self) -> None:
        self._detector.close()

    def __enter__(self) -> "FaceDetector":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
