"""Standalone object generator — biome-aware terrain features as individual sprites.

Objects (trees, bushes, cacti, pines, dead trees, boulders) are shaded with the SAME
texel-art treatment as the ground — a silhouette mask filled with a directional light
field, then posterised + ordered-dithered into a small palette (via texel.texelize) —
so they read like the tiles (FFT / Tactics Ogre / Triangle Strategy) rather than
smooth cartoon blobs. Foliage respects the season filter. Each sprite is RGBA with a
bottom-centre anchor and a soft contact shadow.

Biomes map to object catalogs: pines for tundra, barrel cacti + dead trees for arid,
deciduous trees + bushes for grassland/wetland. Exports atlas + manifest + preview.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .config import Palette, _season_palette
from .noise import fractal_noise_2d
from .texel import texelize, auto_block
from .util import derive_rng

DECIDUOUS = Palette((36, 66, 40), (64, 104, 58), (116, 156, 92))
PINE = Palette((24, 50, 38), (40, 74, 50), (78, 112, 74))
CACTUS = Palette((40, 74, 44), (66, 110, 60), (112, 156, 90))
DEADWOOD = Palette((64, 48, 32), (100, 78, 52), (138, 114, 82))
TRUNK = Palette((56, 40, 26), (90, 64, 40), (126, 96, 64))
OBJ_ROCK = Palette((60, 58, 54), (104, 100, 92), (150, 146, 134))
SPINE = (222, 212, 150)

# biome -> ordered object catalog
BIOME_OBJECTS = {
    "grassland": ["tree", "bush", "rock"],
    "wetland": ["tree", "bush", "rock"],
    "arid": ["barrel_cactus", "dead_tree", "rock"],
    "tundra": ["pine", "dead_tree", "rock"],
}
_KIND_KEY = {k: i for i, k in enumerate(
    ["tree", "bush", "rock", "pine", "barrel_cactus", "dead_tree"])}


# --- shared texel helpers ----------------------------------------------------

def _grid(w, h):
    return np.mgrid[0:h, 0:w].astype(np.float64)   # yy, xx


def _dome_light(w, h, cx, cy, R, base=0.5, amp=0.5, lx=-0.5, ly=-0.62, lz=0.60):
    """Hemisphere (Lambert) shading over a disc of radius R centred at (cx,cy).
    This is the trick that makes a FLAT billboard read as a rounded 3D volume:
    treat each pixel as a point on a dome, dot its normal with an upper-left light."""
    yy, xx = _grid(w, h)
    nx = (xx - cx) / R
    ny = (yy - cy) / R
    z = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
    ln = math.sqrt(lx * lx + ly * ly + lz * lz)
    ndl = (nx * lx + ny * ly + z * lz) / ln
    return base + amp * ndl


def _ramp3(pal, t):
    """Flat colour from a 3-stop palette at brightness t in [0,1] (shadow→base→high)."""
    t = max(0.0, min(1.0, t))
    if t < 0.5:
        f, a, b = t / 0.5, pal.shadow, pal.base
    else:
        f, a, b = (t - 0.5) / 0.5, pal.base, pal.highlight
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def _texel_layer(w, h, mask, light, pal, rng, bands=5, dither=0.9):
    block = max(1, round(min(w, h) / 44))
    # organic (noise) dither instead of the regular Bayer grid -> softer, less halftone
    field = _noise(rng, w, h, base_period=max(4, min(w, h) // 8), octaves=2)
    color = texelize(pal, np.clip(light, 0, 1), bands, dither, block, field=field)
    out = np.zeros((h, w, 4), np.uint8)
    out[..., :3] = np.clip(color, 0, 255).astype(np.uint8)
    out[..., 3] = np.where(mask, 255, 0)
    return out


def _compose(w, h, layers, contact=None):
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if contact:
        cx, cy, rw = contact
        d = ImageDraw.Draw(base)
        # 2:1 iso ground footprint: a flattened disc under the object so it plants on
        # the diamond grid (the object's own base pixels occlude the near half).
        d.ellipse([cx - rw, cy - rw * 0.62, cx + rw, cy + rw * 0.10], fill=(12, 10, 8, 95))
        d.ellipse([cx - rw * 0.6, cy - rw * 0.40, cx + rw * 0.6, cy + rw * 0.02],
                  fill=(10, 8, 6, 70))
    for arr in layers:
        base.alpha_composite(Image.fromarray(arr, "RGBA"))
    return np.array(base)


def _noise(rng, w, h, base_period=6, octaves=3):
    n = fractal_noise_2d(rng, max(w, h), base_period=base_period, octaves=octaves)
    return n[:h, :w]


def _canopy_layer(rng, w, h, cx, cy, R, fol, phi=0.0):
    """Clumped foliage mass: several distinct lobes, EACH with its own hemisphere
    highlight (like the leaf-cluster lobes in hand-drawn iso trees) rather than one
    smooth dome. Lobes are placed by azimuth around the crown centre, so passing a
    facing angle `phi` rotates the clumps — the same tree seen from another side.
    All randomness is drawn up-front so only `phi` changes between facings."""
    n = int(rng.integers(4, 6))
    lobes = []
    for i in range(n):
        ang = rng.uniform(0, 2 * math.pi)
        rr = 0.0 if i == 0 else rng.uniform(0.28, 0.52) * R      # one central + satellites
        lr = rng.uniform(0.52, 0.74) * R
        subs = [(rng.uniform(-0.28, 0.28), rng.uniform(-0.28, 0.28), rng.uniform(0.66, 1.0))
                for _ in range(int(rng.integers(2, 4)))]
        lobes.append((ang, rr, lr, subs))

    mimg = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mimg)
    light = np.full((h, w), -9.0)
    for ang, rr, lr, subs in lobes:
        lx = cx + math.cos(ang + phi) * rr
        ly = cy + math.sin(ang + phi) * rr * 0.72               # iso-squashed vertical
        for jx, jy, js in subs:
            bx, by, r = lx + jx * lr, ly + jy * lr, js * lr
            md.ellipse([bx - r, by - r, bx + r, by + r], fill=255)
        dl = _dome_light(w, h, lx - lr * 0.20, ly - lr * 0.22, lr * 1.15, base=0.52, amp=0.54)
        light = np.maximum(light, dl)                            # each clump keeps its cap
    mask = np.array(mimg) > 0
    light = np.where(light > -8, light, 0.4)
    light += (_noise(rng, w, h, base_period=4, octaves=3) - 0.5) * 0.22
    return _texel_layer(w, h, mask, light, fol, rng, bands=5, dither=0.7)


def _trunk_layer(rng, w, h, bx, top, bottom, half):
    mimg = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mimg).rectangle([bx - half, top, bx + half, bottom], fill=255)
    mask = np.array(mimg) > 0
    yy, xx = _grid(w, h)
    # cylinder cross-section so the trunk reads round, lit from the left
    xc = (xx - (bx - half * 0.4)) / (half * 1.7)
    light = 0.34 + 0.5 * np.clip(1.0 - xc * xc, 0.0, 1.0) + (_noise(rng, w, h, 3, 2) - 0.5) * 0.14
    return _texel_layer(w, h, mask, light, TRUNK, rng, bands=4, dither=0.6)


# --- object generators -------------------------------------------------------

def _tree(rng, size, fol, phi=0.0) -> np.ndarray:
    w, h = int(size * 0.82), int(size)
    bx, by = w // 2, h - 1
    th = h * 0.36
    trunk = _trunk_layer(rng, w, h, bx, by - th, by, max(2, w * 0.055))
    canopy = _canopy_layer(rng, w, h, bx, by - th - h * 0.28, h * 0.30, fol, phi)
    return _compose(w, h, [trunk, canopy], contact=(bx, by, w * 0.30))


def _bush(rng, size, fol, phi=0.0) -> np.ndarray:
    w, h = int(size * 0.7), int(size * 0.6)
    bx, by = w // 2, h - 1
    canopy = _canopy_layer(rng, w, h, bx, by - h * 0.42, h * 0.40, fol, phi)
    return _compose(w, h, [canopy], contact=(bx, by, w * 0.32))


def _pine(rng, size, fol, phi=0.0) -> np.ndarray:
    """Conifer built from many overlapping DROOPING branch tiers with scalloped,
    feathered bottom edges (spruce/fir), not stacked hard triangles. Each tier's
    lower edge dips into downward branch tips, tiers taper to a leader spike, and a
    fine needle-noise breaks the silhouette."""
    w, h = int(size * 0.64), int(size)
    bx, by = w // 2, h - 1
    trunk = _trunk_layer(rng, w, h, bx, by - h * 0.10, by, max(2, w * 0.05))
    mimg = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mimg)
    tiers = int(rng.integers(7, 10))
    top = h * 0.04
    bot = by - h * 0.08
    for k in range(tiers):
        t = k / max(1, tiers - 1)
        cy = top + t * (bot - top)
        halfw = (0.06 + 0.46 * t) * w                       # strong taper to a point
        tierh = (bot - top) / tiers * 2.4                   # tiers overlap heavily
        apex = (bx + rng.uniform(-1, 1) * w * 0.02, cy - tierh * 0.45)
        segs = 3 + int(7 * t)
        pts = [apex, (bx - halfw, cy + tierh * 0.10)]
        for i in range(segs + 1):                           # scalloped, drooping hem
            fx = bx - halfw + (2 * halfw) * i / segs
            dip = tierh * (0.62 if i % 2 == 0 else 0.30) * rng.uniform(0.85, 1.12)
            pts.append((fx, cy + dip))
        pts.append((bx + halfw, cy + tierh * 0.10))
        md.polygon(pts, fill=255)
    # leader spike at the very top
    md.polygon([(bx, top - h * 0.02), (bx - w * 0.03, top + h * 0.06),
                (bx + w * 0.03, top + h * 0.06)], fill=255)
    mask = np.array(mimg) > 0
    yy, xx = _grid(w, h)
    # cone shading: parabolic left->right rounding (cylinder cross-section) + top sheen,
    # so the conifer reads as a solid 3D cone rather than a flat triangle.
    xcone = (xx - bx) / (w * 0.5)
    cyl = np.clip(1.0 - xcone * xcone, 0.0, 1.0)
    light = 0.34 + 0.40 * cyl + (1 - yy / h) * 0.20
    light += (_noise(rng, w, h, 6, 3) - 0.5) * 0.18
    light += (_noise(rng, w, h, max(3, w // 12), 2) - 0.5) * 0.16   # fine needle grain
    foliage = _texel_layer(w, h, mask, light, fol, rng, bands=5, dither=0.7)
    return _compose(w, h, [trunk, foliage], contact=(bx, by, w * 0.34))


def _barrel_cactus(rng, size, fol=CACTUS, phi=0.0) -> np.ndarray:
    """Large ribbed barrel/column cactus with spines; optional arm. The arm sits at an
    azimuth around the column, so a facing angle `phi` swings it to the near/far/left/
    right side (or hides it when pointing toward/away from the camera)."""
    w, h = int(size * 0.5), int(size * 0.92)
    bx, by = w // 2, h - 1
    bw = w * 0.24
    top = by - (h - 4)
    arm_present = rng.random() < 0.75
    arm_az = rng.uniform(0, 2 * math.pi)
    arm_up = rng.uniform(0.35, 0.55)
    mimg = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mimg)
    md.rectangle([bx - bw, top + bw, bx + bw, by], fill=255)
    md.ellipse([bx - bw, top, bx + bw, top + 2 * bw], fill=255)
    dx = math.cos(arm_az + phi)
    if arm_present and abs(dx) > 0.30:
        side = 1 if dx > 0 else -1

        def rr(a, b):
            return (min(a, b), max(a, b))
        ax = bx + side * bw
        ay = by - h * arm_up
        x0, x1 = rr(ax, ax + side * bw * 1.5)
        md.rectangle([x0, ay, x1, ay + bw * 0.9], fill=255)
        vx0, vx1 = rr(ax + side * bw * 0.9, ax + side * bw * 1.9)
        md.rectangle([vx0, ay - h * 0.18, vx1, ay + bw], fill=255)
        md.ellipse([vx0, ay - h * 0.18 - bw, vx1, ay - h * 0.18 + bw], fill=255)
    mask = np.array(mimg) > 0
    yy, xx = _grid(w, h)
    ribs = 0.5 + 0.5 * np.sin(2 * np.pi * (xx - (bx - bw)) / (bw * 0.7))
    # cylinder shading: parabolic cross-section (bright band left of centre, dark
    # right edge) so the barrel reads as a rounded column, plus the vertical ribs.
    xcyl = (xx - (bx - bw * 0.35)) / (bw * 1.5)
    cyl = np.clip(1.0 - xcyl * xcyl, 0.0, 1.0)
    light = 0.32 + 0.50 * cyl + (ribs - 0.5) * 0.20
    light += (_noise(rng, w, h, 8, 2) - 0.5) * 0.08
    body = _texel_layer(w, h, mask, light, fol, rng, bands=5, dither=0.6)
    # spines as light dabs
    sp = Image.fromarray(body, "RGBA")
    sd = ImageDraw.Draw(sp)
    ys, xs = np.where(mask)
    if len(xs):
        for _ in range(int(rng.integers(10, 20))):
            i = int(rng.integers(0, len(xs)))
            sd.point((xs[i], ys[i]), fill=SPINE + (255,))
    return _compose(w, h, [np.array(sp)], contact=(bx, by, w * 0.32))


def _dead_tree(rng, size, fol=None, phi=0.0) -> np.ndarray:
    """Bare branching trunk, no foliage. Branches sit at azimuths around the trunk so
    a facing angle `phi` rotates their apparent horizontal spread."""
    w, h = int(size * 0.7), int(size)
    bx, by = w // 2, h - 1
    n = int(rng.integers(3, 6))
    branches = []                                                # draw randoms up-front
    for _ in range(n):
        branches.append((rng.uniform(0.30, 0.62),               # y0 fraction
                         rng.uniform(0, 2 * math.pi),            # azimuth
                         rng.uniform(0.14, 0.30),                # length frac
                         rng.uniform(0.45, 0.85),               # vertical rise frac
                         rng.random() < 0.6,                     # twig?
                         rng.uniform(-1, 1)))                    # twig jitter
    mimg = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mimg)
    md.line([(bx, by), (bx, by - h * 0.55)], fill=255, width=max(2, int(w * 0.07)))
    for y0f, baz, lnf, up, twig, tj in branches:
        y0 = by - h * y0f
        ln = h * lnf
        ex = bx + math.cos(baz + phi) * ln
        ey = y0 - up * ln
        md.line([(bx, y0), (ex, ey)], fill=255, width=max(1, int(w * 0.045)))
        if twig:
            md.line([(ex, ey), (ex + math.cos(baz + phi) * ln * 0.5 + tj * ln * 0.15,
                                ey - ln * 0.4)], fill=255, width=1)
    mask = np.array(mimg) > 0
    yy, xx = _grid(w, h)
    light = 0.55 + (bx - xx) / (w * 0.7) * 0.35 + (_noise(rng, w, h, 4, 2) - 0.5) * 0.15
    wood = _texel_layer(w, h, mask, light, DEADWOOD, rng, bands=4, dither=0.6)
    return _compose(w, h, [wood], contact=(bx, by, w * 0.24))


MOSS = (66, 92, 52)
LICHEN = (150, 158, 122)


def _rock(rng, size, fol=OBJ_ROCK, phi=0.0) -> np.ndarray:
    """Faceted low-poly boulder: an irregular apex, a jittered 2:1 ground ring, and a
    mid-belt, triangulated into angular facets flat-shaded by orientation with darker
    crease edges. Reads as a chunky, chipped rock sitting in the world — not a clean
    cube. Upper facets carry a mossy cast + lichen speckle (weathered, not freshly
    cut). Ring azimuth rotates with facing `phi` — the same boulder from another side."""
    dw = max(14, int(size * 0.78))
    dh = dw // 2
    bh = max(5, int(size * 0.24))                         # squat: boulder, not spire
    w, h = dw, dh + bh + 4
    cx = dw / 2.0
    gy = dh * 0.42 + bh                                   # ground-ring centre (contact)
    apex = (cx + rng.uniform(-dw * 0.14, dw * 0.06), rng.uniform(bh * 0.10, bh * 0.55))

    M = int(rng.integers(6, 9))
    ang0 = rng.uniform(0, math.pi)
    verts = [(rng.uniform(-0.24, 0.10),                   # radius jitter
              rng.uniform(-1, 1), rng.uniform(-1, 1)) for _ in range(M)]  # belt jitter
    ring, belt = [], []
    for i in range(M):
        a = ang0 + 2 * math.pi * i / M + phi             # facing rotates azimuth
        rr = 1.0 + verts[i][0]
        rx = cx + math.cos(a) * dw * 0.5 * rr
        ry = gy + math.sin(a) * dh * 0.5 * rr
        ring.append((rx, ry))
        belt.append((rx * 0.5 + apex[0] * 0.5 + verts[i][1] * dw * 0.04,
                     ry * 0.55 + apex[1] * 0.45 + verts[i][2] * bh * 0.06))

    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    d.ellipse([cx - dw * 0.5, gy - dh * 0.30, cx + dw * 0.5, gy + dh * 0.34], fill=(12, 10, 8, 85))

    tris = []
    for i in range(M):
        j = (i + 1) % M
        tris.append((apex, belt[i], belt[j], True))      # top cap facet (mossy)
        tris.append((belt[i], ring[i], ring[j], False))  # side facet
        tris.append((belt[i], ring[j], belt[j], False))  # side facet
    tris.sort(key=lambda t: sum(p[1] for p in t[:3]) / 3.0)  # back (small y) first

    for t in tris:
        poly = t[:3]
        is_top = t[3]
        ccx = sum(p[0] for p in poly) / 3.0
        ccy = sum(p[1] for p in poly) / 3.0
        lx = (cx - ccx) / (dw * 0.5)
        ly = (gy - ccy) / (dh * 0.5 + bh)
        lval = 0.50 + 0.22 * lx + 0.55 * ly + rng.uniform(-0.05, 0.05)
        col = list(_ramp3(fol, lval))
        moss = is_top and rng.random() < 0.6              # moss favours upward faces
        if moss:
            f = rng.uniform(0.30, 0.55)
            col = [int(col[k] * (1 - f) + MOSS[k] * f) for k in range(3)]
        d.polygon(list(poly), fill=tuple(col) + (255,),
                  outline=tuple(int(c * 0.6) for c in col) + (255,))

    # lichen / moss speckle on the stone surface
    arr = np.array(base)
    ys, xs = np.where(arr[..., 3] > 0)
    if len(xs):
        for _ in range(int(size * 0.14)):
            i = int(rng.integers(0, len(xs)))
            px, py = int(xs[i]), int(ys[i])
            spk = MOSS if (py < gy and rng.random() < 0.7) else LICHEN
            d.point((px, py), fill=spk + (255,))
    return np.array(base)


_GENS = {
    "tree": lambda rng, size, fol, phi: _tree(rng, size, fol, phi),
    "bush": lambda rng, size, fol, phi: _bush(rng, size, fol, phi),
    "pine": lambda rng, size, fol, phi: _pine(rng, size, fol, phi),
    "barrel_cactus": lambda rng, size, fol, phi: _barrel_cactus(rng, size, phi=phi),
    "dead_tree": lambda rng, size, fol, phi: _dead_tree(rng, size, phi=phi),
    "rock": lambda rng, size, fol, phi: _rock(rng, size, phi=phi),
}
_FOLIAGE = {"tree": DECIDUOUS, "bush": DECIDUOUS, "pine": PINE}


@dataclass
class ObjectSpec:
    seed: int = 1234
    size: int = 128
    variants: int = 6
    season: str = "summer"
    biome: str = "grassland"
    facings: int = 1                     # 1 = single sprite; 4 = N/E/S/W renders
    kinds: Tuple[str, ...] = ()          # empty -> use the biome catalog


# objects[kind] -> list of variants; each variant -> list of facing sprites (len 1 or 4)
Objects = Dict[str, List[List[np.ndarray]]]


def build_objects(spec: ObjectSpec) -> Objects:
    """Generate biome objects as variants × facings. Each facing shares the variant's
    random seed and differs only by an azimuth `phi`, so the 4 facings are the *same*
    object seen from N/E/S/W rather than four unrelated shapes."""
    kinds = spec.kinds or BIOME_OBJECTS.get(spec.biome, BIOME_OBJECTS["grassland"])
    F = 4 if spec.facings == 4 else 1
    out: Objects = {}
    for kind in kinds:
        fol = _season_palette(_FOLIAGE.get(kind, DECIDUOUS), spec.season)
        variants = []
        for v in range(spec.variants):
            faces = []
            for f in range(F):
                rng = derive_rng(spec.seed, 60, _KIND_KEY[kind], v)   # same each facing
                faces.append(_GENS[kind](rng, spec.size, fol, f * (math.pi / 2)))
            variants.append(faces)
        out[kind] = variants
    return out


def export_objects(objs: Objects, out_dir: str, name: str = "objects") -> Dict:
    """Atlas + manifest. Each variant exports its facing sprites in a row block; the
    manifest lists per-variant `facings` rects (index 0..3 = N/E/S/W camera facings),
    with a bottom-centre anchor so an engine can drop each sprite at a tile."""
    import json
    allspr = [s for lst in objs.values() for var in lst for s in var]
    cw = max(s.shape[1] for s in allspr)
    ch = max(s.shape[0] for s in allspr)
    kinds = list(objs.keys())
    F = max(len(var) for lst in objs.values() for var in lst)
    maxvar = max(len(lst) for lst in objs.values())
    atlas = np.zeros((len(kinds) * ch, maxvar * F * cw, 4), np.uint8)
    manifest = {"version": 2, "atlas": f"{name}.png", "cell": [cw, ch],
                "anchor": "bottom-centre", "facings": F,
                "facing_order": ["N", "E", "S", "W"][:F], "objects": {}}
    for r, k in enumerate(kinds):
        manifest["objects"][k] = {"variants": []}
        for vi, var in enumerate(objs[k]):
            rects = []
            for fi, spr in enumerate(var):
                col = vi * F + fi
                y, x = r * ch, col * cw
                hh, ww = spr.shape[:2]
                atlas[y:y + hh, x + (cw - ww) // 2:x + (cw - ww) // 2 + ww] = spr
                rects.append({"rect": [x, y, cw, ch]})
            manifest["objects"][k]["variants"].append({"facings": rects})
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, "RGBA").save(out / f"{name}.png")
    with open(out / f"{name}.manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def scene_preview(spec: ObjectSpec, out_path: str, gw: int = 10, gh: int = 10) -> str:
    """Composite the biome's objects onto an isometric ground plane so they can be
    judged in context (a '3D' view) rather than on a flat sheet."""
    import os
    import shutil
    import tempfile
    from .config import TileConfig
    from .generator import build
    from .field import TerrainSheets
    from .assemble import render_map

    cfg = TileConfig(seed=spec.seed, map_seed=spec.seed, biome=spec.biome,
                     season=spec.season, tile_size=96, texture_res=64)
    gen = build(cfg)
    sheets = TerrainSheets(cfg, macro=6)
    tmp = tempfile.mkdtemp()
    gp = os.path.join(tmp, "ground.png")
    render_map(gen, gp, gw=gw, gh=gh, sheets=sheets)
    ground = Image.open(gp).convert("RGBA")
    dw, dh = cfg.diamond_w, cfg.diamond_h
    off_x = (gh - 1) * dw // 2

    from dataclasses import replace
    objs = build_objects(replace(spec, facings=1))             # single camera scene
    kinds = list(objs)
    rng = derive_rng(spec.seed, 90)
    placements = []
    for gy in range(gh):
        for gx in range(gw):
            if rng.random() < 0.22:
                k = kinds[int(rng.integers(0, len(kinds)))]
                placements.append((gx, gy, k, int(rng.integers(0, len(objs[k])))))
    placements.sort(key=lambda p: p[0] + p[1])                 # back-to-front
    for gx, gy, k, v in placements:
        spr = objs[k][v][0]
        im = Image.fromarray(spr, "RGBA")
        cx = (gx - gy) * (dw // 2) + off_x + dw // 2
        cy = (gx + gy) * (dh // 2) + dh // 2
        ground.alpha_composite(im, (int(cx - spr.shape[1] // 2), int(cy - spr.shape[0])))
    shutil.rmtree(tmp, ignore_errors=True)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    ground.convert("RGB").save(out_path)
    return out_path


def contact_sheet(objs: Objects, out_path: str, bg=(70, 96, 74)) -> str:
    """Grid: one row per kind, columns = each variant's facings laid out together
    (with a thin gap between variant groups) so the 4 sides are visible side by side."""
    allspr = [s for lst in objs.values() for var in lst for s in var]
    cw = max(s.shape[1] for s in allspr)
    ch = max(s.shape[0] for s in allspr)
    kinds = list(objs.keys())
    F = max(len(var) for lst in objs.values() for var in lst)
    maxvar = max(len(lst) for lst in objs.values())
    pad, gap = 8, 14
    cols = maxvar * F
    W = cols * cw + (maxvar + 1) * gap
    H = len(kinds) * (ch + pad) + pad
    canvas = Image.new("RGB", (W, H), bg)
    for r, k in enumerate(kinds):
        for vi, var in enumerate(objs[k]):
            for fi, spr in enumerate(var):
                hh, ww = spr.shape[:2]
                x = gap + vi * (F * cw + gap) + fi * cw + (cw - ww) // 2
                y = pad + r * (ch + pad) + (ch - hh)
                im = Image.fromarray(spr, "RGBA")
                canvas.paste(im, (x, y), im)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path
