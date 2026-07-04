"""tilegen - procedural HD-2D isometric tileset generator.

MVP scope:
  * Grassland biome (+ dirt, water features)
  * Seamless single-terrain top faces via toroidal fractal noise
  * 16-tile (4-bit) autotile transition sets: grass<-dirt, grass<-water, dirt<-water
  * Isometric 2:1 diamond projection
  * Elevation (boxy cliffs + waterfalls), decorations, texel-art shading
  * PNG atlas + JSON manifest export, plus a Godot 4 TileSet
  * Coherent sample-map render for visual seam inspection

Everything is deterministic from `seed`.
"""

from .config import TileConfig, BIOMES

__all__ = ["TileConfig", "BIOMES"]
__version__ = "0.1.0"
