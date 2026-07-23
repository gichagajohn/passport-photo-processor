"""
background.py
-------------
Background removal (via ``rembg``) and compositing of the subject onto a
solid passport-style background colour (white or light blue).
"""

from __future__ import annotations

import math
from typing import Tuple

import numpy as np
from PIL import Image, ImageFilter

try:
    from rembg import remove as rembg_remove
except ImportError:  # pragma: no cover - surfaced clearly at runtime instead
    rembg_remove = None

try:
    import cv2
except ImportError:  # pragma: no cover - surfaced clearly at runtime instead
    cv2 = None


# RGB colours used for passport photo backgrounds.
BACKGROUND_COLORS = {
    "white": (255, 255, 255),
    "light_blue": (200, 226, 247),
}

# rembg often leaves a soft ~15-25px band of *partially transparent* edge
# pixels around the subject, rather than a crisp cutout. Because those
# pixels are semi-transparent, compositing them onto a new solid colour
# blends in whatever tint was in that ambiguous zone -- which shows up as a
# visible soft gray/blue "line" tracing the silhouette. Narrowing the band
# alone (via a steep alpha curve) isn't enough, because the actual RGB
# colour recorded at those edge pixels is itself a contaminated blend with
# the *original* photo's background -- so even a single anti-aliased pixel
# can show a visible tint. We fix both:
#   1. Colour-decontaminate: replace the RGB at ambiguous-alpha pixels by
#      inpainting inward from the solid, fully-opaque subject colour, so
#      there's no contaminated colour left to blend in.
#   2. Erode the mask by a small amount to drop the very edge pixels.
#   3. Push every alpha value through a logistic S-curve.
#   4. Apply a light blur afterwards for anti-aliasing.
#
# IMPORTANT, learned the hard way: once the colour is properly
# decontaminated (step 1), any remaining visible "line" is no longer a
# contamination problem -- it's just the anti-aliased blend between true
# (dark) hair colour and pure white background. Against that much
# contrast, a very STEEP/narrow curve (high ALPHA_CURVE_STEEPNESS) makes
# the 1-2px transition look like a crisply drawn outline, because a sharp
# discrete ramp against high contrast reads as a traced line. A gentler,
# slightly WIDER ramp (lower steepness, a touch more blur) reads instead
# as normal soft photographic falloff, even though it technically spans
# more pixels. If this ever needs revisiting: try LOWERING
# ALPHA_CURVE_STEEPNESS and/or RAISING EDGE_BLUR_RADIUS first, not the
# reverse -- narrowing further tends to make the line more visible, not
# less, once contamination itself is already fixed.
EDGE_ERODE_PX = 1
ALPHA_CURVE_MIDPOINT = 140   # alpha value treated as the 50% crossover point
ALPHA_CURVE_STEEPNESS = 0.05  # lower = wider/softer transition (was 0.09)
EDGE_BLUR_RADIUS = 1.1        # a touch more smoothing (was 0.6)
DECONTAMINATE_ALPHA_THRESHOLD = 250  # pixels below this alpha get recoloured


def _steepen_alpha_lut(
    midpoint: int = ALPHA_CURVE_MIDPOINT, steepness: float = ALPHA_CURVE_STEEPNESS
) -> list:
    """Build a 256-entry lookup table applying a logistic (S-curve) to
    alpha values, so mid-range (ambiguous/contaminated) values are pushed
    toward fully opaque or fully transparent."""
    lut = []
    for v in range(256):
        x = (v - midpoint) * steepness
        lut.append(int(round(255 / (1 + math.exp(-x)))))
    return lut


_ALPHA_LUT = _steepen_alpha_lut()


def _decontaminate_colors(
    rgb: np.ndarray, alpha: np.ndarray, threshold: int = DECONTAMINATE_ALPHA_THRESHOLD
) -> np.ndarray:
    """Replace the RGB values of every not-fully-opaque pixel by inpainting
    inward from the solid subject colour, removing any background-tinted
    contamination baked into the edge pixels' actual colour (not just their
    transparency). If OpenCV isn't available, returns ``rgb`` unchanged."""
    if cv2 is None:
        return rgb
    contaminated_mask = (alpha < threshold).astype(np.uint8) * 255
    if not contaminated_mask.any() or contaminated_mask.all():
        return rgb
    return cv2.inpaint(rgb, contaminated_mask, 3, cv2.INPAINT_TELEA)


def _refine_alpha_edge(
    alpha: Image.Image,
    erode_px: int = EDGE_ERODE_PX,
    blur_radius: float = EDGE_BLUR_RADIUS,
) -> Image.Image:
    """Shrink the alpha mask inward slightly, reshape the transition band
    via a logistic curve, then blur lightly for anti-aliasing -- producing
    a soft, photographic-looking edge rather than a hard traced outline."""
    refined = alpha
    if erode_px > 0:
        window = erode_px * 2 + 1
        refined = refined.filter(ImageFilter.MinFilter(window))
    refined = refined.point(_ALPHA_LUT)
    if blur_radius > 0:
        refined = refined.filter(ImageFilter.GaussianBlur(blur_radius))
    return refined


def remove_background(image: Image.Image) -> Image.Image:
    """Remove the background from ``image`` using rembg, returning an
    RGBA image with a transparent background around the subject, with the
    edge colour decontaminated and the alpha refined so no outline/halo
    remains around the subject."""
    if rembg_remove is None:
        raise ImportError(
            "rembg is not installed. Install it with 'pip install rembg' "
            "to enable background removal."
        )
    result = rembg_remove(image)
    if result.mode != "RGBA":
        result = result.convert("RGBA")

    arr = np.array(result)
    rgb = np.ascontiguousarray(arr[..., :3])
    alpha = arr[..., 3]

    rgb = _decontaminate_colors(rgb, alpha)

    alpha_img = _refine_alpha_edge(Image.fromarray(alpha))
    refined_alpha = np.array(alpha_img)

    out = np.dstack([rgb, refined_alpha])
    return Image.fromarray(out, "RGBA")


def apply_solid_background(
    rgba_image: Image.Image, color_name: str
) -> Image.Image:
    """Composite an RGBA (transparent-background) image onto a solid
    passport background colour, returning a flattened RGB image."""
    color = BACKGROUND_COLORS.get(color_name, BACKGROUND_COLORS["white"])
    backdrop = Image.new("RGBA", rgba_image.size, color + (255,))
    composited = Image.alpha_composite(backdrop, rgba_image)
    return composited.convert("RGB")


def process_background(image: Image.Image, color_name: str) -> Image.Image:
    """Convenience wrapper: remove the background and replace it with the
    chosen solid colour in one step."""
    rgba = remove_background(image)
    return apply_solid_background(rgba, color_name)
