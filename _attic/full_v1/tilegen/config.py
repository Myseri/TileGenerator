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

# Biome -> which terrains participate and which feature pairs to generate.
BIOMES: Dict[str, Dict] = {
    "grassland": {
        "terrains": ["grass", "dirt", "water"],
        # (base, feature) where `feature` intrudes into `base`.
        "transitions": [("grass", "dirt"), ("grass", "water"), ("dirt", "water")],
    },
}


@dataclass
class TileConfig:
    """Top-level generator parameters (see brief section 6)."""
    seed: int = 1234
    biome: str = "grassland"
    tile_size: int = 64                 # diamond width in px; height = width // 2 (2:1 iso)
    texture_res: int = 64               # square top-down texture resolution before iso warp
    base_variants: int = 3              # number of seamless variants per pure terrain
    boundary_wiggle: float = 0.30       # organic noise added to transition boundaries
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
        if terrain in self.palette_overrides:
            return self.palette_overrides[terrain]
        return TERRAINS[terrain]["palette"]

    def noise(self, terrain: str) -> NoiseProfile:
        return TERRAINS[terrain]["noise"]

    def to_dict(self) -> Dict:
        d = asdict(self)
        # palette overrides -> plain lists for JSON
        d["palette_overrides"] = {
            k: v.as_list() for k, v in self.palette_overrides.items()
        }
        return d


# --- biome registration from config dicts (data-driven biomes) ---------------

def _palette_from(d: Dict) -> Palette:
    return Palette(shadow=tuple(d["shadow"]), base=tuple(d["base"]), highlight=tuple(d["highlight"]))


def _noise_from(d: Dict) -> NoiseProfile:
    fields = ("tone_period", "tone_octaves", "tone_strength",
              "grain_period", "grain_octaves", "grain_strength")
    return NoiseProfile(**{k: d[k] for k in fields if k in d})


def register_biome(spec: Dict) -> str:
    """Register/override a biome from a config dict and return its name.

    spec = {
      "name": str,
      "terrains": [str, ...],
      "transitions": [[base, feature], ...],
      "precedence": {terrain: int, ...},        # optional
      "palettes": {terrain: {shadow,base,highlight}, ...},  # optional overrides/new
      "noise": {terrain: {tone_period, ...}, ...},          # optional overrides/new
    }
    Any terrain referenced must end up with both a palette and a noise profile
    (either pre-existing in TERRAINS or supplied here)."""
    name = spec["name"]
    for tname, pdict in spec.get("palettes", {}).items():
        TERRAINS.setdefault(tname, {})["palette"] = _palette_from(pdict)
    for tname, ndict in spec.get("noise", {}).items():
        TERRAINS.setdefault(tname, {})["noise"] = _noise_from(ndict)
    PRECEDENCE.update(spec.get("precedence", {}))

    terrains = spec.get("terrains") or list(spec.get("palettes", {}).keys())
    for t in terrains:
        if t not in TERRAINS or "palette" not in TERRAINS[t] or "noise" not in TERRAINS[t]:
            raise ValueError(f"biome '{name}': terrain '{t}' needs both a palette and noise profile")
        PRECEDENCE.setdefault(t, len(PRECEDENCE))

    BIOMES[name] = {
        "terrains": list(terrains),
        "transitions": [tuple(t) for t in spec.get("transitions", [])],
    }
    return name
