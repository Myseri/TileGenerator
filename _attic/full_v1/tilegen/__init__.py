"""tilegen — procedural HD-2D isometric tileset generator.

Library entry points:
    from tilegen import TileConfig, build
    gen = build(TileConfig(seed=1234, tile_size=128, texture_res=64))

Generates seamless isometric terrain tilesets: layered-noise + texel-art top faces,
a 16-tile (4-bit) autotile contract, world-sampled terrain sheets, boxy elevation
with earthen cliff faces and waterfalls, a stamped-brush detail layer, and a
decoration layer. Exports a PNG atlas + JSON manifest and a Godot 4 TileSet.

Everything is deterministic from `seed`.
"""

__version__ = "0.1.0"

from .config import TileConfig, BIOMES, register_biome
from .generator import build

__all__ = ["TileConfig", "BIOMES", "register_biome", "build", "__version__"]
