# Procedural HD-2D Isometric Tileset Generator

Prototype of the tile engine described in `TILE_GENERATOR_BRIEF.md`. Python +
numpy + Pillow, deterministic from a seed. Generates seamless isometric (2:1)
terrain tiles with a 16-tile (4-bit) autotile transition contract, world-sampled
terrain (no visible repetition), and boxy multi-height cliffs with directional
lighting. Exports a PNG atlas + JSON manifest and renders sample maps for
inspection.

Status: MVP complete (grassland biome — seamless tiles, autotile contract,
world-sampled terrain, elevation with earthen cliffs + waterfalls, texel-art
shading, stamped-brush detail, decorations) with a Godot 4 export. Animation is
deferred to the consuming game.

## Install

```bash
pip install .            # or: pip install -e .   (editable, for development)
tilegen --version
```

This installs the `tilegen` console command and the importable `tilegen` library.
Requires Python 3.9+, numpy, and Pillow.

## Quick start

```bash
tilegen --config configs/grassland.json          # full reference config
tilegen --config configs/autumn.json             # a different biome, data-only
tilegen --seed 1234 --tile-size 128 --out output # flags only, built-in grassland
```

CLI flags override the config file, which overrides built-in defaults. Resolution
is just `--tile-size`; the contract holds identically at every size. Key flags:
`--config`, `--seed`, `--tile-size`, `--biome`, `--depths`, `--macro`,
`--map-w/--map-h`, `--no-decorations`, `--no-godot`, `--out`. Run `tilegen -h` for
the full list. (`python generate.py ...` still works as a thin shim.)

## Config-driven biomes

A JSON or TOML config sets generation params and can define a biome inline —
terrains, transitions, precedence, per-terrain palettes and noise — so a new biome
is data, not code. `configs/grassland.json` is the full reference; `configs/autumn.json`
shows a new look by overriding just two palettes. Schema lives in
`tilegen/config.py::register_biome`.

## Library API

```python
from tilegen import TileConfig, build, register_biome
from tilegen.atlas import export
from tilegen.field import TerrainSheets

cfg = TileConfig(seed=1234, tile_size=128, texture_res=64)
gen = build(cfg)                                  # tiles + transition sets
manifest = export(gen, "out", sheets=TerrainSheets(cfg))
```

Outputs in `<out>/`:

| File | What it is |
|------|------------|
| `tileset.png` | Atlas of iso diamonds: one row per transition set (16 masks) + a pure-terrain row |
| `tileset.manifest.json` | Per-tile atlas rects, bitmasks, terrain pairs, sheet refs, seed, params |
| `tileset_sheet_<terrain>.png` | Toroidal low-repetition terrain sheet (macro x macro tiles) |
| `sample_map.png` | Flat coherent map (terrain + transition seam test) |
| `elevation_map.png` | Multi-height map: cliffs, lighting, water basins |
| `elevation_decorated.png` | Same map with decorations (only with `--decorations`) |
| `decorations.png` | Decoration sprite atlas (only with `--decorations`) |
| `decorations.manifest.json` | Prop metadata, anchors, rules (only with `--decorations`) |
| `contact_sheet.png` | Every transition set on a background, for inspection |
| `tileset.tres` | Godot 4 TileSet (isometric, atlas source, all tiles) |
| `tileset_autotile.gd` | Godot autotiler that places tiles from the manifest |

## Engine export (multi-platform by design)

The `tileset.manifest.json` is the **platform-neutral intermediate representation**
(atlas rects, terrains, precedence, 4-bit edge contract, tile size). Every engine
adapter in `tilegen/export/` consumes that same manifest, so a new target is just a
new writer — the generator core never changes.

**Godot 4** (`tilegen/export/godot.py`, validated loading in Godot 4.6):

- `tileset.tres` — a TileSet resource: isometric shape, `tile_size`, and a single
  `TileSetAtlasSource` referencing `tileset.png` with all 51 tiles registered. Drop
  `tileset.tres` + `tileset.png` into your Godot project and paint immediately, or
  assign Godot-native terrain peering bits in the editor's Terrain tab.
- `tileset_autotile.gd` — a data-driven autotiler. It reads the manifest and places
  tiles by the generator's own 4-bit edge contract via `set_cell()`, which sidesteps
  Godot's terrain/peering-bit system (fiddly and version-sensitive for isometric) and
  reuses logic already proven correct here:

  ```gdscript
  var at = preload("res://tileset_autotile.gd").new()
  at.load_manifest("res://tileset.manifest.json")
  at.paint($TileMapLayer, grid)   # grid: Array of Arrays of terrain-name Strings
  ```

  (Single layer, one tile per cell; where a cell borders more than one
  higher-precedence feature, the highest wins. Use one layer per terrain pair if you
  need every blend.)

Planned adapters, same manifest as input: Unity (RuleTile / scripted placer), Tiled
(.tsx/.tmx). Disable Godot output with `--no-godot`.

## How seamlessness is guaranteed (the core of the brief)

Tested in `tests/test_seams.py`:

1. **Toroidal noise** (`noise.py`): every terrain field is periodic with period =
   one tile, so edges wrap.
2. **World-sampled terrain sheets** (`field.py`): one large toroidal sheet per
   terrain, sampled by world tile coordinate. Flat areas flow continuously across
   cells — seam-free *and* without the obvious repetition of a single reused tile.
3. **Autotile by construction** (`autotile.py`): each of the 16 masks blends the
   feature terrain in from active edges with a falloff that is exactly 1.0 on an
   active edge / 0.0 on an inactive one, and the organic boundary wiggle is
   windowed to 0 at every border. So the central strip of each edge is classified
   purely by that edge's bit; tiles sharing an agreeing edge match there.
   `test_edge_contract` asserts this for all 16 masks.

The iso warp (`iso.py`) is affine, so matching square edges => matching diamond
edges; seams survive projection.

## Elevation (Phase 2)

`elevation.py` renders integer-height tiles FFT/Tactics-Ogre style: a raised cell
lifts its top diamond and draws cliff faces on its two front edges where a
neighbour is lower. Block height per level is **half the tile** (terraced, reads
cleaner for movement). Cliff faces have vertical streaks, horizontal strata and a
**lit top lip** for a chiselled 3D edge; one light direction makes south-facing
faces brighter than east. A height-brightness ramp lifts high ground / sinks
valleys. Painter's order (back-to-front by gx+gy, cliffs before tops) keeps
occlusion correct.

**Texel-art shading** (`texel.py`): the look that separates hand-authored pixel
tiles from smooth procedural noise — a small palette quantised into discrete value
steps (`texel_bands`), ordered Bayer dithering between steps (`texel_dither`), and
chunky texels snapped to a block grid (`texel_block`, auto ≈64 texels/tile). All
array-only and deterministic, so it stays seamless on a toroidal field.

**Author-low, scale-up:** textures are authored at `texel_max_res` (default 64px
per tile) and point-scaled (nearest-neighbour) to the requested `tile_size`, so the
texel character is identical at 64 / 128 / 256 — exactly how HD-2D art is made. It
also makes higher resolutions cheap (a 256px map renders in ~7s, not ~23s).

**Stamped-brush detail** (`brush.py`): the procedural version of how texel artists
work — a small library of tiny marks (grass blades, dirt flecks, highlight dabs)
scattered across the sheet hundreds of times with random flip / scale / value jitter,
composited TOROIDALLY (wraps at the edge so it stays seamless) and added into the
lightness field *before* posterisation so each mark quantises into the palette.
Knobs: `brush_density`, `brush_strength`. This is what turns "smooth procedural"
into "looks hand-placed".

**Surface detail:** a fine grass-fleck noise layer (`detail_strength`) underlies the
stamps so tops never read as flat fills.

**Organic borders:** the transition wiggle is world-sampled (a shared toroidal
field), so shorelines undulate AND vary cell-to-cell while still connecting — not a
uniform straight bleed line.

**Earthen cliff sides:** faces are a layered cross-section — a turf lip matching the
top terrain, a dark cut line, a soil band, then rock — with continuous horizontal
strata, texel-quantised. They're sampled by world position from a wide toroidal
sheet so a run of faces varies and reads coherently instead of repeating one motif
(layer depths are measured from the face top, so short drops read soily, tall drops
rocky).

**Waterfall sides:** many thin vertical foam strands over blue-green water, a bright
crest where it pours over the top, the strands breaking as they fall, and misty
spray pooling at the base (not a half-white split).

**Surface relief:** land top-faces are shaded by treating the terrain noise as a
heightfield (toroidal normal lighting), so even flat tiles have 3D bumpy relief
rather than reading as a flat fill.

**Mixed grass:** the grass sheet carries broad tonal patches and occasional
bare-dirt break-through (both seamless), giving organic variety without separate
variant tiles or 50/50 "half" tiles.

**Decorations** (`decoration.py`) match the tiles: authored at the base texel
resolution with palette-step shading, then point-scaled up. Active: wide dense grass
tufts with a grounding shadow; texel boulder stones (gradient-shaded facets, varied
grey/warm/mossy tints, small + large) on grass and dirt; grounded pebble clusters and
angular scree on dirt. A separate layer with its own atlas + placement manifest.
Parked (generators still present): flowers, reeds, and static water spray (the spray
belongs in the animation loop).

**Shorelines are a tide-lap, not a half-fill:** transitions bleed only a short way
in from an edge (`boundary_bleed`, default 0.22) with a thin bright shore rim at
the exact waterline. Water reads as water by its surface — a directional flow
ripple — not by foam decals. Foam is reserved for waterfall bases (in water only).

**Water flows downhill.** Water is not pinned to a single sea level — it can sit at
any height (wetness biased toward lower ground). Where a water cell is higher than
a front neighbour, the cliff face is rendered as flowing water (blue with bright
vertical foam streaks) instead of rock — i.e. a waterfall — with churn foam placed
at the base of the fall. This is the brief §4 "fall" case, impossible while water
was locked to level 0.

## Architecture

```
tilegen/
  cli.py        `tilegen` console command (config + flag resolution)
  configio.py   JSON/TOML config loader
  config.py     params, biome palettes/noise, register_biome() for config biomes
  noise.py      toroidal fractal value noise  (the seamless primitive)
  paint.py      palette ramp + terrain top-down textures
  texel.py      posterize + Bayer dither + block snap + Worley  (texel-art look)
  brush.py      stamped-brush detail marks (toroidal scatter)
  field.py      world-sampled toroidal terrain sheets  (anti-repetition)
  autotile.py   4-bit (16-tile) edge-mask contract  <-- core requirement
  iso.py        square -> 2:1 iso diamond (RGBA) projection
  elevation.py  integer heights, earthen cliff faces, waterfalls, height ramp
  decoration.py decoration layer (grass tufts, pebbles) + placement rules
  generator.py  builds canonical tiles + transition sets
  atlas.py      PNG atlas + JSON manifest + terrain-sheet export
  assemble.py   flat coherent map render (seam test)
  util.py       deterministic seeded RNG derivation
  export/       engine adapters (godot.py); all consume the manifest IR
configs/        example config files (grassland.json, autumn.json)
tests/          seam, elevation, decoration, export + config tests (12)
generate.py     thin shim -> tilegen.cli:main
pyproject.toml  packaging (deps, `tilegen` entry point, dynamic version)
```

## Develop

```bash
pip install -e ".[dev]"   # editable install + pytest
pytest -q                 # or: python tests/test_seams.py
```

Tests cover the seam contract (the headline `test_edge_contract`), determinism,
elevation, decorations, the Godot export, and config biome registration.

## Known tradeoffs / current limits

- **Cliffs are boxy, not ramped.** No smooth slope pieces and no decorative
  corner mitering yet (brief §3 lists ramp / inner-corner / outer-corner). Boxy
  cliffs assemble cleanly and match the FFT reference, but mitered corner polish
  is a later pass. A faint 1px line can appear at some cliff-top joins.
- **4-bit, not 47-bit autotiling.** Diagonal-only neighbours aren't handled, so
  tight diagonal coastlines look slightly chunky. The 47-tile blob set is the
  preferred upgrade (brief §3).
- **Painterly, not crisp, ground.** Top-face noise is intentionally soft; crisp
  detail (grass blades) is meant to come from the decoration layer, not here.
- **Decorations punctuate, not blanket** (tuned to the FFT / Tactics Ogre
  reference): small low tufts that cluster toward terrain edges, sparse scatter.
  Adjust via `DEFAULT_DENSITY` and sprite sizes in `decoration.py`. Tufts read as
  lit clumps but are still bladed rather than the denser rounded clumps of the
  AAA references.
- **No animation.** Static set only; animation (water flow, waterfall spray, grass
  sway) is intentionally left to the consuming game, not the asset generator.
- **Repetition has a period.** Terrain sheets repeat every `--macro` tiles
  (default 6). Large enough to be unnoticeable; raise `--macro` if needed.
- **Godot export drives placement from code**, not the editor's terrain painter
  (see the Engine export section for why). The `.tres` still supports manual
  painting and assigning native terrains yourself.

## Suggested next steps

1. More biomes (marsh, arid, snow) — now just config files.
2. Smooth ramps + mitered cliff corners; clean the 1px cliff-top join.
3. Upgrade autotile to the 47-tile blob set for clean diagonals.
4. Additional export adapters (Unity, Tiled) — new writers on the same manifest.
5. Animation frames, if the consuming game wants generated motion.

## License

MIT — see `LICENSE`.
