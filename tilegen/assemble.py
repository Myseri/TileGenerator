"""Assemble a coherent terrain map and render it in isometric view.

This is the visual seam test: a real autotiler lays out a *coherent* terrain
field (not random noise per cell) and selects edge tiles by neighbour state.
If the contract in autotile.py holds, the result has no visible seams.

Grid<->mask direction mapping (verified against iso.py):
    N -> (gx, gy-1)   E -> (gx+1, gy)
    S -> (gx, gy+1)   W -> (gx-1, gy)
"""
from __future__ import annotations

from pathlib import Path
from typing import List

import numpy as np
from PIL import Image

from .config import TileConfig, PRECEDENCE
from .generator import GeneratedTiles, _wiggle_field
from .noise import fractal_noise_2d
from .field import TerrainSheets
from . import autotile
from .iso import to_diamond
from .util import derive_rng

BG = (24, 22, 28)  # dark table background


def terrain_grid(cfg: TileConfig, gw: int, gh: int) -> np.ndarray:
    """Coherent terrain layout from low-frequency noise. Returns (gh, gw) of names."""
    rng = derive_rng(cfg.map_seed, 99)
    size = max(gw, gh)
    elev = fractal_noise_2d(rng, size, base_period=4, octaves=3)[:gh, :gw]
    moist = fractal_noise_2d(rng, size, base_period=5, octaves=3)[:gh, :gw]

    grid = np.empty((gh, gw), dtype=object)
    for y in range(gh):
        for x in range(gw):
            if elev[y, x] < 0.34:
                grid[y, x] = "water"
            elif moist[y, x] > 0.62:
                grid[y, x] = "dirt"
            else:
                grid[y, x] = "grass"
    return grid


def _cell_square(cfg: TileConfig, sheets: TerrainSheets, grid: np.ndarray, gx: int, gy: int,
                 lvl: np.ndarray = None) -> np.ndarray:
    gh, gw = grid.shape
    base = grid[gy, gx]
    t_index = {t: i for i, t in enumerate(cfg.terrains())}
    sq = sheets.crop(base, gx, gy).astype(np.float64).copy()
    here_h = int(lvl[gy, gx]) if lvl is not None else None

    def neigh(dx, dy):
        nx, ny = gx + dx, gy + dy
        if 0 <= nx < gw and 0 <= ny < gh:
            # A terrain transition only belongs on the top face when the neighbour
            # is COPLANAR. A height difference is a cliff, handled by side faces,
            # so the feature must not encroach onto this elevated top.
            if lvl is not None and int(lvl[ny, nx]) != here_h:
                return base
            return grid[ny, nx]
        return base  # off-map: no encroachment

    # features that intrude into this base, low->high precedence
    feats = [f for (b, f) in cfg.transitions() if b == base]
    feats.sort(key=lambda f: PRECEDENCE[f])

    for feature in feats:
        mask = 0
        if neigh(0, -1) == feature:
            mask |= autotile.N
        if neigh(1, 0) == feature:
            mask |= autotile.E
        if neigh(0, 1) == feature:
            mask |= autotile.S
        if neigh(-1, 0) == feature:
            mask |= autotile.W
        if mask == 0:
            continue
        wig = sheets.wiggle_crop(gx, gy)   # world-sampled: organic, varied, connects
        m = autotile.transition_mask(cfg, mask, wig)[..., None]   # organic dithered border
        sq = np.where(m, sheets.crop(feature, gx, gy).astype(np.float64), sq)

    return np.clip(sq, 0, 255).astype(np.uint8)


def _alpha_blit(canvas: np.ndarray, tile_rgba: np.ndarray, x: int, y: int) -> None:
    h, w = tile_rgba.shape[:2]
    H, W = canvas.shape[:2]
    if x < 0 or y < 0 or x + w > W or y + h > H:
        return
    a = (tile_rgba[..., 3:4].astype(np.float64)) / 255.0
    region = canvas[y:y + h, x:x + w].astype(np.float64)
    canvas[y:y + h, x:x + w] = (region * (1 - a) + tile_rgba[..., :3].astype(np.float64) * a).astype(np.uint8)


def render_map(gen: GeneratedTiles, out_path: str, gw: int = 28, gh: int = 28,
               macro: int = 6, sheets: TerrainSheets = None, rotation: int = 0) -> str:
    cfg = gen.cfg
    dw, dh = cfg.diamond_w, cfg.diamond_h
    grid = terrain_grid(cfg, gw, gh)
    if rotation % 4:                          # view from a different iso corner
        grid = np.rot90(grid, rotation % 4)
        gh, gw = grid.shape
    if sheets is None:
        sheets = TerrainSheets(cfg, macro=macro)

    W = (gw + gh) * dw // 2 + dw
    H = (gw + gh) * dh // 2 + dh
    off_x = (gh - 1) * dw // 2
    canvas = np.zeros((H, W, 3), dtype=np.uint8)
    canvas[:] = BG

    for s in range(gw + gh - 1):           # paint back-to-front by gx+gy
        for gy in range(gh):
            gx = s - gy
            if not (0 <= gx < gw):
                continue
            sq = _cell_square(cfg, sheets, grid, gx, gy)
            dia = to_diamond(sq, dw, dh)
            sx = (gx - gy) * (dw // 2) + off_x
            sy = (gx + gy) * (dh // 2)
            _alpha_blit(canvas, dia, sx, sy)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(canvas, mode="RGB").save(out_path)
    return out_path
