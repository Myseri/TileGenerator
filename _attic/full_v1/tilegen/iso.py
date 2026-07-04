"""Project a square top-down texture into a 2:1 isometric diamond (RGBA).

Forward map (square uv in [0,1] -> screen):
    sx = (u - v) * hw + hw
    sy = (u + v) * hh
with hw = diamond_w/2, hh = diamond_h/2. Corners:
    (0,0)->top  (1,0)->right  (1,1)->bottom  (0,1)->left

Because this map is affine, the square's edges map to the diamond's edges
consistently: matching square edges => matching diamond edges => seamless iso.
We inverse-sample per output pixel.
"""
from __future__ import annotations

import numpy as np


def _sample_bilinear(tex: np.ndarray, fx: np.ndarray, fy: np.ndarray) -> np.ndarray:
    """Bilinear sample tex (H,W,3) at float coords (clamped). Returns (...,3)."""
    h, w = tex.shape[:2]
    fx = np.clip(fx, 0, w - 1.001)
    fy = np.clip(fy, 0, h - 1.001)
    x0 = np.floor(fx).astype(int)
    y0 = np.floor(fy).astype(int)
    x1 = x0 + 1
    y1 = y0 + 1
    dx = (fx - x0)[..., None]
    dy = (fy - y0)[..., None]
    t = tex.astype(np.float64)
    c00 = t[y0, x0]
    c01 = t[y0, x1]
    c10 = t[y1, x0]
    c11 = t[y1, x1]
    top = c00 * (1 - dx) + c01 * dx
    bot = c10 * (1 - dx) + c11 * dx
    return top * (1 - dy) + bot * dy


def to_diamond(square_rgb: np.ndarray, diamond_w: int, diamond_h: int) -> np.ndarray:
    """Warp a square RGB texture into an RGBA isometric diamond."""
    res = square_rgb.shape[0]
    hw, hh = diamond_w / 2.0, diamond_h / 2.0

    ys, xs = np.mgrid[0:diamond_h, 0:diamond_w]
    sx = xs + 0.5
    sy = ys + 0.5
    a = (sx - hw) / hw          # = u - v
    b = sy / hh                 # = u + v
    u = (a + b) / 2.0
    v = (b - a) / 2.0

    inside = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
    fx = u * (res - 1)
    fy = v * (res - 1)

    out = np.zeros((diamond_h, diamond_w, 4), dtype=np.uint8)
    # nearest-neighbour keeps authored texels crisp when scaling a small source
    # texture up to a larger diamond (HD-2D point-scale look)
    ix = np.clip(np.round(fx).astype(int), 0, res - 1)
    iy = np.clip(np.round(fy).astype(int), 0, res - 1)
    out[..., :3] = square_rgb[iy, ix]
    out[..., 3] = np.where(inside, 255, 0).astype(np.uint8)
    return out
