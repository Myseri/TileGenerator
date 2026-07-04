"""Configuration: biome palettes, noise profiles, and the top-level TileConfig.

A *palette* is a 3-stop ramp (shadow -> base -> highlight) as RGB tuples.
A *noise profile* controls the layered value-noise look of a terrain's top face.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Tuple

RGB = Tuple[int, int, int]


@dataclass(frozen=True)
class Palette:
    """3-stop colour ramp for a terrain."""
    shadow: RGB
    base: RGB
    highlight: RGB

    def as_list(self) -> List[RGB]:
        return [self.shadow, self.base, self.highlight]


@dataclass(frozen=True)
class NoiseProfile:
    """Layered-noise parameters for a terrain top face.

    tone  = low-frequency value variation (broad light/dark patches)
    grain = high-frequency texture detail
    """
    tone_period: int = 4        # lattice cells across the tile for the broad tone
    tone_octaves: int = 3
    tone_strength: float = 0.55  # how far tone pushes off the base colour [0..1]
    grain_period: int = 16      # lattice cells for fine grain
    grain_octaves: int = 3
    grain_strength: float = 0.25


# --- Terrain definitions -----------------------------------------------------
# Palettes tuned for the FFT / Tactics Ogre "parchment war-table" look:
# grounded, slightly desaturated, readable under units.

TERRAINS: Dict[str, Dict] = {
    "grass": {
        "palette": Palette(shadow=(58, 86, 46), base=(96, 132, 66), highlight=(150, 184, 104)),
        "noise": NoiseProfile(tone_period=4, tone_octaves=4, grain_period=16, grain_octaves=5,
                              tone_strength=0.5, grain_strength=0.28),
    },
    "dirt": {
        "palette": Palette(shadow=(86, 64, 44), base=(132, 100, 66), highlight=(176, 142, 100)),
        "noise": NoiseProfile(tone_period=5, tone_octaves=4, grain_period=14, grain_octaves=5,
                              tone_strength=0.45, grain_strength=0.30),
    },
    "water": {
        # deep -> mid -> foam-ish highlight
        "palette": Palette(shadow=(28, 58, 92), base=(46, 92, 138), highlight=(96, 150, 190)),
        "noise": NoiseProfile(tone_period=3, tone_octaves=4, grain_period=10, grain_octaves=5,
                              tone_strength=0.40, grain_strength=0.18),
    },
}

# Which terrain "wins" at a boundary (higher precedence intrudes into lower).
# Water carves into dirt and grass; dirt carves into grass.
PRECEDENCE: Dict[str, int] = {"grass": 0, "dirt": 1, "water": 2}

_TRANSITIONS = [("grass", "dirt"), ("grass", "water"), ("dirt", "water")]

# Biome -> which terrains participate and which feature pairs to generate.
# All biomes share the grass/dirt/water *roles*; they differ by palette (below).
BIOMES: Dict[str, Dict] = {
    b: {"terrains": ["grass", "dirt", "water"], "transitions": list(_TRANSITIONS)}
    for b in ("grassland", "wetland", "arid", "tundra")
}

# Per-biome base palettes (season is applied on top of these; see _season_palette).
BIOME_PALETTES: Dict[str, Dict[str, Palette]] = {
    "grassland": {
        "grass": Palette((58, 86, 46), (96, 132, 66), (150, 184, 104)),
        "dirt": Palette((86, 64, 44), (132, 100, 66), (176, 142, 100)),
        "water": Palette((28, 58, 92), (46, 92, 138), (96, 150, 190)),
    },
    "wetland": {  # murky marsh
        "grass": Palette((48, 64, 40), (78, 100, 56), (120, 140, 84)),
        "dirt": Palette((56, 46, 34), (88, 72, 50), (120, 100, 72)),
        "water": Palette((34, 52, 50), (56, 84, 76), (96, 124, 110)),
    },
    "arid": {  # dry drylands
        "grass": Palette((104, 96, 52), (154, 140, 84), (196, 182, 120)),
        "dirt": Palette((120, 92, 58), (170, 132, 86), (206, 172, 124)),
        "water": Palette((40, 86, 92), (66, 126, 130), (120, 168, 168)),
    },
    "tundra": {  # cold, pale
        "grass": Palette((96, 110, 96), (140, 156, 138), (186, 198, 182)),
        "dirt": Palette((78, 74, 72), (116, 110, 104), (158, 150, 142)),
        "water": Palette((80, 104, 120), (126, 156, 172), (180, 206, 214)),
    },
}

SEASONS = ["summer", "spring", "fall", "winter"]
GROUND_COVERS = ["none", "snow_blanket", "snow_patches", "leaf_litter"]


def _season_color(rgb, season: str):
    """Green-aware seasonal recolour so grass shifts strongly while water/dirt only
    shade — keeps a uniform hue rotation from wrecking the blues."""
    if season == "summer":
        return tuple(int(c) for c in rgb)
    import colorsys
    h, s, v = colorsys.rgb_to_hsv(*[c / 255.0 for c in rgb])
    green = 0.18 < h < 0.45
    if season == "spring":                       # fresh, vibrant
        s = min(1.0, s * 1.18); v = min(1.0, v * 1.05)
        if green:
            h = max(0.0, h - 0.02)
    elif season == "fall":                       # greens -> gold/brown, muted, darker
        if green:
            h = 0.09; s = min(1.0, s * 0.9)
        s *= 0.95; v *= 0.82
    elif season == "winter":                     # desaturated, cool, muted
        s *= 0.40; v *= 0.92
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, max(0.0, s)), min(1.0, max(0.0, v)))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _season_palette(pal: Palette, season: str) -> Palette:
    return Palette(_season_color(pal.shadow, season),
                   _season_color(pal.base, season),
                   _season_color(pal.highlight, season))


def biome_default_palettes(biome: str) -> Dict[str, Palette]:
    """Base (pre-season) palette per terrain for a biome."""
    return dict(BIOME_PALETTES.get(biome, BIOME_PALETTES["grassland"]))


def seasoned_palettes(biome: str, season: str) -> Dict[str, Palette]:
    """Biome palette with the season filter applied (what the GUI shows in swatches)."""
    return {t: _season_palette(p, season) for t, p in biome_default_palettes(biome).items()}


@dataclass
class TileConfig:
    """Top-level generator parameters (see brief section 6)."""
    seed: int = 1234                    # texture seed: tile art / noise / brush
    map_seed: int = 1234                # layout seed: terrain + height placement
    biome: str = "grassland"
    season: str = "summer"              # colour filter: summer/spring/fall/winter
    ground_cover: str = "none"          # none / snow_blanket / snow_patches / leaf_litter
    freeze_water: bool = False          # render water as cracked ice + frozen falls
    tile_size: int = 64                 # diamond width in px; height = width // 2 (2:1 iso)
    texture_res: int = 64               # square top-down texture resolution before iso warp
    base_variants: int = 3              # number of seamless variants per pure terrain
    boundary_wiggle: float = 0.42       # organic noise added to transition boundaries
    boundary_softness: float = 0.10     # smoothstep width of the A/B transition band
    boundary_bleed: float = 0.22        # how far a feature bleeds in from an active edge
                                        # (small = a shoreline 'tide' lap, not a half-fill)
    # texel-art shading
    texel_bands: int = 6                # discrete value steps per material
    texel_dither: float = 0.85          # ordered-dither strength between bands
    texel_block: int = 0                # texel chunk size in px (0 = auto from resolution)
    texel_max_res: int = 64             # author textures at <= this res, point-scale up
    detail_strength: float = 0.20       # fine surface texture (grass-fleck) amount
    brush_density: float = 0.06         # stamped-brush marks per pixel (0 = off)
    brush_strength: float = 0.85        # stamped-brush lightness amount
    # overrides: terrain_name -> Palette to replace the default
    palette_overrides: Dict[str, Palette] = field(default_factory=dict)

    @property
    def diamond_w(self) -> int:
        return self.tile_size

    @property
    def diamond_h(self) -> int:
        return self.tile_size // 2

    def terrains(self) -> List[str]:
        return BIOMES[self.biome]["terrains"]

    def transitions(self) -> List[Tuple[str, str]]:
        return [tuple(t) for t in BIOMES[self.biome]["transitions"]]

    def palette(self, terrain: str) -> Palette:
        # An explicit override is used verbatim (the GUI already bakes the season
        # into its swatches). Otherwise apply the season to the biome's base palette.
        if terrain in self.palette_overrides:
            return self.palette_overrides[terrain]
        base = BIOME_PALETTES.get(self.biome, {}).get(terrain) or TERRAINS[terrain]["palette"]
        return _season_palette(base, self.season)

    def noise(self, terrain: str) -> NoiseProfile:
        return TERRAINS[terrain]["noise"]

    def to_dict(self) -> Dict:
        d = asdict(self)
        # palette overrides -> plain lists for JSON
        d["palette_overrides"] = {
            k: v.as_list() for k, v in self.palette_overrides.items()
        }
        return d
