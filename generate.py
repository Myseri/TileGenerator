#!/usr/bin/env python3
"""CLI entry point for the tileset generator.

    python generate.py --seed 1234 --tile-size 128 --out output

For a GUI, run:  python app.py
"""
from __future__ import annotations

import argparse

from tilegen.config import TileConfig
from tilegen.pipeline import generate


def main() -> None:
    ap = argparse.ArgumentParser(description="Procedural iso tileset generator")
    ap.add_argument("--seed", type=int, default=1234, help="texture seed (tile art)")
    ap.add_argument("--map-seed", type=int, default=None, help="layout seed (defaults to --seed)")
    ap.add_argument("--tile-size", type=int, default=64)
    ap.add_argument("--biome", default="grassland", help="grassland / wetland / arid / tundra")
    ap.add_argument("--season", default="summer", help="summer / spring / fall / winter")
    ap.add_argument("--ground-cover", default="none",
                    help="none / snow_blanket / snow_patches / leaf_litter")
    ap.add_argument("--freeze-water", action="store_true", help="render water as ice + frozen falls")
    ap.add_argument("--out", default="output")
    ap.add_argument("--map-w", type=int, default=28)
    ap.add_argument("--map-h", type=int, default=28)
    ap.add_argument("--macro", type=int, default=6, help="terrain sheet repeat period in tiles")
    ap.add_argument("--depths", type=int, default=4, help="elevation levels")
    ap.add_argument("--rotation", type=int, default=0, help="view angle: 0..3 (x90 degrees)")
    ap.add_argument("--no-decorations", action="store_true", help="skip the decoration layer")
    ap.add_argument("--objects", action="store_true",
                    help="scatter biome objects (trees/rocks/etc) on the elevation map")
    ap.add_argument("--no-godot", action="store_true", help="skip the Godot export")
    args = ap.parse_args()

    cfg = TileConfig(
        seed=args.seed,
        map_seed=args.seed if args.map_seed is None else args.map_seed,
        biome=args.biome,
        season=args.season,
        ground_cover=args.ground_cover,
        freeze_water=args.freeze_water,
        tile_size=args.tile_size,
        texture_res=min(args.tile_size, TileConfig.texel_max_res),
    )
    res = generate(cfg, args.out, map_w=args.map_w, map_h=args.map_h, macro=args.macro,
                   depths=args.depths, decorations=not args.no_decorations,
                   godot=not args.no_godot, rotation=args.rotation, objects=args.objects,
                   progress=lambda m: print(m))
    print(f"seed={cfg.seed} biome={cfg.biome} tile={cfg.diamond_w}x{cfg.diamond_h} -> {args.out}/")


if __name__ == "__main__":
    main()
