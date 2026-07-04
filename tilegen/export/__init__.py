"""Engine export adapters.

Design for multi-platform output: the generator emits a platform-NEUTRAL
intermediate representation — the `tileset.manifest.json` (atlas rects, terrains,
precedence, 4-bit edge contract, tile size). Each engine adapter consumes that same
manifest, so adding a new target (Unity, Tiled TMX, web/HTML) is just another writer
that reads the manifest; the generator core never changes.

Adapters:
    godot  -> .tres TileSet (atlas + iso tiles) + a manifest-driven GDScript autotiler

Planned (same manifest as input):
    unity  -> Tilemap palette + C# RuleTile / scripted placer
    tiled  -> .tsx tileset + .tmx
"""

from .godot import write_godot, write_godot_objects

__all__ = ["write_godot", "write_godot_objects"]
