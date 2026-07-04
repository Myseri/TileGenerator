"""Top-down terrain textures (the square that gets warped into the iso diamond).

Each terrain square is itself toroidally seamless, so a tilemap that repeats the
same tile shows no seams. Variation across a map comes from (a) multiple seeded
variants and (b) the autotile transition masks in autotile.py.
"""
from __future__ import annotations

import numpy as np

from .config import TileConfig, Palette, NoiseProfile
from .noise import fractal_noise_2d


def ramp(palette: Palette, t: np.ndarray) -> np.ndarray:
    """Map scalar field t in [0,1] -> RGB via a 3-stop ramp (shadow/base/highlight).

    t == 0 -> shadow, 0.5 -> base, 1 -> highlight, linear between.
    Returns (..., 3) float array in [0, 255].
    """
    stops = np.array(palette.as_list(), dtype=np.float64)  # (3, 3)
    t = np.clip(t, 0.0, 1.0)
    # segment 0: [0,0.5] shadow->base ; segment 1: [0.5,1] base->highlight
    lower = np.where(t < 0.5, 0, 1)
    seg_t = np.where(t < 0.5, t / 0.5, (t - 0.5) / 0.5)
    c0 = stops[lower]
    c1 = stops[lower + 1]
    return c0 + (c1 - c0) * seg_t[..., None]


def terrain_field(cfg: TileConfig, terrain: str, rng: np.random.Generator) -> np.ndarray:
    """Scalar 'lightness' field in [0,1] for a terrain, toroidally seamless."""
    res = cfg.texture_res
    prof: NoiseProfile = cfg.noise(terrain)
    tone = fractal_noise_2d(rng, res, prof.tone_period, prof.tone_octaves)
    # higher gain keeps fine octaves alive -> crisp grain at HD resolutions
    grain = fractal_noise_2d(rng, res, prof.grain_period, prof.grain_octaves, gain=0.62)
    t = 0.5 + (tone - 0.5) * prof.tone_strength + (grain - 0.5) * prof.grain_strength
    return np.clip(t, 0.0, 1.0)


def terrain_square(cfg: TileConfig, terrain: str, rng: np.random.Generator) -> np.ndarray:
    """RGB (res, res, 3) uint8 top-down texture for a terrain. Seamless."""
    t = terrain_field(cfg, terrain, rng)
    rgb = ramp(cfg.palette(terrain), t)
    return np.clip(rgb, 0, 255).astype(np.uint8)
