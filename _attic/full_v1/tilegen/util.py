"""Small deterministic helpers."""
from __future__ import annotations

import numpy as np


def derive_rng(seed: int, *parts: int) -> np.random.Generator:
    """Stable child Generator from a base seed + integer key parts.

    Same (seed, parts) always yields the same Generator, independent of call order.
    """
    return np.random.default_rng(np.random.SeedSequence([int(seed), *[int(p) for p in parts]]))
