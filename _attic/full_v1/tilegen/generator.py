"""Orchestrator: build the whole tileset (squares + iso diamonds) from a TileConfig.

The atlas tiles are built from the SAME pipeline as the rendered maps — texel-art
shading, stamped-brush detail and relief via a single-phase TerrainSheets — so the
exported tileset.png matches sample_map / elevation_map. Each terrain's canonical
tile is one toroidal phase (it tiles with itself); transitions blend feature over
base by the autotile alpha, with the shoreline rim for water.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from .config import TileConfig
from .noise import fractal_noise_2d
from .field import TerrainSheets
from . import autotile
from .iso import to_diamond
from .util import derive_rng

_SHORE = np.array([206, 220, 222], dtype=np.float64)   # matches assemble._cell_square


@dataclass
class Tile:
    square: np.ndarray   # (res,res,3) uint8
    diamond: np.ndarray  # (h,w,4) uint8


@dataclass
class TileSet:
    base: str
    feature: str
    tiles: Dict[int, Tile]   # mask -> Tile

    @property
    def name(self) -> str:
        return f"{self.base}__{self.feature}"


@dataclass
class GeneratedTiles:
    cfg: TileConfig
    canonical: Dict[str, np.ndarray]      # terrain -> canonical square RGB
    pure: Dict[str, Tile]                 # terrain -> pure Tile
    sets: List[TileSet]


def _wiggle_field(cfg: TileConfig, i: int, j: int) -> np.ndarray:
    rng = derive_rng(cfg.seed, 2, i, j)
    n = fractal_noise_2d(rng, cfg.texture_res, base_period=5, octaves=3)
    return (n - 0.5) * 2.0 * cfg.boundary_wiggle


def build(cfg: TileConfig) -> GeneratedTiles:
    terrains = cfg.terrains()
    t_index = {t: i for i, t in enumerate(terrains)}
    dw, dh = cfg.diamond_w, cfg.diamond_h

    # 1. Canonical texel-art tile per terrain — one toroidal phase from the SAME
    #    pipeline the maps use (texel shading + brush + relief), so the atlas matches.
    sheets = TerrainSheets(cfg, macro=1)
    canonical: Dict[str, np.ndarray] = {t: sheets.crop(t, 0, 0) for t in terrains}

    # 2. Pure tiles.
    pure: Dict[str, Tile] = {
        t: Tile(square=canonical[t], diamond=to_diamond(canonical[t], dw, dh))
        for t in terrains
    }

    # 3. Transition sets (16 tiles each) — blend feature over base by the autotile
    #    alpha, plus the shoreline rim for water (mirrors assemble._cell_square).
    sets: List[TileSet] = []
    for base, feature in cfg.transitions():
        wig = _wiggle_field(cfg, t_index[base], t_index[feature])
        a_tex = canonical[base].astype(np.float64)
        b_tex = canonical[feature].astype(np.float64)
        tiles: Dict[int, Tile] = {}
        for mask in autotile.ALL_MASKS:
            alpha2d = autotile.transition_alpha(cfg, mask, wig)
            alpha = alpha2d[..., None]
            sq = a_tex * (1 - alpha) + b_tex * alpha
            if feature == "water":
                rim = (np.clip(1.0 - np.abs(alpha2d - 0.5) / 0.16, 0, 1) ** 2 * 0.45)[..., None]
                sq = sq * (1 - rim) + _SHORE * rim
            sq = np.clip(sq, 0, 255).astype(np.uint8)
            tiles[mask] = Tile(square=sq, diamond=to_diamond(sq, dw, dh))
        sets.append(TileSet(base=base, feature=feature, tiles=tiles))

    return GeneratedTiles(cfg=cfg, canonical=canonical, pure=pure, sets=sets)
