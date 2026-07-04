"""Stamped-brush detail — the procedural version of how texel artists actually work.

An artist keeps a few tiny marks (a grass blade, a pebble fleck, a highlight dab)
and stamps them across a surface hundreds of times with random flip / scale / value
jitter. That mass of deliberate little marks is what reads as 'hand-authored'.

Here each stamp is a small *lightness delta* array. `stamp_layer` scatters them
across a sheet-sized field, compositing TOROIDALLY (indices wrap at the edge) so the
sheet stays seamless. The result is added into the lightness field BEFORE
posterisation, so every mark quantises into the material palette like real texel art.
"""
from __future__ import annotations

from typing import List

import numpy as np


def _blade(h: int, polarity: float, taper_up: bool = True) -> np.ndarray:
    """A 1-wide blade: strongest at the tip, fading to the base."""
    a = np.zeros((h, 1), dtype=np.float64)
    for i in range(h):
        t = i / max(1, h - 1)
        f = (1 - t) if taper_up else t
        a[i, 0] = polarity * (0.12 + 0.30 * f)
    return a


def _cluster(rng, blades: int, polarity: float) -> np.ndarray:
    """A few blades of varying height set side by side -> a grass tuft mark."""
    cols = []
    for _ in range(blades):
        h = int(rng.integers(3, 7))
        col = _blade(h, polarity * rng.uniform(0.7, 1.1))
        pad = int(rng.integers(0, 3))
        col = np.pad(col, ((pad, 0), (0, 0)))      # vary base offset
        cols.append(col)
    hmax = max(c.shape[0] for c in cols)
    out = np.zeros((hmax, len(cols)), dtype=np.float64)
    for j, c in enumerate(cols):
        out[hmax - c.shape[0]:, j] = c[:, 0]
    return out


def _dot(rng, r: int, polarity: float) -> np.ndarray:
    """A small round-ish fleck (pebble / speck)."""
    size = 2 * r + 1
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    m = (xx * xx + yy * yy) <= r * r + 0.5
    a = np.zeros((size, size), dtype=np.float64)
    a[m] = polarity * rng.uniform(0.18, 0.34)
    return a


def make_stamps(rng, kind: str) -> List[np.ndarray]:
    stamps: List[np.ndarray] = []
    if kind == "grass":
        for _ in range(5):
            stamps.append(_cluster(rng, int(rng.integers(2, 5)), +1.0))   # lit blades
        for _ in range(3):
            stamps.append(_cluster(rng, int(rng.integers(2, 4)), -0.8))   # shadow blades
        stamps.append(_dot(rng, 1, -0.7))                                 # dark speck
    elif kind == "dirt":
        stamps.append(_dot(rng, 1, +0.8))
        stamps.append(_dot(rng, 1, -0.8))
        stamps.append(_dot(rng, 2, -0.6))
        stamps.append(_dot(rng, 2, +0.5))
        stamps.append(_cluster(rng, 2, -0.5))                             # sparse weeds
    return stamps


def stamp_layer(fr: int, stamps: List[np.ndarray], rng, count: int,
                strength: float = 1.0) -> np.ndarray:
    """Scatter `count` stamps over an (fr, fr) lightness-delta field, wrapping at edges."""
    layer = np.zeros((fr, fr), dtype=np.float64)
    if not stamps:
        return layer
    for _ in range(count):
        s = stamps[int(rng.integers(0, len(stamps)))]
        if rng.integers(0, 2):
            s = s[:, ::-1]
        s = s * (strength * rng.uniform(0.7, 1.15))
        sh, sw = s.shape
        y = int(rng.integers(0, fr))
        x = int(rng.integers(0, fr))
        rows = (y + np.arange(sh)) % fr
        cols = (x + np.arange(sw)) % fr
        layer[np.ix_(rows, cols)] += s
    return layer
