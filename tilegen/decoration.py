"""Decoration layer (texel-art style), drawn as a separate layer.

To match the tiles, props are authored at the base texel resolution
(`texel_max_res`) with flat palette-step shading and hard (aliased) edges, then
point-scaled up to tile_size — same author-low/scale-up approach as the terrain.
This keeps the chunky texel character instead of smooth anti-aliased sprites.

Prop types and placement rules:
    grass_tuft  tall dynamic blade clumps             -> grass tops
    flower      stem + petalled head                  -> grass tops (sparse)
    rock        boulder, small and large variants     -> grass/dirt (sparse)
    pebble      small stone cluster                   -> dirt tops
    scree       scattered loose rock fragments        -> dirt tops
    reed        tall thin stalks                       -> land beside water

Static water spray is intentionally NOT placed here — it belongs in the animation
loop; static blobs read poorly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

import math
import numpy as np
from PIL import Image, ImageDraw

from .config import TileConfig, Palette
from .texel import texelize
from .util import derive_rng

GROUND_TYPES = {"grass_tuft", "flower", "pebble", "scree", "rock", "reed"}

ROCK_PAL = Palette(shadow=(66, 62, 56), base=(112, 106, 96), highlight=(158, 152, 138))
# a few rock tints so scattered stones aren't all identical grey
ROCK_PALS = [
    Palette((60, 58, 54), (100, 96, 88), (142, 138, 128)),   # cool grey
    Palette((66, 60, 50), (106, 96, 80), (148, 136, 114)),   # warm tan-grey
    Palette((58, 62, 52), (96, 102, 84), (136, 144, 116)),   # mossy grey-green
]
FLOWER_HEADS = [(212, 70, 86), (236, 196, 74), (244, 244, 248), (178, 124, 214),
                (240, 148, 70), (228, 120, 170), (110, 160, 226), (236, 110, 96)]
FLOWER_CENTERS = [(248, 226, 140), (250, 240, 170), (210, 150, 70)]
REED_PAL = Palette(shadow=(70, 82, 40), base=(112, 124, 64), highlight=(160, 168, 100))
CATTAIL_HEAD = (92, 58, 34)                                    # brown sausage head
CACTUS_PAL = Palette(shadow=(40, 78, 44), base=(70, 120, 64), highlight=(120, 168, 96))
CACTUS_SPINE = (222, 212, 150)
CACTUS_FLOWERS = [(230, 120, 150), (236, 196, 74), (232, 110, 96)]

LILY_PAL = Palette(shadow=(40, 78, 52), base=(66, 116, 74), highlight=(104, 152, 100))
LILY_FLOWERS = [(244, 244, 248), (236, 170, 196), (240, 210, 120)]
TUMBLE_PAL = Palette(shadow=(96, 74, 44), base=(140, 112, 68), highlight=(178, 150, 100))
EVERGREEN_PAL = Palette(shadow=(30, 60, 42), base=(48, 88, 56), highlight=(86, 124, 78))

_VARIANT_COUNTS = {
    "grass_tuft": 8, "flower": 6, "pebble": 5, "scree": 5, "rock": 6, "reed": 5,
    "cattail": 6, "prickly_pear": 5, "cactus": 5,
    "lily_pad": 5, "tumbleweed": 5, "evergreen": 5,
}

# which extra ground props each biome gets (beyond the universal grass_tuft + pebble).
# NOTE: standing features (pines, barrel cacti, trees) live in the Object Generator,
# not here — decorations are small ground cover only.
BIOME_PROPS = {
    "wetland": ["cattail", "lily_pad"],
    "arid": ["prickly_pear"],                 # small pads only (tumbleweed retired)
    # tundra: pines are objects; no special ground deco
}

# props that lie flat on the surface (centre anchor), not standing (bottom anchor)
FLAT_PROPS = {"lily_pad"}


def _img(w: int, h: int):
    im = Image.new("RGBA", (max(2, w), max(2, h)), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)


def _arr(img):
    return np.array(img)


def _upscale(a: np.ndarray, f: int) -> np.ndarray:
    return a if f <= 1 else np.repeat(np.repeat(a, f, 0), f, 1)


# --- prop generators (drawn at base texel resolution, aliased/crisp) ---------

def _grass_tuft(rng, base, pal: Palette) -> np.ndarray:
    """A low, wide, DENSE patch of short near-vertical blades rooted across a span —
    the tile's own grass standing up and catching light. Blades are short and fairly
    uniform (no lone strands); occasionally one slightly longer accent blade adds
    variety."""
    w, h = int(base * 0.60), int(base * 0.34)
    patch = base * 0.30                                # short blade patch height
    img, d = _img(w, h)
    by = h - 1
    sh, bs, hi = pal.shadow, pal.base, pal.highlight
    # subtle grounding shadow first (two soft ellipses, low alpha, slight light-dir
    # offset) so the tuft separates from the seamless grass instead of dissolving in
    d.ellipse([w * 0.18, by - 2, w * 0.90, by + 1], fill=(20, 26, 14, 38))
    d.ellipse([w * 0.26, by - 1, w * 0.84, by + 1], fill=(16, 22, 12, 66))
    n = int(rng.integers(22, 32))                     # dense
    for _ in range(n):
        rootx = rng.uniform(0.06, 0.94) * w
        lean = rng.uniform(-0.22, 0.22)
        length = rng.uniform(0.55, 0.95) * patch      # short, fairly uniform
        midx = rootx + lean * w * 0.12
        midy = by - length * 0.55
        tipx = rootx + lean * w * 0.30
        lit = rng.random()
        d.line([(rootx, by), (midx, midy)], fill=(sh if lit > 0.82 else bs) + (255,), width=1)
        d.line([(midx, midy), (tipx, by - length)], fill=(hi if lit < 0.62 else bs) + (255,), width=1)
    return _arr(img)


def _petal(d, cx, cy, ang, pr, head, light):
    """An organic two-tone petal: stacked circles along the radial line (fat middle,
    rounded tip), with a lighter outer half."""
    steps = 4
    for i in range(steps):
        t = (i + 1) / steps
        px = cx + math.cos(ang) * pr * t
        py = cy + math.sin(ang) * pr * t
        r = pr * (0.5 - abs(t - 0.55) * 0.5)          # fat in the middle, tapered ends
        r = max(0.8, r)
        col = light if t > 0.55 else head
        d.ellipse([px - r, py - r, px + r, py + r], fill=col + (255,))


def _flower(rng, base, pal: Palette) -> np.ndarray:
    """Small wildflower, two-tone and slightly irregular so it reads organic rather
    than a flat blocky bloom. Two forms: rounded bloom and a tiny floret sprig."""
    w, h = int(base * 0.30), int(base * 0.46)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    stem = _mix(pal.shadow, pal.base, 0.45)
    cx, cy = bx + int(rng.uniform(-1, 1)), int(h * 0.30)
    head = FLOWER_HEADS[int(rng.integers(0, len(FLOWER_HEADS)))]
    light = _mix(head, (255, 255, 255), 0.32)
    ctr = FLOWER_CENTERS[int(rng.integers(0, len(FLOWER_CENTERS)))]

    d.line([(bx, by), (cx, cy)], fill=stem + (255,), width=1)
    if rng.random() < 0.7:                            # rounded two-tone bloom
        npet = int(rng.integers(5, 7))
        a0 = rng.uniform(0, math.pi)
        for k in range(npet):
            a = a0 + 2 * math.pi * k / npet
            pr = max(2.2, w * rng.uniform(0.34, 0.46))   # irregular petal length
            _petal(d, cx, cy, a, pr, head, light)
        r = max(1.2, w * 0.16)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ctr + (255,))
    else:                                            # tiny floret sprig (varied tints)
        for _ in range(int(rng.integers(4, 7))):
            fx = cx + rng.uniform(-1, 1) * w * 0.32
            fy = cy + rng.uniform(-1, 1) * h * 0.12
            c = head if rng.random() < 0.6 else light
            d.ellipse([fx - 1.4, fy - 1.4, fx + 1.4, fy + 1.4], fill=c + (255,))
    return _arr(img)


def _boulder(rng, base, pal: Palette, big: bool) -> np.ndarray:
    """Texel stone: a rounded silhouette filled with a top->bottom light gradient
    (lit from upper-left), texel-quantised so it steps like stone facets, with a soft
    contact shadow composited beneath. No highlight orb, no centred seam."""
    s = 0.46 if big else 0.30
    w, h = max(6, int(base * s)), max(5, int(base * s * 0.78))
    bx, by = w // 2, h - 1
    rx, ry = w * 0.44, h * 0.94
    cy = by - ry * 0.5
    # silhouette polygon (jittered dome, flat base)
    nn = 16
    top = []
    for k in range(nn + 1):
        a = math.pi * k / nn
        jr = rng.uniform(0.86, 1.0)
        x = bx - math.cos(a) * rx * jr
        y = min(cy - math.sin(a) * ry * jr, by)
        top.append((x, y))
    sil = top + [(bx + rx * 0.72, by), (bx - rx * 0.72, by)]
    mimg = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mimg).polygon(sil, fill=255)
    mask = np.array(mimg) > 0
    topy = min(p[1] for p in top)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    vert = np.clip(1.0 - (yy - topy) / max(1.0, by - topy), 0, 1)   # 1 top .. 0 base
    light = 0.34 + 0.60 * vert + (0.5 - xx / w) * 0.16             # lit from upper-left
    light = light + (rng.random((h, w)) - 0.5) * 0.10              # grain
    color = texelize(pal, np.clip(light, 0, 1), 4, 0.7, 1)

    stone = np.zeros((h, w, 4), dtype=np.uint8)
    stone[..., :3] = np.clip(color, 0, 255).astype(np.uint8)
    stone[..., 3] = np.where(mask, 255, 0)

    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(out).ellipse([bx - rx * 0.8, by - 1, bx + rx * 0.8, by + 1], fill=(14, 12, 10, 70))
    out.alpha_composite(Image.fromarray(stone, "RGBA"))
    return np.array(out)


def _pebble(rng, base, pal: Palette) -> np.ndarray:
    w, h = int(base * 0.34), int(base * 0.22)
    img, d = _img(w, h)
    for _ in range(int(rng.integers(2, 5))):
        cx = rng.uniform(0.2, 0.8) * w
        cy = rng.uniform(0.5, 0.92) * h
        rx = rng.uniform(0.13, 0.21) * w
        ry = max(1.0, rx * 0.7)
        d.ellipse([cx - rx, cy - ry * 0.6, cx + rx, cy + ry * 0.6], fill=(12, 10, 8, 70))  # contact
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry * 0.5], fill=pal.base + (255,))      # body
        d.ellipse([cx - rx * 0.6, cy - ry, cx + rx * 0.25, cy - ry * 0.2],
                  fill=pal.highlight + (255,))                                             # lit top
    return _arr(img)


def _scree(rng, base, pal: Palette) -> np.ndarray:
    """Scattered loose rock fragments (angular debris)."""
    w, h = int(base * 0.55), int(base * 0.34)
    img, d = _img(w, h)
    for _ in range(int(rng.integers(9, 16))):
        cx = rng.uniform(0.1, 0.9) * w
        cy = rng.uniform(0.35, 0.95) * h
        r = rng.uniform(0.6, 1.8)
        g = int(rng.integers(96, 156))
        tone = (g, g - 8, g - 16)
        # tiny angular chip (triangle/quad)
        k = int(rng.integers(3, 5))
        pts = [(cx + math.cos(2 * math.pi * j / k + rng.uniform(0, 1)) * r,
                cy + math.sin(2 * math.pi * j / k + rng.uniform(0, 1)) * r) for j in range(k)]
        d.polygon(pts, fill=tone + (255,))
    return _arr(img)


def _reed(rng, base, pal: Palette) -> np.ndarray:
    w, h = int(base * 0.28), int(base * 0.72)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    shades = pal.as_list()
    for _ in range(int(rng.integers(3, 6))):
        lean = rng.uniform(-0.3, 0.3)
        length = rng.uniform(0.7, 1.0) * (h - 2)
        ci = int(rng.integers(0, 3))
        d.line([(bx, by), (bx + lean * w * 0.4, by - length)], fill=shades[ci] + (255,), width=1)
    return _arr(img)


def _cattail(rng, base, pal: Palette) -> np.ndarray:
    """Wetland cattail: broad basal leaves + tall stalks topped with brown seed-heads."""
    w, h = int(base * 0.40), int(base * 1.0)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    sh, bs, hi = pal.shadow, pal.base, pal.highlight
    # broad basal leaves (tapered blades) fanning out
    for _ in range(int(rng.integers(2, 4))):
        side = 1 if rng.random() < 0.5 else -1
        lh = h * rng.uniform(0.42, 0.72)
        bw = max(2.0, w * rng.uniform(0.10, 0.16))
        tipx = bx + side * w * rng.uniform(0.18, 0.42)
        tipy = by - lh
        midx = bx + side * w * 0.10
        col = bs if rng.random() < 0.6 else sh
        d.polygon([(bx - bw * 0.4, by), (bx + bw * 0.4, by),
                   (midx + bw * 0.2, by - lh * 0.5), (tipx, tipy)], fill=col + (255,))
    # stalks + seed-heads
    for _ in range(int(rng.integers(3, 6))):
        lean = rng.uniform(-0.14, 0.14)
        length = rng.uniform(0.78, 1.0) * (h - 2)
        tipx, tipy = bx + lean * w * 0.4, by - length
        d.line([(bx, by), (tipx, tipy)], fill=bs + (255,), width=1)
        if rng.random() < 0.7:
            hh = length * rng.uniform(0.20, 0.28)
            hw = max(1.6, w * 0.11)
            hy = tipy + length * 0.08
            d.rounded_rectangle([tipx - hw, hy, tipx + hw, hy + hh],
                                radius=hw, fill=CATTAIL_HEAD + (255,))
            d.line([(tipx - hw * 0.4, hy + 1), (tipx - hw * 0.4, hy + hh - 1)],
                   fill=_mix(CATTAIL_HEAD, (255, 240, 210), 0.35) + (255,), width=1)  # lit edge
            d.line([(tipx, hy - hh * 0.35), (tipx, hy)], fill=hi + (255,), width=1)    # spike
    return _arr(img)


def _prickly_pear(rng, base, pal: Palette) -> np.ndarray:
    """Arid prickly pear: clustered pads, 3-tone shading, rows of spines, blooms."""
    w, h = int(base * 0.54), int(base * 0.54)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    d.ellipse([bx - w * 0.30, by - 2, bx + w * 0.30, by + 1], fill=(14, 14, 10, 60))  # contact
    dark = pal.shadow
    pads = [(bx, by - h * 0.20, w * 0.25, h * 0.25, 0.0)]
    pads.append((bx - w * 0.22, by - h * 0.42, w * 0.19, h * 0.22, -0.3))
    if rng.random() < 0.85:
        pads.append((bx + w * 0.22, by - h * 0.40, w * 0.18, h * 0.21, 0.3))
    if rng.random() < 0.5:
        pads.append((bx + w * 0.02, by - h * 0.62, w * 0.15, h * 0.17, 0.0))
    tops = []
    for (cx, cy, rx, ry, _t) in pads:
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=dark + (255,))          # rim
        d.ellipse([cx - rx * 0.9, cy - ry * 0.85, cx + rx * 0.9, cy + ry * 0.9], fill=pal.base + (255,))
        d.ellipse([cx - rx * 0.85, cy - ry * 0.9, cx + rx * 0.1, cy], fill=pal.highlight + (255,))  # lit
        for iy in range(-1, 2):                                                        # spine rows
            for ix in range(-1, 2):
                d.point((cx + ix * rx * 0.5, cy + iy * ry * 0.5), fill=CACTUS_SPINE + (255,))
        tops.append((cx, cy - ry))
    for (fx, fy) in tops:                                                              # blooms on some pads
        if rng.random() < 0.5:
            fc = CACTUS_FLOWERS[int(rng.integers(0, len(CACTUS_FLOWERS)))]
            d.ellipse([fx - 2, fy - 2, fx + 2, fy + 2], fill=fc + (255,))
            d.point((fx, fy), fill=(250, 240, 170, 255))
    return _arr(img)


def _cactus(rng, base, pal: Palette) -> np.ndarray:
    """Arid barrel/column cactus: a ribbed upright body with spines, rounded top."""
    w, h = int(base * 0.34), int(base * 0.62)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    d.ellipse([bx - w * 0.30, by - 2, bx + w * 0.30, by + 1], fill=(14, 14, 10, 60))
    bw = w * 0.26
    top = by - (h - 3)
    d.rectangle([bx - bw, top + bw, bx + bw, by], fill=pal.base + (255,))       # body
    d.ellipse([bx - bw, top, bx + bw, top + 2 * bw], fill=pal.base + (255,))    # rounded top
    d.rectangle([bx - bw, top + bw, bx - bw * 0.3, by], fill=pal.highlight + (255,))  # lit side
    for k in range(3):                                                          # ribs (dark)
        rx = bx - bw + (k + 1) * (2 * bw / 4)
        d.line([(rx, top + bw), (rx, by)], fill=pal.shadow + (255,), width=1)
    for _ in range(int(rng.integers(4, 8))):                                    # spines
        sx = bx + rng.uniform(-0.9, 0.9) * bw
        sy = top + bw + rng.uniform(0, 1) * (by - top - bw)
        d.point((sx, sy), fill=CACTUS_SPINE + (255,))
    return _arr(img)


def _lily_pad(rng, base, pal: Palette) -> np.ndarray:
    """Wetland lily pad(s), top-down: rimmed disc with radial veins, notch, ripple,
    and an occasional multi-petal lotus bloom."""
    w, h = int(base * 0.5), int(base * 0.32)
    img, d = _img(w, h)
    dark = pal.shadow
    pads = [(w * 0.5, h * 0.55, w * 0.34, None)]
    if rng.random() < 0.6:
        pads.append((w * rng.uniform(0.15, 0.85), h * rng.uniform(0.3, 0.7), w * 0.20, None))
    for (cx, cy, rx, _n) in pads:
        ry = max(2.5, rx * 0.6)
        d.ellipse([cx - rx * 1.12, cy - ry * 1.12, cx + rx * 1.12, cy + ry * 1.12],
                  outline=None, fill=(210, 226, 224, 40))                     # faint ripple ring
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=dark + (255,))   # rim
        d.ellipse([cx - rx * 0.9, cy - ry * 0.9, cx + rx * 0.9, cy + ry * 0.9], fill=pal.base + (255,))
        d.ellipse([cx - rx * 0.85, cy - ry * 0.9, cx + rx * 0.2, cy], fill=pal.highlight + (255,))  # lit
        for k in range(6):                                                    # radial veins
            a = math.pi * (0.15 + 0.7 * k / 5)
            d.line([(cx, cy), (cx + math.cos(a) * rx * 0.85, cy + math.sin(a) * ry * 0.85)],
                   fill=dark + (200,), width=1)
        d.polygon([(cx, cy), (cx + rx, cy - ry * 0.45), (cx + rx, cy + ry * 0.45)],
                  fill=(0, 0, 0, 0))                                          # notch
    if rng.random() < 0.5:                                                    # lotus bloom
        fc = LILY_FLOWERS[int(rng.integers(0, len(LILY_FLOWERS)))]
        cx, cy = pads[0][0] - pads[0][2] * 0.3, pads[0][1]
        for k in range(6):
            a = 2 * math.pi * k / 6
            px, py = cx + math.cos(a) * 2.2, cy + math.sin(a) * 1.6
            d.ellipse([px - 1.6, py - 1.6, px + 1.6, py + 1.6], fill=fc + (255,))
        d.ellipse([cx - 1.3, cy - 1.3, cx + 1.3, cy + 1.3], fill=(250, 238, 160, 255))
    return _arr(img)


def _tumbleweed(rng, base, pal: Palette) -> np.ndarray:
    """Arid tumbleweed: a wispy tangled brown ball of arcs."""
    w = h = int(base * 0.4)
    img, d = _img(w, h)
    bx, by = w // 2, int(h * 0.55)
    d.ellipse([bx - w * 0.22, h - 3, bx + w * 0.22, h - 1], fill=(14, 12, 10, 55))  # contact
    r = w * 0.42
    shades = pal.as_list()
    for _ in range(int(rng.integers(9, 15))):
        a0 = rng.uniform(0, 2 * math.pi)
        a1 = a0 + rng.uniform(0.8, 2.2)
        rr = rng.uniform(0.45, 1.0) * r
        box = [bx - rr, by - rr, bx + rr, by + rr]
        d.arc(box, math.degrees(a0), math.degrees(a1),
              fill=shades[int(rng.integers(0, 3))] + (255,), width=1)
    return _arr(img)


def _evergreen(rng, base, pal: Palette) -> np.ndarray:
    """Tundra evergreen sapling: stacked conifer tiers on a short trunk."""
    w, h = int(base * 0.42), int(base * 0.8)
    img, d = _img(w, h)
    bx, by = w // 2, h - 1
    d.ellipse([bx - w * 0.24, by - 2, bx + w * 0.24, by + 1], fill=(14, 16, 12, 60))
    trunk = (86, 62, 40)
    d.rectangle([bx - 1, by - h * 0.16, bx + 1, by], fill=trunk + (255,))
    tiers = int(rng.integers(3, 5))
    top = h * 0.06
    bottom = by - h * 0.14
    for k in range(tiers):
        t = k / max(1, tiers - 1)
        cy = top + t * (bottom - top)
        halfw = (0.14 + 0.30 * t) * w
        tierh = (bottom - top) / tiers * 1.5
        col = pal.highlight if k == 0 else (pal.base if k % 2 else pal.shadow)
        d.polygon([(bx, cy - tierh * 0.5), (bx - halfw, cy + tierh * 0.5),
                   (bx + halfw, cy + tierh * 0.5)], fill=col + (255,))
    return _arr(img)


def _mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


@dataclass
class DecoLayer:
    cfg: TileConfig
    sprites: Dict[str, List[np.ndarray]]
    placements: List[dict] = field(default_factory=list)
    by_cell: Dict[Tuple[int, int], List[dict]] = field(default_factory=dict)


def build_sprites(cfg: TileConfig) -> Dict[str, List[np.ndarray]]:
    base = min(cfg.tile_size, cfg.texel_max_res)
    uf = max(1, round(cfg.tile_size / base))
    grass, dirt = cfg.palette("grass"), cfg.palette("dirt")
    out: Dict[str, List[np.ndarray]] = {}

    out["grass_tuft"] = _variants(cfg, 0, _VARIANT_COUNTS["grass_tuft"],
                                  lambda r: _grass_tuft(r, base, grass), uf)
    out["pebble"] = _variants(cfg, 2, _VARIANT_COUNTS["pebble"],
                              lambda r: _pebble(r, base, ROCK_PALS[int(r.integers(0, len(ROCK_PALS)))]), uf)
    # biome-specific plants
    extra = BIOME_PROPS.get(cfg.biome, [])
    if "cattail" in extra:
        out["cattail"] = _variants(cfg, 6, _VARIANT_COUNTS["cattail"],
                                   lambda r: _cattail(r, base, REED_PAL), uf)
    if "prickly_pear" in extra:
        out["prickly_pear"] = _variants(cfg, 7, _VARIANT_COUNTS["prickly_pear"],
                                        lambda r: _prickly_pear(r, base, CACTUS_PAL), uf)
    if "cactus" in extra:
        out["cactus"] = _variants(cfg, 8, _VARIANT_COUNTS["cactus"],
                                  lambda r: _cactus(r, base, CACTUS_PAL), uf)
    if "lily_pad" in extra:
        out["lily_pad"] = _variants(cfg, 9, _VARIANT_COUNTS["lily_pad"],
                                    lambda r: _lily_pad(r, base, LILY_PAL), uf)
    if "evergreen" in extra:
        out["evergreen"] = _variants(cfg, 11, _VARIANT_COUNTS["evergreen"],
                                     lambda r: _evergreen(r, base, EVERGREEN_PAL), uf)
    # Standalone boulders / scree / flowers / reeds parked (generators still exist).
    return out


def _variants(cfg, key, n, fn, uf):
    rng = derive_rng(cfg.seed, 40, key)
    return [_upscale(fn(rng), uf) for _ in range(n)]


# default per-cell placement probabilities (configurable)
DEFAULT_DENSITY = {
    "grass_tuft": 0.32, "grass_tuft_edge": 0.55,
    "flower": 0.06,
    "rock": 0.05,
    "pebble": 0.38,
    "scree": 0.30,
    "reed": 0.40,
}

_DIRS = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}


def place(cfg: TileConfig, grid: np.ndarray, lvl: np.ndarray = None,
          sprites: Dict[str, List[np.ndarray]] = None, density: dict = None) -> DecoLayer:
    if sprites is None:
        sprites = build_sprites(cfg)
    dens = dict(DEFAULT_DENSITY)
    if density:
        dens.update(density)
    gh, gw = grid.shape
    rng = derive_rng(cfg.map_seed, 50)   # placement follows the map/layout seed
    placements: List[dict] = []

    def h(gx, gy):
        return int(lvl[gy, gx]) if lvl is not None else 0

    def borders_edge(gx, gy):
        t = grid[gy, gx]
        for dx, dy in _DIRS.values():
            nx, ny = gx + dx, gy + dy
            if not (0 <= nx < gw and 0 <= ny < gh):
                return True
            if grid[ny, nx] != t or h(nx, ny) != h(gx, gy):
                return True
        return False

    def near_water(gx, gy):
        for dx, dy in _DIRS.values():
            nx, ny = gx + dx, gy + dy
            if 0 <= nx < gw and 0 <= ny < gh and grid[ny, nx] == "water":
                return True
        return False

    def add(ptype, gx, gy, ox, oy):
        v = int(rng.integers(0, len(sprites[ptype])))
        placements.append({"type": ptype, "variant": v, "gx": int(gx), "gy": int(gy),
                           "ox": float(ox), "oy": float(oy), "flip": bool(rng.integers(0, 2))})

    for gy in range(gh):
        for gx in range(gw):
            t = grid[gy, gx]
            if t == "grass":
                p = dens["grass_tuft_edge"] if borders_edge(gx, gy) else dens["grass_tuft"]
                if rng.random() < p:
                    # keep tufts centred near water so blades don't overflow onto it
                    j = 0.10 if near_water(gx, gy) else 0.30
                    for _ in range(2 if rng.random() < 0.25 else 1):
                        add("grass_tuft", gx, gy, rng.uniform(-j, j), rng.uniform(-j * 0.6, j * 0.5))
            elif t == "dirt":
                if rng.random() < dens["pebble"]:
                    add("pebble", gx, gy, rng.uniform(-0.26, 0.26), rng.uniform(-0.12, 0.10))

            elif t == "water":
                if "lily_pad" in sprites and rng.random() < 0.28:
                    add("lily_pad", gx, gy, rng.uniform(-0.22, 0.22), rng.uniform(-0.14, 0.14))

            # biome plants on land
            if t in ("grass", "dirt"):
                if "cattail" in sprites and near_water(gx, gy) and rng.random() < 0.55:
                    add("cattail", gx, gy, rng.uniform(-0.22, 0.22), rng.uniform(-0.12, 0.10))
                if "prickly_pear" in sprites and rng.random() < 0.06:
                    add("prickly_pear", gx, gy, rng.uniform(-0.24, 0.24), rng.uniform(-0.12, 0.10))
                if "cactus" in sprites and rng.random() < 0.05:
                    add("cactus", gx, gy, rng.uniform(-0.22, 0.22), rng.uniform(-0.12, 0.10))
                if "evergreen" in sprites and rng.random() < 0.09:
                    add("evergreen", gx, gy, rng.uniform(-0.24, 0.24), rng.uniform(-0.12, 0.10))

    by_cell: Dict[Tuple[int, int], List[dict]] = {}
    for pl in placements:
        by_cell.setdefault((pl["gx"], pl["gy"]), []).append(pl)
    return DecoLayer(cfg=cfg, sprites=sprites, placements=placements, by_cell=by_cell)


def export_decorations(deco: DecoLayer, out_dir: str, name: str = "decorations") -> dict:
    import json
    cell_h = max(s.shape[0] for lst in deco.sprites.values() for s in lst)
    cell_w = max(s.shape[1] for lst in deco.sprites.values() for s in lst)
    types = list(deco.sprites.keys())
    cols = max(len(v) for v in deco.sprites.values())
    rows = len(types)
    atlas = np.zeros((rows * cell_h, cols * cell_w, 4), dtype=np.uint8)

    manifest = {
        "version": 1, "seed": deco.cfg.seed, "tile_size": deco.cfg.tile_size,
        "atlas": f"{name}.png", "cell": [cell_w, cell_h],
        "anchor": "ground props bottom-centre",
        "density": DEFAULT_DENSITY, "props": {}, "placements": deco.placements,
    }
    for r, ptype in enumerate(types):
        manifest["props"][ptype] = {"ground": ptype in GROUND_TYPES, "variants": []}
        for c, spr in enumerate(deco.sprites[ptype]):
            y, x = r * cell_h, c * cell_w
            hh, ww = spr.shape[:2]
            atlas[y:y + hh, x:x + ww] = spr
            manifest["props"][ptype]["variants"].append({"rect": [x, y, ww, hh]})

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGBA").save(out / f"{name}.png")
    with open(out / f"{name}.manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)
    return manifest
