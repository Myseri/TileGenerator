"""Godot 4 adapter: writes a TileSet .tres + a manifest-driven GDScript autotiler.

Two pieces, because Godot offers two integration paths and we want the reliable one:

1. `<name>.tres` — a TileSet resource: isometric shape, tile_size, and a single
   TileSetAtlasSource referencing the atlas PNG with every tile registered. Drop the
   .tres + .png into your Godot project and the tiles are immediately usable (paint
   by hand, or feed the source id to the autotiler below). You can also assign
   Godot-native terrain peering bits in the editor's Terrain tab if you prefer.

2. `<name>_autotile.gd` — a small, data-driven autotiler that reads the manifest and
   places tiles by the generator's own 4-bit edge contract via set_cell(). This
   sidesteps Godot's terrain/peering-bit system (which is fiddly and version-
   sensitive, especially for isometric) and uses the logic we already proved correct.

Everything is derived from the manifest, so this stays in lockstep with the export.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple


def _atlas_coords(rect, dw, dh) -> Tuple[int, int]:
    return rect[0] // dw, rect[1] // dh


def _collect_coords(manifest: Dict, dw: int, dh: int) -> List[Tuple[int, int]]:
    coords = set()
    for t in manifest["pure_tiles"].values():
        coords.add(_atlas_coords(t["rect"], dw, dh))
    for s in manifest["transition_sets"]:
        for t in s["tiles"].values():
            coords.add(_atlas_coords(t["rect"], dw, dh))
    return sorted(coords)


def _write_tres(manifest: Dict, out_dir: Path, name: str) -> Path:
    dw, dh = manifest["tile_size"]
    atlas = manifest["atlas"]
    coords = _collect_coords(manifest, dw, dh)
    tile_lines = "\n".join(f"{cx}:{cy}/0 = 0" for cx, cy in coords)

    text = f"""[gd_resource type="TileSet" load_steps=3 format=3]

[ext_resource type="Texture2D" path="res://{atlas}" id="1_atlas"]

[sub_resource type="TileSetAtlasSource" id="src_0"]
texture = ExtResource("1_atlas")
texture_region_size = Vector2i({dw}, {dh})
{tile_lines}

[resource]
tile_shape = 1
tile_size = Vector2i({dw}, {dh})
sources/0 = SubResource("src_0")
"""
    p = out_dir / f"{name}.tres"
    p.write_text(text)
    return p


_GDSCRIPT = '''@tool
extends Node
## Procedural tileset autotiler (Godot 4) — data-driven from "{manifest_file}".
##
## Places tiles by the generator's 4-bit edge contract (N=1,E=2,S=4,W=8), so it stays
## correct regardless of Godot's terrain system. Engine-agnostic rules live in the
## manifest; this is just the Godot adapter.
##
## Usage:
##   var at = preload("res://{gd_file}").new()
##   at.load_manifest("res://{manifest_file}")
##   at.paint($TileMapLayer, grid)          # grid: Array[Array] of terrain-name Strings
##
## Notes: single TileMapLayer, one tile per cell. Where a cell borders more than one
## higher-precedence feature, the highest-precedence one wins (documented limitation;
## use one layer per terrain pair if you need every blend).

const BIT := {{"N": 1, "E": 2, "S": 4, "W": 8}}
const DIRS := {{"N": Vector2i(0, -1), "E": Vector2i(1, 0), "S": Vector2i(0, 1), "W": Vector2i(-1, 0)}}

var manifest: Dictionary = {{}}

func load_manifest(path: String) -> void:
\tvar f := FileAccess.open(path, FileAccess.READ)
\tassert(f != null, "Cannot open manifest: " + path)
\tmanifest = JSON.parse_string(f.get_as_text())

func _prec(t: String) -> int:
\treturn int(manifest["precedence"][t])

func _coords(rect: Array) -> Vector2i:
\tvar dw: int = manifest["tile_size"][0]
\tvar dh: int = manifest["tile_size"][1]
\treturn Vector2i(int(rect[0]) / dw, int(rect[1]) / dh)

func _in(gx: int, gy: int, gw: int, gh: int) -> bool:
\treturn gx >= 0 and gy >= 0 and gx < gw and gy < gh

## Paint a whole terrain grid onto a TileMapLayer.
func paint(layer: TileMapLayer, grid: Array, source_id: int = 0) -> void:
\tvar gh := grid.size()
\tvar gw: int = grid[0].size()
\tfor gy in gh:
\t\tfor gx in gw:
\t\t\tlayer.set_cell(Vector2i(gx, gy), source_id, pick_atlas_coords(grid, gx, gy))

## Atlas coords for one cell — the core rule (mirrors the generator's assembler).
func pick_atlas_coords(grid: Array, gx: int, gy: int) -> Vector2i:
\tvar gh := grid.size()
\tvar gw: int = grid[0].size()
\tvar base: String = grid[gy][gx]
\tvar feat := ""
\tvar fp := -1
\tfor d in DIRS:
\t\tvar nx: int = gx + DIRS[d].x
\t\tvar ny: int = gy + DIRS[d].y
\t\tif not _in(nx, ny, gw, gh):
\t\t\tcontinue
\t\tvar nt: String = grid[ny][nx]
\t\tif nt != base and _prec(nt) > _prec(base) and _prec(nt) > fp:
\t\t\tfeat = nt
\t\t\tfp = _prec(nt)
\tif feat == "":
\t\treturn _coords(manifest["pure_tiles"][base]["rect"])
\tvar mask := 0
\tfor d in DIRS:
\t\tvar nx: int = gx + DIRS[d].x
\t\tvar ny: int = gy + DIRS[d].y
\t\tif _in(nx, ny, gw, gh) and grid[ny][nx] == feat:
\t\t\tmask |= int(BIT[d])
\tfor s in manifest["transition_sets"]:
\t\tif s["base"] == base and s["feature"] == feat:
\t\t\treturn _coords(s["tiles"][str(mask)]["rect"])
\treturn _coords(manifest["pure_tiles"][base]["rect"])
'''


def _write_gdscript(manifest: Dict, out_dir: Path, name: str) -> Path:
    p = out_dir / f"{name}_autotile.gd"
    p.write_text(_GDSCRIPT.format(
        manifest_file=f"{name}.manifest.json",
        gd_file=f"{name}_autotile.gd",
    ))
    return p


def write_godot(manifest: Dict, out_dir: str, name: str = "tileset") -> Dict[str, str]:
    """Emit Godot adapter files next to the atlas/manifest. Returns written paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tres = _write_tres(manifest, out, name)
    gd = _write_gdscript(manifest, out, name)
    return {"tres": str(tres), "gdscript": str(gd)}


# --- objects (facing-aware billboards) ---------------------------------------

_OBJECTS_GDSCRIPT = '''@tool
extends Node
## Facing-aware object library (Godot 4) — data-driven from "{manifest_file}".
##
## Objects are 2D billboard sprites rendered from up to 4 isometric facings
## (order {facing_order}). As the camera / map rotates, call set_facing() and every
## sprite this library made swaps to the matching side. Sprites are bottom-centre
## anchored, so position them at a tile's ground point and enable Y-sort on the parent
## for correct depth. Everything is derived from the manifest — no hard-coded rects.
##
## Usage:
##   var lib = preload("res://{gd_file}").new()
##   add_child(lib)
##   lib.load_manifest("res://{manifest_file}")
##   var spr = lib.make_sprite("tree", 0)          # Sprite2D at facing 0
##   var holder = $YSortHolder                      # a Node2D with y_sort_enabled = true
##   holder.add_child(spr)
##   spr.position = ground_screen_pos               # tile top-face centre
##   lib.set_facing(1)                              # turn everything to the next side

var manifest: Dictionary = {{}}
var atlas: Texture2D
var facing: int = 0
var _sprites: Array[Sprite2D] = []

func load_manifest(path: String) -> void:
\tvar f := FileAccess.open(path, FileAccess.READ)
\tassert(f != null, "Cannot open manifest: " + path)
\tmanifest = JSON.parse_string(f.get_as_text())
\tvar atlas_path := path.get_base_dir().path_join(String(manifest["atlas"]))
\tif ResourceLoader.exists(atlas_path):
\t\tatlas = load(atlas_path)                   # imported .ctex (normal case)
\tif atlas == null:                              # fallback: raw PNG not yet imported
\t\tvar img := Image.new()
\t\tif img.load(atlas_path) == OK:
\t\t\tatlas = ImageTexture.create_from_image(img)
\t\telse:
\t\t\tpush_warning("Objects atlas not found: " + atlas_path)

func facings() -> int:
\treturn int(manifest.get("facings", 1))

func kinds() -> Array:
\treturn manifest["objects"].keys()

func variant_count(kind: String) -> int:
\treturn (manifest["objects"][kind]["variants"] as Array).size()

func _rect(kind: String, variant: int, f: int) -> Rect2:
\tvar vs: Array = manifest["objects"][kind]["variants"]
\tvar fs: Array = vs[variant % vs.size()]["facings"]
\tvar r: Array = fs[f % fs.size()]["rect"]
\treturn Rect2(float(r[0]), float(r[1]), float(r[2]), float(r[3]))

## An AtlasTexture for one kind/variant/facing (facing < 0 => current global facing).
func get_texture(kind: String, variant: int = 0, f: int = -1) -> AtlasTexture:
\tif f < 0:
\t\tf = facing
\tvar at := AtlasTexture.new()
\tat.atlas = atlas
\tat.region = _rect(kind, variant, f)
\treturn at

## Build a bottom-centre anchored Sprite2D (origin at the object's ground contact).
func make_sprite(kind: String, variant: int = 0, f: int = -1) -> Sprite2D:
\tvar s := Sprite2D.new()
\ts.centered = false
\ts.texture = get_texture(kind, variant, f)
\tvar cell: Array = manifest["cell"]
\ts.offset = Vector2(-float(cell[0]) / 2.0, -float(cell[1]))
\ts.set_meta("kind", kind)
\ts.set_meta("variant", variant)
\t_sprites.append(s)
\treturn s

## Rotate every sprite made by this library to a new facing (wraps 0..facings-1).
func set_facing(f: int) -> void:
\tvar n := facings()
\tfacing = ((f % n) + n) % n
\tvar alive: Array[Sprite2D] = []
\tfor s in _sprites:
\t\tif is_instance_valid(s):
\t\t\ts.texture = get_texture(String(s.get_meta("kind")), int(s.get_meta("variant")), facing)
\t\t\talive.append(s)
\t_sprites = alive
'''


def _write_objects_gdscript(manifest: Dict, out_dir: Path, name: str) -> Path:
    order = manifest.get("facing_order", ["N", "E", "S", "W"][:manifest.get("facings", 1)])
    p = out_dir / f"{name}_library.gd"
    p.write_text(_OBJECTS_GDSCRIPT.format(
        manifest_file=f"{name}.manifest.json",
        gd_file=f"{name}_library.gd",
        facing_order=order,
    ))
    return p


def write_godot_objects(manifest: Dict, out_dir: str, name: str = "objects") -> Dict[str, str]:
    """Emit the Godot object adapter (facing-aware sprite library) next to the objects
    atlas/manifest. Consumes the v2 objects manifest. Returns written paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    gd = _write_objects_gdscript(manifest, out, name)
    return {"gdscript": str(gd)}
