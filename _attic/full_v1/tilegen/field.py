"""World-position terrain sheets — the cure for visible tile repetition.

A single canonical tile repeated everywhere is seam-free but obviously repetitive.
Instead we build one *large* toroidal sheet per terrain spanning `macro` x `macro`
tiles. Sampling it by world tile coordinate makes flat areas flow continuously
across cells (no repetition within the macro period) while the sheet's toroidal
wrap keeps even the macro-block boundary seam-free.

Lattice periods are scaled by `macro` so per-tile detail frequency is unchanged.
This is what a runtime shader would do; here we bake it for the prototype.
"""
from __future__ import annotations

from typing import Dict

import numpy as np

from .config import TileConfig
from .noise import fractal_noise_2d
from .paint import ramp
from .texel import texelize, auto_block
from .brush import make_stamps, stamp_layer
from .util import derive_rng


class TerrainSheets:
    def __init__(self, cfg: TileConfig, macro: int = 6):
        self.cfg = cfg
        self.macro = macro
        self.res = cfg.texture_res
        fr = self.res * macro
        block = cfg.texel_block or auto_block(self.res)
        bands = cfg.texel_bands
        dither = cfg.texel_dither
        self.sheets: Dict[str, np.ndarray] = {}
        for i, t in enumerate(cfg.terrains()):
            prof = cfg.noise(t)
            rng = derive_rng(cfg.seed, 1, i)
            tone = fractal_noise_2d(rng, fr, prof.tone_period * macro, prof.tone_octaves)
            grain = fractal_noise_2d(rng, fr, prof.grain_period * macro, prof.grain_octaves, gain=0.62)
            tt = 0.5 + (tone - 0.5) * prof.tone_strength + (grain - 0.5) * prof.grain_strength

            if t == "water":
                light = tt + self._flow_ripple(cfg, fr, macro)
                # water keeps more steps so it still reads liquid, not banded
                color = texelize(cfg.palette(t), light, bands + 3, dither, block)
                self.sheets[t] = np.clip(color, 0, 255).astype(np.uint8)
                continue

            # Land: broad tonal patches (mottling) for the "mixed" look
            patch = fractal_noise_2d(derive_rng(cfg.seed, 1, i, 5), fr, 2 * macro, 3)
            tt = tt + (patch - 0.5) * 0.32
            # fine surface detail (grass-fleck texture) so tops aren't flat fills
            detail = fractal_noise_2d(derive_rng(cfg.seed, 1, i, 7), fr, 22 * macro, 2)
            tt = tt + (detail - 0.5) * cfg.detail_strength

            # Surface relief folded into lightness so it quantises into texel shades too
            height = tone * 0.5 + grain * 0.5 + detail * 0.3
            relief = self._relief(height, fr)
            light = tt * relief

            # stamped-brush marks (grass blades / dirt flecks) before posterise
            if cfg.brush_density > 0:
                stamps = make_stamps(derive_rng(cfg.seed, 1, i, 8), t)
                count = int(fr * fr * cfg.brush_density)
                light = light + stamp_layer(fr, stamps, derive_rng(cfg.seed, 1, i, 9),
                                            count, cfg.brush_strength)
            light = np.clip(light, 0, 1)
            color = texelize(cfg.palette(t), light, bands, dither, block)

            if t == "grass":
                # occasional bare-dirt patches showing through (seamless, also texelised)
                dpatch = fractal_noise_2d(derive_rng(cfg.seed, 1, i, 6), fr, 2 * macro, 3)
                dmask = np.clip((dpatch - 0.70) / 0.07, 0, 1)
                dmask = (dmask * dmask * (3 - 2 * dmask) * 0.7)[..., None]
                dlight = np.clip((0.42 + (grain - 0.5) * 0.3) * relief, 0, 1)
                dcolor = texelize(cfg.palette("dirt"), dlight, bands, dither, block)
                color = color * (1 - dmask) + dcolor * dmask

            self.sheets[t] = np.clip(color, 0, 255).astype(np.uint8)

        # world-sampled boundary wiggle: makes transition lines organic AND varied
        # across cells (continuous, so neighbouring cells' shores connect).
        self.wiggle_sheet = fractal_noise_2d(derive_rng(cfg.seed, 12), fr, 10 * macro, 3)

    def wiggle_crop(self, gx: int, gy: int) -> np.ndarray:
        res, M = self.res, self.macro
        x, y = (gx % M) * res, (gy % M) * res
        crop = self.wiggle_sheet[y:y + res, x:x + res]
        return (crop - 0.5) * 2.0 * self.cfg.boundary_wiggle

    @staticmethod
    def _relief(height: np.ndarray, fr: int, light=(-1.0, -1.0, 2.3)) -> np.ndarray:
        """Toroidal relief shading from a heightfield (light from upper-left)."""
        gain = fr * 0.03
        dzdx = (np.roll(height, -1, 1) - np.roll(height, 1, 1)) * 0.5 * gain
        dzdy = (np.roll(height, -1, 0) - np.roll(height, 1, 0)) * 0.5 * gain
        nx, ny, nz = -dzdx, -dzdy, np.ones_like(height)
        nl = np.sqrt(nx * nx + ny * ny + nz * nz)
        lx, ly, lz = light
        ll = (lx * lx + ly * ly + lz * lz) ** 0.5
        dot = (nx * lx + ny * ly + nz * lz) / (nl * ll)
        return np.clip(0.90 + 0.55 * (dot - 0.62), 0.62, 1.30)

    @staticmethod
    def _flow_ripple(cfg: TileConfig, fr: int, macro: int) -> np.ndarray:
        """Directional ripple highlights so water reads as flowing water by its
        surface (a flow direction), the way FFT / Triangle Strategy do — instead of
        scattering foam on shoreline tiles."""
        ax = np.arange(fr) / fr
        x = ax[None, :]
        y = ax[:, None]
        # integer wave counts keep the ripple toroidal; ky>kx -> mostly-horizontal flow
        kx, ky = macro * 1, macro * 3
        phase = fractal_noise_2d(derive_rng(cfg.seed, 11), fr, base_period=3 * macro, octaves=2)
        wave = np.sin(2 * np.pi * (kx * x + ky * y) + 2 * np.pi * phase)
        crest = np.clip((wave - 0.55) / 0.45, 0, 1)     # thin bright glints on crests
        return 0.05 * wave + 0.10 * crest

    def crop(self, terrain: str, gx: int, gy: int) -> np.ndarray:
        """res x res RGB crop for world tile (gx, gy); wraps every `macro` tiles."""
        res, M = self.res, self.macro
        x = (gx % M) * res
        y = (gy % M) * res
        return self.sheets[terrain][y:y + res, x:x + res]
