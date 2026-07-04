"""One-call generation orchestration, shared by the CLI and the GUI.

`generate(cfg, out, ...)` runs the whole pipeline (tiles -> atlas + manifest ->
terrain sheets -> sample map -> elevation -> decorations -> Godot export) and
returns a dict of the output image paths. A `progress` callback receives short
status strings so a UI can show what's happening.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict

import numpy as np
from PIL import Image

from .config import TileConfig
from .generator import build
from .atlas import export
from .assemble import render_map, BG
from .field import TerrainSheets
from .elevation import render_height_map, height_grid, terrain_from_height
from .decoration import build_sprites, place, export_decorations
from .export import write_godot


def _contact_sheet(gen, out_path: str) -> None:
    cfg = gen.cfg
    dw, dh = cfg.diamond_w, cfg.diamond_h
    pad = 6
    cell_w, cell_h = dw + pad, dh + pad
    rows = len(gen.sets) + 1
    canvas = np.zeros((rows * cell_h + pad, 16 * cell_w + pad, 3), dtype=np.uint8)
    canvas[:] = BG

    def blit(dia, cx, cy):
        x, y = pad + cx * cell_w, pad + cy * cell_h
        a = dia[..., 3:4].astype(np.float64) / 255.0
        reg = canvas[y:y + dh, x:x + dw].astype(np.float64)
        canvas[y:y + dh, x:x + dw] = (reg * (1 - a) + dia[..., :3].astype(np.float64) * a).astype(np.uint8)

    for r, ts in enumerate(gen.sets):
        for mask in range(16):
            blit(ts.tiles[mask].diamond, mask, r)
    for c, terrain in enumerate(cfg.terrains()):
        blit(gen.pure[terrain].diamond, c, len(gen.sets))
    Image.fromarray(canvas, mode="RGB").save(out_path)


def generate(cfg: TileConfig, out: str, map_w: int = 28, map_h: int = 28,
             macro: int = 6, depths: int = 4, decorations: bool = True,
             godot: bool = True, rotation: int = 0, rotations=None,
             objects: bool = False,
             progress: Callable[[str], None] = lambda m: None) -> Dict:
    """Run the full pipeline. `rotations` (iterable of 0..3) pre-renders the elevation
    view at several iso angles so a UI can switch angle without re-rendering; if None,
    the single `rotation` is used. Returns a dict of output paths (elevation entries
    are lists indexed by rotation)."""
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: Dict = {}
    rots = list(rotations) if rotations is not None else [rotation]

    progress("Building tiles…")
    gen = build(cfg)
    sheets = TerrainSheets(cfg, macro=macro)

    progress("Exporting atlas + manifest…")
    manifest = export(gen, str(out_dir), name="tileset", sheets=sheets)
    results["tileset"] = str(out_dir / "tileset.png")
    if godot:
        write_godot(manifest, str(out_dir), name="tileset")

    progress("Rendering sample map…")
    render_map(gen, str(out_dir / "sample_map.png"), gw=map_w, gh=map_h, sheets=sheets, rotation=rots[0])
    _contact_sheet(gen, str(out_dir / "contact_sheet.png"))
    results["sample_map"] = str(out_dir / "sample_map.png")
    results["contact_sheet"] = str(out_dir / "contact_sheet.png")

    if depths > 1:
        egw, egh = min(map_w, 20), min(map_h, 20)
        lvl0 = height_grid(cfg, egw, egh, depths)
        grid0 = terrain_from_height(cfg, egw, egh, lvl0)
        sprites = build_sprites(cfg) if decorations else None
        objs = None
        if objects:
            from . import objects as objmod
            spec = objmod.ObjectSpec(seed=cfg.seed, size=max(48, cfg.tile_size),
                                     variants=4, season=cfg.season, biome=cfg.biome,
                                     facings=4)
            objs = objmod.build_objects(spec)
            obj_manifest = objmod.export_objects(objs, str(out_dir), name="objects")
            results["objects_atlas"] = str(out_dir / "objects.png")
            if godot:
                from .export import write_godot_objects
                write_godot_objects(obj_manifest, str(out_dir), name="objects")
        ev_map, ev_dec, ev_obj = [], [], []
        for k in rots:
            progress(f"Rendering elevation ({k * 90}°)…")
            lvl = np.rot90(lvl0, k % 4) if k % 4 else lvl0
            grid = np.rot90(grid0, k % 4) if k % 4 else grid0
            mp = out_dir / f"elevation_map_r{k}.png"
            render_height_map(gen, str(mp), depths=depths, sheets=sheets, lvl=lvl, grid=grid)
            ev_map.append(str(mp))
            if decorations:
                deco = place(cfg, grid, lvl, sprites)
                if k == rots[0]:
                    export_decorations(deco, str(out_dir), name="decorations")
                dp = out_dir / f"elevation_decorated_r{k}.png"
                render_height_map(gen, str(dp), depths=depths, sheets=sheets, deco=deco,
                                  lvl=lvl, grid=grid)
                ev_dec.append(str(dp))
            if objs:
                deco = place(cfg, grid, lvl, sprites) if decorations else None
                op = out_dir / f"elevation_objects_r{k}.png"
                render_height_map(gen, str(op), depths=depths, sheets=sheets, deco=deco,
                                  lvl=lvl, grid=grid, objects=objs, facing=k % 4)
                ev_obj.append(str(op))
        results["elevation_map"] = ev_map
        if decorations:
            results["elevation_decorated"] = ev_dec
        if objs:
            results["elevation_objects"] = ev_obj

    progress("Done.")
    return results
