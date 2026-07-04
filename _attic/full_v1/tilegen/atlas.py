"""Pack generated iso diamonds into a PNG atlas + JSON manifest.

Layout: one row per transition set (16 columns = masks 0..15), plus a final row
for the pure terrain tiles. Each cell is diamond_w x diamond_h.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

import numpy as np
from PIL import Image

from .config import PRECEDENCE
from .generator import GeneratedTiles


def _blit(canvas: np.ndarray, tile: np.ndarray, x: int, y: int) -> None:
    h, w = tile.shape[:2]
    canvas[y:y + h, x:x + w] = tile


def export(gen: GeneratedTiles, out_dir: str, name: str = "tileset", sheets=None) -> Dict:
    cfg = gen.cfg
    dw, dh = cfg.diamond_w, cfg.diamond_h
    cols = 16
    rows = len(gen.sets) + 1  # transition rows + 1 pure row

    atlas = np.zeros((rows * dh, cols * dw, 4), dtype=np.uint8)

    manifest: Dict = {
        "version": 1,
        "seed": cfg.seed,
        "biome": cfg.biome,
        "params": cfg.to_dict(),
        "tile_size": [dw, dh],
        "bit_order": {"N": 1, "E": 2, "S": 4, "W": 8},
        "precedence": PRECEDENCE,
        "atlas": f"{name}.png",
        "terrains": cfg.terrains(),
        "transition_sets": [],
        "pure_tiles": {},
    }

    # transition rows
    for r, ts in enumerate(gen.sets):
        y = r * dh
        set_entry = {"base": ts.base, "feature": ts.feature, "name": ts.name, "tiles": {}}
        for mask in range(16):
            x = mask * dw
            _blit(atlas, ts.tiles[mask].diamond, x, y)
            set_entry["tiles"][str(mask)] = {"rect": [x, y, dw, dh]}
        manifest["transition_sets"].append(set_entry)

    # pure row
    y = len(gen.sets) * dh
    for c, terrain in enumerate(cfg.terrains()):
        x = c * dw
        _blit(atlas, gen.pure[terrain].diamond, x, y)
        manifest["pure_tiles"][terrain] = {"rect": [x, y, dw, dh]}

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGBA").save(out / f"{name}.png")

    # Low-repetition terrain sheets (toroidal, macro x macro tiles each).
    if sheets is not None:
        manifest["terrain_sheets"] = {}
        for terrain, sheet in sheets.sheets.items():
            fn = f"{name}_sheet_{terrain}.png"
            Image.fromarray(sheet, mode="RGB").save(out / fn)
            manifest["terrain_sheets"][terrain] = {
                "file": fn,
                "macro_tiles": sheets.macro,
                "tile_px": sheets.res,
                "note": "toroidal; sample by world tile coord, wraps every macro_tiles",
            }

    with open(out / f"{name}.manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)

    return manifest
