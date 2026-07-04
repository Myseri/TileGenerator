"""Toroidal (wrap-around) fractal value noise.

The single most important property for seamless tiling: every field produced
here is *periodic* with period = `size` pixels in both axes. Because each octave
samples a lattice of `period` points wrapped on a torus, the output value at
x == 0 equals the value at x == size. Laying the same tile edge-to-edge is
therefore seam-free by construction.

Determinism: all randomness flows from a numpy Generator the caller supplies.
"""
from __future__ import annotations

import numpy as np


def _smoothstep(t: np.ndarray) -> np.ndarray:
    return t * t * (3.0 - 2.0 * t)


def value_noise_2d(rng: np.random.Generator, period: int, size: int) -> np.ndarray:
    """One octave of toroidal value noise.

    `period` lattice points wrap around the torus; the result is sampled at
    `size` pixels and is exactly periodic with period `size`.
    Returns a (size, size) float array in [0, 1].
    """
    period = max(2, int(period))
    lattice = rng.random((period, period)).astype(np.float64)

    # Sample coordinates in lattice space, [0, period) across the tile.
    coords = (np.arange(size, dtype=np.float64) / size) * period
    i0 = np.floor(coords).astype(np.int64)
    frac = coords - i0
    i0 = i0 % period
    i1 = (i0 + 1) % period

    sx = _smoothstep(frac)          # (size,)
    sy = _smoothstep(frac)

    # Gather the four lattice corners for every pixel via broadcasting.
    # rows -> y (i0/i1 along axis 0), cols -> x (i0/i1 along axis 1)
    c00 = lattice[np.ix_(i0, i0)]
    c01 = lattice[np.ix_(i0, i1)]
    c10 = lattice[np.ix_(i1, i0)]
    c11 = lattice[np.ix_(i1, i1)]

    wx = sx[None, :]
    wy = sy[:, None]
    top = c00 * (1 - wx) + c01 * wx
    bot = c10 * (1 - wx) + c11 * wx
    return top * (1 - wy) + bot * wy


def fractal_noise_2d(
    rng: np.random.Generator,
    size: int,
    base_period: int,
    octaves: int,
    lacunarity: float = 2.0,
    gain: float = 0.5,
) -> np.ndarray:
    """Sum of value-noise octaves. Periodic with period `size`. Output in [0, 1]."""
    field = np.zeros((size, size), dtype=np.float64)
    amp = 1.0
    total = 0.0
    period = float(base_period)
    for _ in range(max(1, octaves)):
        field += amp * value_noise_2d(rng, int(round(period)), size)
        total += amp
        amp *= gain
        period *= lacunarity
    return field / total
