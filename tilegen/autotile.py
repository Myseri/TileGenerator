"""4-bit (16-tile) autotile transition masks.

Each transition tile represents base terrain A with feature terrain B encroaching
from whichever orthogonal edges are flagged. The 4-bit mask uses:

    N = 1, E = 2, S = 4, W = 8      (mask in 0..15)

Seam contract (why this is correct):
  * B encroaches from an active edge via a falloff that is exactly 1.0 *on* that
    edge and decays inward. So the border pixels of an active edge are pure B.
  * Inactive edges receive no perpendicular band, so their border pixels are pure A
    (bands from the *parallel* opposite edge never reach the far border because the
    penetration depth < 1.0).
  * Organic boundary 'wiggle' is multiplied by a window that is 0 at every border,
    so it never disturbs the border pixels.
  => The central strip of every edge depends ONLY on that edge's bit. Two tiles
     placed across a shared edge whose bit agrees therefore match there. Combined
     with one *canonical* (shared) toroidal texture per terrain, flat areas and
     transitions are seam-free. This is asserted in tests/test_seams.py.
"""
from __future__ import annotations

import numpy as np

from .config import TileConfig
from .noise import fractal_noise_2d
from .util import derive_rng

N, E, S, W = 1, 2, 4, 8
BIT_NAMES = {N: "N", E: "E", S: "S", W: "W"}
ALL_MASKS = list(range(16))

_PENETRATION = 0.22   # default bleed depth; overridden by cfg.boundary_bleed


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _falloff(dist: np.ndarray, pen: float) -> np.ndarray:
    """1.0 at dist==0 (the edge), smoothly -> 0 by `pen`."""
    return _smoothstep(1.0 - dist / pen)


def transition_field(cfg: TileConfig, mask: int, wiggle: np.ndarray) -> np.ndarray:
    """Raw B-presence field in [0,1] before softening. Border pixels are exact 0/1."""
    res = cfg.texture_res
    pen = getattr(cfg, "boundary_bleed", _PENETRATION)
    axis = (np.arange(res) + 0.5) / res            # cell-centred coords in (0,1)
    u = np.broadcast_to(axis[None, :], (res, res))  # x / west->east
    v = np.broadcast_to(axis[:, None], (res, res))  # y / north->south

    contribs = [np.zeros((res, res))]
    if mask & N:
        contribs.append(_falloff(v, pen))        # distance from north edge
    if mask & S:
        contribs.append(_falloff(1.0 - v, pen))
    if mask & W:
        contribs.append(_falloff(u, pen))
    if mask & E:
        contribs.append(_falloff(1.0 - u, pen))
    raw = np.maximum.reduce(contribs)

    # window -> 0 at any border, ~1 in the interior, so wiggle never touches edges.
    dist_to_border = np.minimum.reduce([u, 1.0 - u, v, 1.0 - v])
    window = np.clip(dist_to_border / pen, 0.0, 1.0)

    field = raw + wiggle * window
    return field


def transition_alpha(cfg: TileConfig, mask: int, wiggle: np.ndarray) -> np.ndarray:
    """Soft B-presence alpha in [0,1]; border pixels remain exactly 0 or 1."""
    field = transition_field(cfg, mask, wiggle)
    soft = max(cfg.boundary_softness, 1e-3)
    a = (field - 0.5) / soft + 0.5
    return _smoothstep(a)


def transition_square(
    cfg: TileConfig,
    mask: int,
    a_tex: np.ndarray,
    b_tex: np.ndarray,
    wiggle: np.ndarray,
) -> np.ndarray:
    """Composite canonical B texture over canonical A texture for `mask`. uint8 RGB."""
    alpha = transition_alpha(cfg, mask, wiggle)[..., None]
    out = a_tex.astype(np.float64) * (1 - alpha) + b_tex.astype(np.float64) * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def transition_mask(cfg: TileConfig, mask: int, wiggle: np.ndarray) -> np.ndarray:
    """Boolean feature mask for an ORGANIC dithered transition.

    The feature presence field (saturated 0/1 at the borders, ramping inward, with
    boundary wiggle) is thresholded against a toroidal NOISE field rather than a
    regular Bayer grid — so the boundary stipples into ragged, uneven feature patches
    instead of an even band. Borders stay saturated, so the seam contract holds:
    border pixels are still pure feature/base by edge bit."""
    field = np.clip(transition_field(cfg, mask, wiggle), 0.0, 1.0)
    res = cfg.texture_res
    thr = fractal_noise_2d(derive_rng(cfg.seed, 3), res,
                           base_period=max(4, res // 8), octaves=3)
    return field > thr


def mask_from_neighbors(is_feature: dict) -> int:
    """Build a mask from a dict like {'N':True,'E':False,...}."""
    m = 0
    for bit, name in BIT_NAMES.items():
        if is_feature.get(name):
            m |= bit
    return m
