"""Strict validation for uploaded passport-photo image files.

This checks file contents before the image-processing pipeline opens them.
It is an intake safeguard, not a guarantee that a photo meets a document
issuer's biometric, framing, or acceptance requirements.
"""

from __future__ import annotations

import warnings
from pathlib import Path

from PIL import Image, UnidentifiedImageError

ALLOWED_FORMATS = {"JPEG", "PNG"}
EXTENSION_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
MAX_IMAGE_PIXELS = 40_000_000


def validate_image_file(path: str | Path) -> tuple[bool, str]:
    """Return whether *path* is a readable JPEG/PNG within the pixel limit."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                expected_format = EXTENSION_FORMATS.get(Path(path).suffix.lower())
                if image.format not in ALLOWED_FORMATS or image.format != expected_format:
                    return False, "Image content does not match its file extension."
                width, height = image.size
                if width < 1 or height < 1:
                    return False, "Image dimensions are invalid."
                if width * height > MAX_IMAGE_PIXELS:
                    return False, "Image dimensions exceed the processing limit."
                image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return False, "Image content is invalid or cannot be safely decoded."
    return True, ""
