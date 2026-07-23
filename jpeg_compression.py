"""
jpeg_compression.py
-------------------
Compresses a PIL image to JPEG bytes that fit within a user-chosen file
size limit, using binary search over JPEG quality (fast, predictable, and
avoids the "try every quality from 95 down to 1" approach).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Optional

from PIL import Image

MIN_QUALITY = 15
MAX_QUALITY = 95
# If even the minimum quality doesn't fit the target, progressively shrink
# the image by this factor and try again, up to MAX_DOWNSCALE_ATTEMPTS times.
DOWNSCALE_FACTOR = 0.9
MAX_DOWNSCALE_ATTEMPTS = 6


@dataclass
class CompressionResult:
    data: bytes
    quality: int
    size_bytes: int
    downscaled: bool


def _encode(image: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _binary_search_quality(
    image: Image.Image, target_bytes: int
) -> Optional[CompressionResult]:
    """Binary search JPEG quality in [MIN_QUALITY, MAX_QUALITY] for the
    highest quality whose encoded size is <= target_bytes. Returns None if
    even MIN_QUALITY exceeds the target."""
    low, high = MIN_QUALITY, MAX_QUALITY
    best: Optional[CompressionResult] = None

    # First check whether the minimum quality can even fit.
    smallest_data = _encode(image, MIN_QUALITY)
    if len(smallest_data) > target_bytes:
        return None

    while low <= high:
        mid = (low + high) // 2
        data = _encode(image, mid)
        size = len(data)
        if size <= target_bytes:
            best = CompressionResult(
                data=data, quality=mid, size_bytes=size, downscaled=False
            )
            low = mid + 1
        else:
            high = mid - 1

    return best


def compress_to_target(image: Image.Image, target_bytes: int) -> CompressionResult:
    """Compress ``image`` to JPEG bytes at or below ``target_bytes``.

    Strategy:
    1. Binary search JPEG quality between MIN_QUALITY and MAX_QUALITY for
       the highest quality that satisfies the target.
    2. If the target cannot be met even at MIN_QUALITY, progressively
       downscale the image dimensions and retry.
    3. If all downscale attempts are exhausted, return the smallest result
       achieved (best effort) rather than failing the whole batch.
    """
    working_image = image
    result = _binary_search_quality(working_image, target_bytes)
    if result is not None:
        return result

    # Target too strict for MIN_QUALITY at full size -- shrink and retry.
    for attempt in range(1, MAX_DOWNSCALE_ATTEMPTS + 1):
        new_w = max(1, int(working_image.width * (DOWNSCALE_FACTOR ** attempt)))
        new_h = max(1, int(working_image.height * (DOWNSCALE_FACTOR ** attempt)))
        working_image = image.resize((new_w, new_h), Image.LANCZOS)
        result = _binary_search_quality(working_image, target_bytes)
        if result is not None:
            result.downscaled = True
            return result

    # Best effort: could not meet target even after downscaling. Return the
    # smallest achievable file (min quality, most-downscaled attempt) so
    # processing never hard-fails on a single stubborn image.
    data = _encode(working_image, MIN_QUALITY)
    return CompressionResult(
        data=data, quality=MIN_QUALITY, size_bytes=len(data), downscaled=True
    )