"""Elevation: integer-height tiles with shaded cliff side faces (FFT-style boxy).

Approach (deliberately boxy, like Final Fantasy Tactics / Tactics Ogre, not smooth
ramps): each cell has an integer height. A raised cell draws its top diamond lifted
up the screen, plus vertical cliff faces on its two *front* edges wherever the
neighbour in that direction is lower. One light direction => the south-facing face
reads brighter than the east-facing face, and a height-brightness ramp lifts high
ground lighter / sinks valleys darker.

Front-edge mapping (matches assemble.py / iso.py):
    south neighbour (gy+1) -> lower-left edge  (left  -> bottom)
    east  neighbour (gx+1) -> lower-right edge (bottom -> right)

Painter's order: back-to-front by (gx+gy); each cell draws cliffs then its top, so
front/lower tiles correctly occlude the base of cliffs behind them.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .config import TileConfig, Palette
from .generator import GeneratedTiles
from .field import TerrainSheets, ICE_PAL
from .decoration import FLAT_PROPS as _FLAT_PROPS
from .noise import fractal_noise_2d
from .paint import ramp
from .texel import texelize, worley_x, auto_block, posterize, block_snap, ramp_n
from .iso import to_diamond
from .util import derive_rng
from .assemble import BG, _cell_square, terrain_grid

ROCK = Palette(shadow=(52, 48, 44), base=(94, 86, 76), highlight=(134, 124, 110))

# continuous soil -> rock ramp (warm earth at top, cooler rock deep) for cliff sides
EARTH_RAMP = [(156, 126, 86), (130, 102, 66), (106, 82, 54), (92, 84, 72),
              (76, 72, 66), (56, 54, 50)]

# face light multipliers (one light from upper-left)
SOUTH_FACE = 0.80   # lower-left face, catches more light
EAST_FACE = 0.58    # lower-right face, in shade


def height_grid(cfg: TileConfig, gw: int, gh: int, depths: int) -> np.ndarray:
    """Integer heights 0..depths-1 from low-frequency noise."""
    rng = derive_rng(cfg.map_seed, 77)
    size = max(gw, gh)
    hf = fractal_noise_2d(rng, size, base_period=3, octaves=3)[:gh, :gw]
    hf = (hf - hf.min()) / (hf.max() - hf.min() + 1e-9)
    lvl = np.clip((hf * depths).astype(int), 0, depths - 1)
    return lvl


def terrain_from_height(cfg: TileConfig, gw: int, gh: int, lvl: np.ndarray) -> np.ndarray:
    """Coherent terrain with water at ANY elevation.

    Water is driven by a wetness field, biased toward lower ground but not pinned
    to level 0. This lets ponds/rivers sit on plateaus and *flow downhill*: where a
    water cell is higher than a neighbour, the render draws a flowing-water
    (waterfall) cliff face with churn at its base. Some low cells stay dry (beaches)
    so flat shorelines (reeds, ripple foam) coexist with falls.
    """
    size = max(gw, gh)
    moist = fractal_noise_2d(derive_rng(cfg.map_seed, 78), size, base_period=5, octaves=3)[:gh, :gw]
    wet = fractal_noise_2d(derive_rng(cfg.map_seed, 79), size, base_period=4, octaves=3)[:gh, :gw]
    depths = int(lvl.max()) + 1
    grid = np.empty((gh, gw), dtype=object)
    for y in range(gh):
        for x in range(gw):
            # higher ground needs to be wetter to hold water (gravity bias)
            water_thr = 0.50 + 0.06 * lvl[y, x]
            if wet[y, x] > water_thr:
                grid[y, x] = "water"
            elif moist[y, x] > 0.62:
                grid[y, x] = "dirt"
            else:
                grid[y, x] = "grass"
    return grid


def _cliff_sheet(cfg: TileConfig, top_terrain: str, h_px: int, cube_h: int,
                 macro_side: int = 5) -> np.ndarray:
    """A WIDE, world-sampleable cliff cross-section: turf/surface lip at the cut
    edge, then a soil band, then rock — with continuous horizontal strata. Toroidal
    in x over `macro_side` tiles so a run of faces varies and reads coherently
    instead of repeating one motif (the way good iso tilesets cut their terrain).
    Layer depths are measured from the face top, so short drops read soily and tall
    drops read rocky."""
    dw = cfg.diamond_w
    W = dw * macro_side
    block = cfg.texel_block or auto_block(cfg.tile_size)
    bands, dither = cfg.texel_bands, cfg.texel_dither
    yax = np.arange(h_px)[:, None].astype(np.float64)
    depth = yax / h_px                                    # 0 top .. 1 deep

    fine = fractal_noise_2d(derive_rng(cfg.seed, 6), W, base_period=26, octaves=2)[:h_px]
    # cellular STONES: many chunks, each a different tone, with per-stone top-lighting
    # and dark crevices between — a rocky wall, not horizontal cake bands.
    F1, F2, cell, ny = worley_x(h_px, W, derive_rng(cfg.seed, 7), density=0.0024)
    cw = max(2.0, dw * 0.018)
    crev = np.clip(1.0 - (F2 - F1) / cw, 0, 1) ** 2
    stone3d = np.clip(-(yax - ny) / (cw * 4.0), -1, 1)    # lit toward each stone's top

    s = (0.16
         + depth * 0.32                   # gentle deepening (not a 2-zone split)
         + (cell - 0.5) * 0.46            # STRONG per-stone tone variation (mixed rock)
         + stone3d * 0.18                 # 3D shading per stone
         + (fine - 0.5) * 0.12
         + crev * 0.42)                   # strong dark crevices between stones
    s = block_snap(np.clip(s, 0, 1), block)
    s = posterize(s, bands + 2, dither)
    color = ramp_n(EARTH_RAMP, s)

    # turf lip from the top terrain + a dark cut line just beneath it
    lip_h = max(2, int(round(cube_h * 0.14)))
    lip_light = np.clip(0.62 + (fine - 0.5) * 0.3, 0, 1) * 1.08
    lip_col = texelize(cfg.palette(top_terrain), lip_light, bands, dither, block)
    color[:lip_h] = lip_col[:lip_h]
    if lip_h < h_px:
        color[lip_h] *= 0.6
    return np.clip(color, 0, 255).astype(np.uint8)


def _waterfall_texture(cfg: TileConfig, h_px: int, w_px: int, period_scale: int = 1,
                       frozen: bool = False) -> np.ndarray:
    """A waterfall side face. Flowing: thin vertical foam strands over blue-green
    water, a foam crest, breakup, and misty spray at the base. Frozen: pale ice with
    continuous icicle columns and no spray. Toroidal in x so a run of falls tiles."""
    water_pal = ICE_PAL if frozen else cfg.palette("water")
    block = cfg.texel_block or auto_block(cfg.tile_size)
    yax = (np.arange(h_px) / h_px)[:, None]

    # vertical strands: two column-noise frequencies = strands of varying width.
    colA = fractal_noise_2d(derive_rng(cfg.seed, 8), w_px, base_period=12 * period_scale, octaves=3)[0]
    colB = fractal_noise_2d(derive_rng(cfg.seed, 9), w_px, base_period=26 * period_scale, octaves=2)[0]
    strands = np.tile(colA * 0.6 + colB * 0.4, (h_px, 1))
    ybreak = fractal_noise_2d(derive_rng(cfg.seed, 10), max(h_px, w_px),
                              base_period=5, octaves=3)[:h_px, :w_px]
    if frozen:
        # icicles: continuous columns (little vertical breakup), pale highlights
        flow = np.clip((strands - 0.42) / 0.30, 0, 1) ** 1.1
    else:
        flow = (np.clip((strands - 0.42) / 0.30, 0, 1) * (0.55 + 0.45 * ybreak)) ** 0.85

    base_light = np.clip(0.42 + (ybreak - 0.5) * 0.25, 0, 1)
    base = texelize(water_pal, base_light, cfg.texel_bands + 3, cfg.texel_dither, block)
    foam = np.array([228, 240, 250] if frozen else [236, 247, 251], dtype=np.float64)

    color = base * (1 - flow[..., None]) + foam * flow[..., None]
    crest = np.clip((0.13 - yax) / 0.13, 0, 1)
    color = color * (1 - crest[..., None] * 0.85) + foam * (crest[..., None] * 0.85)
    if not frozen:
        spray = np.clip((yax - 0.74) / 0.26, 0, 1) * (0.45 + 0.55 * ybreak)
        color = color * (1 - spray[..., None] * 0.6) + foam * (spray[..., None] * 0.6)
    return np.clip(color, 0, 255).astype(np.uint8)


def _fill_face(canvas, tex, ox, oy, edge: str, dw, dh, ph, shade, col0=0):
    """Rasterise one slanted cliff face by vertical column runs. `col0` is the texture
    column for local x=0, so faces sample by world position into a wide sheet."""
    H, W = canvas.shape[:2]
    tw = tex.shape[1]
    if edge == "east":
        xs = range(dw // 2, dw)
    else:  # south
        xs = range(0, dw // 2)
    for x in xs:
        if edge == "east":
            t = (x - dw / 2) / (dw / 2)
            y_top = dh - t * (dh / 2)
        else:
            t = x / (dw / 2)
            y_top = dh / 2 + t * (dh / 2)
        sx = ox + x
        if not (0 <= sx < W):
            continue
        y0 = int(round(oy + y_top))
        col = tex[:, (col0 + x) % tw].astype(np.float64) * shade
        for k in range(ph):
            yy = y0 + k
            if 0 <= yy < H and k < tex.shape[0]:
                canvas[yy, sx] = np.clip(col[k], 0, 255).astype(np.uint8)


def _blit_rgba(canvas: np.ndarray, spr: np.ndarray, left: int, top: int, flip: bool = False):
    """Alpha-composite an RGBA sprite onto an RGB canvas, clipping at edges."""
    if flip:
        spr = spr[:, ::-1, :]
    H, W = canvas.shape[:2]
    sh, sw = spr.shape[:2]
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(W, left + sw), min(H, top + sh)
    if x0 >= x1 or y0 >= y1:
        return
    sub = spr[y0 - top:y1 - top, x0 - left:x1 - left]
    a = sub[..., 3:4].astype(np.float64) / 255.0
    reg = canvas[y0:y1, x0:x1].astype(np.float64)
    canvas[y0:y1, x0:x1] = (reg * (1 - a) + sub[..., :3].astype(np.float64) * a).astype(np.uint8)


def render_height_map(gen: GeneratedTiles, out_path: str, gw: int = 20, gh: int = 20,
                      depths: int = 4, cube_h: int = None, sheets: TerrainSheets = None,
                      deco=None, lvl=None, grid=None, objects=None,
                      obj_density: float = 0.14, facing: int = 0) -> str:
    cfg = gen.cfg
    dw, dh = cfg.diamond_w, cfg.diamond_h
    if cube_h is None:
        cube_h = max(2, dh // 2)   # half-height blocks read cleaner for movement (TO style)
    if sheets is None:
        sheets = TerrainSheets(cfg, macro=6)

    # caller may pass a pre-built (e.g. rotated) grid; otherwise derive it
    if grid is None:
        lvl = height_grid(cfg, gw, gh, depths)
        grid = terrain_from_height(cfg, gw, gh, lvl)
    gh, gw = grid.shape
    macro_side = 5
    Hpx = cube_h * depths + dh
    grass_cliff = _cliff_sheet(cfg, "grass", Hpx, cube_h, macro_side)
    dirt_cliff = _cliff_sheet(cfg, "dirt", Hpx, cube_h, macro_side)
    fall_tex = _waterfall_texture(cfg, Hpx, dw * macro_side, period_scale=macro_side,
                                  frozen=cfg.freeze_water)

    # canvas with headroom for the tallest stack
    W = (gw + gh) * dw // 2 + dw
    H = (gw + gh) * dh // 2 + dh + depths * cube_h
    off_x = (gh - 1) * dw // 2
    off_y = depths * cube_h
    canvas = np.zeros((H, W, 3), dtype=np.uint8)
    canvas[:] = BG

    lo = 0.82  # height brightness ramp
    hi = 1.14

    # optional object scatter: pick land cells deterministically up-front so the
    # placement is stable and independent of the painter iteration order.
    obj_place = {}
    if objects:
        orng = derive_rng(cfg.map_seed, 91)
        okinds = list(objects)
        for oy in range(gh):
            for ox in range(gw):
                if grid[oy, ox] in ("grass", "dirt") and orng.random() < obj_density:
                    k = okinds[int(orng.integers(0, len(okinds)))]
                    obj_place[(ox, oy)] = (k, int(orng.integers(0, len(objects[k]))))

    def neigh_h(gx, gy):
        if 0 <= gx < gw and 0 <= gy < gh:
            return int(lvl[gy, gx])
        return -1  # off-map = open drop

    for s in range(gw + gh - 1):
        for gy in range(gh):
            gx = s - gy
            if not (0 <= gx < gw):
                continue
            h = int(lvl[gy, gx])
            sx = (gx - gy) * (dw // 2) + off_x
            sy = (gx + gy) * (dh // 2) + off_y - h * cube_h

            # cliffs to lower front neighbours (draw before top). The face is a
            # waterfall if this cell is water, else an earthen cross-section whose
            # turf lip matches the top terrain. World-offset col0 varies the slice
            # per tile so a run of faces doesn't repeat one motif.
            top_t = grid[gy, gx]
            if top_t == "water":
                tex, s_shade, e_shade = fall_tex, SOUTH_FACE + 0.12, EAST_FACE + 0.18
            else:
                tex = dirt_cliff if top_t == "dirt" else grass_cliff
                s_shade, e_shade = SOUTH_FACE, EAST_FACE
            col0 = ((gx * 2 + gy * 3) % macro_side) * dw
            hs = neigh_h(gx, gy + 1)   # south -> lower-left edge
            he = neigh_h(gx + 1, gy)   # east  -> lower-right edge
            if h > hs:
                _fill_face(canvas, tex, sx, sy, "south", dw, dh, (h - hs) * cube_h, s_shade, col0)
            if h > he:
                _fill_face(canvas, tex, sx, sy, "east", dw, dh, (h - he) * cube_h, e_shade, col0)

            # top face with height brightness ramp (coplanar transitions only)
            sq = _cell_square(cfg, sheets, grid, gx, gy, lvl=lvl).astype(np.float64)
            f = lo + (hi - lo) * (h / max(1, depths - 1))
            sq = np.clip(sq * f, 0, 255).astype(np.uint8)
            dia = to_diamond(sq, dw, dh)
            a = dia[..., 3:4].astype(np.float64) / 255.0
            y0, x0 = sy, sx
            if 0 <= x0 and x0 + dw <= W and 0 <= y0 and y0 + dh <= H:
                reg = canvas[y0:y0 + dh, x0:x0 + dw].astype(np.float64)
                canvas[y0:y0 + dh, x0:x0 + dw] = (reg * (1 - a) + dia[..., :3] * a).astype(np.uint8)

            # decorations for this cell, drawn after its top (correct front occlusion)
            if deco is not None:
                cx = sx + dw / 2.0
                cy = sy + dh / 2.0
                for p in deco.by_cell.get((gx, gy), []):
                    spr = deco.sprites[p["type"]][p["variant"]]
                    sw, sh = spr.shape[1], spr.shape[0]
                    ax = cx + p["ox"] * dw * 0.45
                    ay = cy + p["oy"] * dh * 0.9
                    if p["type"].startswith("foam") or p["type"] in _FLAT_PROPS:
                        left, top = int(ax - sw / 2), int(ay - sh / 2)
                    else:  # ground props: bottom-centre anchor, rise upward
                        left, top = int(ax - sw / 2), int(ay - sh)
                    _blit_rgba(canvas, spr, left, top, flip=p["flip"])

            # scattered object (bottom-centre anchored at the cell's top-face centre),
            # picking the facing sprite that matches the current camera rotation
            if obj_place and (gx, gy) in obj_place:
                k, v = obj_place[(gx, gy)]
                faces = objects[k][v]
                spr = faces[facing % len(faces)]
                cx = sx + dw / 2.0
                cy = sy + dh / 2.0
                _blit_rgba(canvas, spr, int(cx - spr.shape[1] / 2), int(cy - spr.shape[0]))

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(canvas, mode="RGB").save(out_path)
    return out_path
