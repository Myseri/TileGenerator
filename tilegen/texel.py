"""Texel-art shading: the procedural tricks that read as hand-authored pixel art.

Three things separate hand-painted texel tiles from smooth procedural noise:
  1. a small palette with DISCRETE value steps (posterization), not gradients;
  2. ORDERED (Bayer) dithering between steps, the classic pixel-art blend;
  3. chunky TEXELS - detail snapped to a block grid, not per-pixel noise.

`texelize()` applies all three to a continuous lightness field. It is deterministic
and array-only, so it stays seamless when fed a toroidal field.
"""
from __future__ import annotations

import numpy as np

from .config import Palette
from .paint import ramp

# 4x4 ordered dither matrix, normalised to (0,1)
_BAYER4 = (np.array([[0, 8, 2, 10],
                     [12, 4, 14, 6],
                     [3, 11, 1, 9],
                     [15, 7, 13, 5]], dtype=np.float64) + 0.5) / 16.0


def _bayer(shape):
    h, w = shape
    return np.tile(_BAYER4, (h // 4 + 1, w // 4 + 1))[:h, :w]


def bayer_matrix(shape):
    """Public 4x4 ordered-dither threshold field tiled to `shape`, values in (0,1)."""
    return _bayer(shape)


def block_snap(field: np.ndarray, block: int) -> np.ndarray:
    """Average into block x block texels (chunky detail). Toroidal-safe: it only
    averages within the field, and block divides the sheet size in practice."""
    if block <= 1:
        return field
    h, w = field.shape
    H, W = h - h % block, w - w % block
    f = field[:H, :W].reshape(H // block, block, W // block, block).mean(axis=(1, 3))
    out = np.repeat(np.repeat(f, block, 0), block, 1)
    if out.shape != field.shape:                      # pad edges back if not divisible
        full = field.copy()
        full[:H, :W] = out
        return full
    return out


def posterize(light: np.ndarray, bands: int, dither: float, field: np.ndarray = None) -> np.ndarray:
    """Quantise lightness to `bands` steps with dithering. `field` is the threshold
    field in (0,1): the regular Bayer matrix by default, or pass an organic noise
    field for a softer, non-mechanical stipple. Returns [0,1]."""
    b = field if field is not None else _bayer(light.shape)
    shift = (b - 0.5) * (dither / max(1, bands - 1))
    q = np.round((light + shift) * (bands - 1)) / (bands - 1)
    return np.clip(q, 0.0, 1.0)


def texelize(palette: Palette, light: np.ndarray, bands: int = 6,
             dither: float = 0.8, block: int = 1, field: np.ndarray = None) -> np.ndarray:
    """Lightness field -> texel-art RGB via block-snap + posterize + dither + ramp.
    Pass `field` (a noise array matching `light`) for an organic dither."""
    light = block_snap(np.clip(light, 0, 1), block)
    q = posterize(light, bands, dither, field)
    return ramp(palette, q)


def ramp_n(stops, t: np.ndarray) -> np.ndarray:
    """Map t in [0,1] through an N-stop colour ramp (piecewise linear). (...,3) float."""
    s = np.asarray(stops, dtype=np.float64)
    n = len(s) - 1
    tt = np.clip(t, 0.0, 1.0) * n
    i = np.clip(np.floor(tt).astype(int), 0, n - 1)
    f = (tt - i)[..., None]
    return s[i] * (1 - f) + s[i + 1] * f


def auto_block(res: int) -> int:
    """Texel block size so a tile carries roughly 64 texels regardless of resolution."""
    return max(1, round(res / 64))


def worley_x(h: int, w: int, rng, density: float = 0.0010):
    """Cellular (Worley) noise, periodic in x so cliff runs tile horizontally.

    Returns (F1, F2, cell_value): nearest/second-nearest feature distances and the
    random value of the owning cell. Crevices = where F2-F1 is small (cell borders);
    cell_value gives each rock chunk its own base shade.
    """
    n = max(8, int(h * w * density))
    py = rng.uniform(0, h, n)
    px = rng.uniform(0, w, n)
    val = rng.uniform(0.0, 1.0, n)
    # replicate points across x boundaries for seamless horizontal tiling
    PX = np.concatenate([px - w, px, px + w])
    PY = np.tile(py, 3)
    VAL = np.tile(val, 3)
    ys = np.arange(h)[:, None].astype(np.float64)
    xs = np.arange(w)[None, :].astype(np.float64)
    F1 = np.full((h, w), 1e18)
    F2 = np.full((h, w), 1e18)
    CELL = np.zeros((h, w))
    NY = np.zeros((h, w))                       # y of the owning feature point
    for i in range(len(PX)):
        d = (xs - PX[i]) ** 2 + (ys - PY[i]) ** 2
        closer = d < F1
        F2 = np.where(closer, F1, np.minimum(F2, d))
        CELL = np.where(closer, VAL[i], CELL)
        NY = np.where(closer, PY[i], NY)
        F1 = np.where(closer, d, F1)
    return np.sqrt(F1), np.sqrt(F2), CELL, NY
