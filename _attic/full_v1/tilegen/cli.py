"""Command-line interface: `tilegen [--config FILE] [overrides]`.

Resolution order for every setting: explicit CLI flag > config file > built-in
default. A config file may also define an inline biome (terrains, transitions,
palettes, noise), so new biomes are data rather than code.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Dict

import numpy as np
from PIL import Image

from .config import TileConfig, register_biome
from .configio import load_config
from .generator import build
from .atlas import export
from .assemble import render_map, BG
from .field import TerrainSheets
from .elevation import render_height_map, height_grid, terrain_from_height
from .decoration import build_sprites, place, export_decorations
from .export import write_godot

# generation params that map straight onto TileConfig fields
_TILECONFIG_PARAMS = (
    "texel_bands", "texel_dither", "texel_block", "texel_max_res",
    "detail_strength", "brush_density", "brush_strength",
    "boundary_wiggle", "boundary_softness", "boundary_bleed", "base_variants",
)


def contact_sheet(gen, out_path: str) -> None:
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


def _resolve(args, cfg_data: Dict):
    """Merge CLI flags (highest priority) over config file over defaults."""
    def pick(flag_val, key, default):
        if flag_val is not None:
            return flag_val
        if key in cfg_data:
            return cfg_data[key]
        return default

    mapcfg = cfg_data.get("map", {})
    settings = {
        "seed": pick(args.seed, "seed", 1234),
        "tile_size": pick(args.tile_size, "tile_size", 64),
        "out": pick(args.out, "out", "output"),
        "macro": pick(args.macro, "macro", 6),
        "depths": pick(args.depths, "depths", 4),
        "map_w": pick(args.map_w, "map_w", mapcfg.get("w", 28)),
        "map_h": pick(args.map_h, "map_h", mapcfg.get("h", 28)),
        "decorations": (not args.no_decorations) and cfg_data.get("decorations", True),
        "godot": (not args.no_godot) and cfg_data.get("godot", True),
    }

    # biome: inline spec (register it) or a name
    biome = cfg_data.get("biome", "grassland")
    if args.biome is not None:
        biome = args.biome
    if isinstance(biome, dict):
        biome = register_biome(biome)
    settings["biome"] = biome
    settings["params"] = dict(cfg_data.get("params", {}))
    return settings


def run(settings: Dict) -> Path:
    params = {k: v for k, v in settings["params"].items() if k in _TILECONFIG_PARAMS}
    texel_max = params.get("texel_max_res", TileConfig.texel_max_res)
    cfg = TileConfig(
        seed=settings["seed"],
        biome=settings["biome"],
        tile_size=settings["tile_size"],
        texture_res=min(settings["tile_size"], texel_max),
        **params,
    )
    gen = build(cfg)
    sheets = TerrainSheets(cfg, macro=settings["macro"])

    out = Path(settings["out"])
    manifest = export(gen, str(out), name="tileset", sheets=sheets)
    if settings["godot"]:
        write_godot(manifest, str(out), name="tileset")
    render_map(gen, str(out / "sample_map.png"), gw=settings["map_w"], gh=settings["map_h"], sheets=sheets)
    contact_sheet(gen, str(out / "contact_sheet.png"))

    depths = settings["depths"]
    if depths > 1:
        egw, egh = min(settings["map_w"], 20), min(settings["map_h"], 20)
        render_height_map(gen, str(out / "elevation_map.png"), gw=egw, gh=egh, depths=depths, sheets=sheets)
        if settings["decorations"]:
            lvl = height_grid(cfg, egw, egh, depths)
            egrid = terrain_from_height(cfg, egw, egh, lvl)
            deco = place(cfg, egrid, lvl, build_sprites(cfg))
            export_decorations(deco, str(out), name="decorations")
            render_height_map(gen, str(out / "elevation_decorated.png"),
                              gw=egw, gh=egh, depths=depths, sheets=sheets, deco=deco)

    print(f"seed={cfg.seed} biome={cfg.biome} tile={cfg.diamond_w}x{cfg.diamond_h} "
          f"tiles={len(gen.sets) * 16 + len(gen.pure)}")
    print(f"wrote -> {out.resolve()}/")
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        prog="tilegen",
        description="Procedural HD-2D isometric tileset generator")
    ap.add_argument("--config", help="JSON/TOML config file (CLI flags override it)")
    ap.add_argument("--seed", type=int, help="deterministic seed")
    ap.add_argument("--tile-size", type=int, dest="tile_size", help="diamond width in px (height = half)")
    ap.add_argument("--biome", help="biome name (must be built-in or defined in --config)")
    ap.add_argument("--out", help="output directory")
    ap.add_argument("--map-w", type=int, dest="map_w", help="sample map width in tiles")
    ap.add_argument("--map-h", type=int, dest="map_h", help="sample map height in tiles")
    ap.add_argument("--macro", type=int, help="terrain-sheet repeat period in tiles")
    ap.add_argument("--depths", type=int, help="elevation levels (1 = flat only)")
    ap.add_argument("--no-decorations", action="store_true", help="skip the decoration layer")
    ap.add_argument("--no-godot", action="store_true", help="skip the Godot export")
    ap.add_argument("--version", action="store_true", help="print version and exit")
    args = ap.parse_args(argv)

    if args.version:
        from . import __version__
        print(f"tilegen {__version__}")
        return

    cfg_data = load_config(args.config) if args.config else {}
    run(_resolve(args, cfg_data))


if __name__ == "__main__":
    main()
