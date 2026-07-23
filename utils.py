"""
utils.py
--------
Small, shared utility functions used across the application:
logging setup, EXIF-aware image loading, time formatting, output-folder
naming, and supported file discovery.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List

from PIL import Image, ImageOps

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def setup_logger(log_path: Path) -> logging.Logger:
    """Configure and return the application logger.

    Writes to ``processing.log`` at ``log_path`` with a timestamped,
    per-line format: Date | Time | Filename | Status | Reason.
    A fresh logger instance is returned each call to avoid duplicate
    handlers accumulating across repeated batch runs.
    """
    logger = logging.getLogger("knec_passport_processor")
    logger.setLevel(logging.INFO)

    # Remove any handlers from a previous run to avoid duplicated log lines.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.propagate = False
    return logger


def load_image_with_exif_rotation(path: Path) -> Image.Image:
    """Load an image from disk and apply any EXIF orientation correction,
    returning an RGB image ready for processing."""
    image = Image.open(path)
    image = ImageOps.exif_transpose(image)
    if image.mode != "RGB":
        image = image.convert("RGB")
    return image


def format_time(seconds: float) -> str:
    """Format a duration in seconds as HH:MM:SS or MM:SS."""
    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def discover_images(input_dir: Path) -> List[Path]:
    """Return a sorted list of supported image files directly inside
    ``input_dir`` (non-recursive, matching the class-folder workflow)."""
    if not input_dir.is_dir():
        return []
    files = [
        p
        for p in sorted(input_dir.iterdir())
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    return files


def make_output_subfolder(input_dir: Path, output_root: Path) -> Path:
    """Given an input folder such as ``.../G10`` and a chosen output root,
    create and return ``<output_root>/G10 PASSPORT``."""
    folder_name = f"{input_dir.name} PASSPORT"
    destination = output_root / folder_name
    destination.mkdir(parents=True, exist_ok=True)
    return destination
