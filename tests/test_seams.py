"""Seam + determinism tests. Run: python -m pytest -q   (or: python tests/test_seams.py)

The headline test is `test_edge_contract`: it proves the central strip of every
edge of every one of the 16 autotile masks is classified purely by that edge's
bit. That is the property that makes assembled maps seam-free.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tilegen.config import TileConfig
from tilegen import autotile
from tilegen.generator import build, _wiggle_field
from tilegen.atlas import export
from tilegen.noise import fractal_noise_2d
from tilegen.util import derive_rng

CFG = TileConfig(seed=1234, tile_size=64, texture_res=64)
RES = CFG.texture_res
MID = slice(RES // 2 - 2, RES // 2 + 2)   # central strip, avoids corners


def _wig():
    return _wiggle_field(CFG, 0, 1)


def test_toroidal_noise_wraps():
    """Seam (last->first column) discontinuity must be no worse than interior steps."""
    rng = derive_rng(7, 1)
    f = fractal_noise_2d(rng, 128, base_period=4, octaves=4)
    interior = np.mean(np.abs(np.diff(f, axis=1)))
    seam = np.mean(np.abs(f[:, 0] - f[:, -1]))
    assert seam <= interior * 1.6, f"horizontal seam {seam:.4f} vs interior {interior:.4f}"
    seam_v = np.mean(np.abs(f[0, :] - f[-1, :]))
    assert seam_v <= interior * 1.6


def test_edge_contract():
    """Central strip of each edge is pure B iff that edge's bit is set."""
    wig = _wig()
    for mask in autotile.ALL_MASKS:
        a = autotile.transition_alpha(CFG, mask, wig)
        checks = {
            autotile.N: a[0, MID],
            autotile.S: a[-1, MID],
            autotile.W: a[MID, 0],
            autotile.E: a[MID, -1],
        }
        for bit, strip in checks.items():
            if mask & bit:
                assert np.all(strip > 0.9), f"mask {mask} bit {bit}: edge should be B {strip}"
            else:
                assert np.all(strip < 0.1), f"mask {mask} bit {bit}: edge should be A {strip}"


def test_neighbor_edges_match():
    """East edge of an E-active tile equals West edge of a W-active neighbour (and inactive case)."""
    wig = _wig()
    # active pair: tiles sharing a B boundary
    e_active = autotile.transition_alpha(CFG, autotile.E, wig)
    w_active = autotile.transition_alpha(CFG, autotile.W, wig)
    assert np.allclose(e_active[MID, -1], w_active[MID, 0], atol=1e-6)
    # inactive pair: both pure A across the shared edge
    e_off = autotile.transition_alpha(CFG, autotile.N, wig)   # E bit off
    w_off = autotile.transition_alpha(CFG, autotile.N, wig)   # W bit off
    assert np.allclose(e_off[MID, -1], w_off[MID, 0], atol=1e-6)
    assert np.all(e_off[MID, -1] < 0.1)


def test_terrain_sheet_wraps():
    """Macro terrain sheet must be toroidal so the macro-block boundary is seamless."""
    from tilegen.field import TerrainSheets
    sheets = TerrainSheets(CFG, macro=4)
    for t in CFG.terrains():
        s = sheets.sheets[t].astype(np.float64)
        interior = np.mean(np.abs(np.diff(s, axis=1)))
        seam = np.mean(np.abs(s[:, 0] - s[:, -1]))
        assert seam <= interior * 1.8 + 1.0, f"{t} sheet seam {seam:.3f} vs interior {interior:.3f}"


def test_determinism():
    g1 = build(CFG)
    g2 = build(CFG)
    for t in CFG.terrains():
        assert np.array_equal(g1.canonical[t], g2.canonical[t])
    for s1, s2 in zip(g1.sets, g2.sets):
        for m in range(16):
            assert np.array_equal(s1.tiles[m].diamond, s2.tiles[m].diamond)


def test_different_seed_differs():
    g1 = build(TileConfig(seed=1, tile_size=64, texture_res=64))
    g2 = build(TileConfig(seed=2, tile_size=64, texture_res=64))
    assert not np.array_equal(g1.canonical["grass"], g2.canonical["grass"])


def test_height_grid_range_and_determinism():
    from tilegen.elevation import height_grid
    a = height_grid(CFG, 24, 24, depths=4)
    b = height_grid(CFG, 24, 24, depths=4)
    assert a.min() >= 0 and a.max() <= 3
    assert np.array_equal(a, b)


def test_elevation_render_writes(tmp_path=None):
    import tempfile
    from tilegen.elevation import render_height_map
    d = tmp_path or tempfile.mkdtemp()
    gen = build(CFG)
    p = render_height_map(gen, str(Path(d) / "elev.png"), gw=12, gh=12, depths=4)
    assert Path(p).exists()


def test_decorations_deterministic():
    from tilegen.decoration import build_sprites, place
    from tilegen.elevation import height_grid, terrain_from_height
    s1 = build_sprites(CFG)
    s2 = build_sprites(CFG)
    for k in s1:
        for a, b in zip(s1[k], s2[k]):
            assert np.array_equal(a, b), f"sprite {k} not deterministic"
    lvl = height_grid(CFG, 16, 16, 4)
    grid = terrain_from_height(CFG, 16, 16, lvl)
    p1 = place(CFG, grid, lvl, s1).placements
    p2 = place(CFG, grid, lvl, s2).placements
    assert p1 == p2


def test_export_roundtrip(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    gen = build(CFG)
    manifest = export(gen, str(d), name="t")
    assert (Path(d) / "t.png").exists()
    assert (Path(d) / "t.manifest.json").exists()
    assert len(manifest["transition_sets"]) == len(CFG.transitions())
    for s in manifest["transition_sets"]:
        assert len(s["tiles"]) == 16


def test_godot_export(tmp_path=None):
    import tempfile
    from tilegen.export import write_godot
    d = tmp_path or tempfile.mkdtemp()
    gen = build(CFG)
    manifest = export(gen, str(d), name="t")
    paths = write_godot(manifest, str(d), name="t")
    tres = Path(paths["tres"]).read_text()
    assert 'type="TileSet"' in tres and "tile_shape = 1" in tres
    assert f"Vector2i({CFG.diamond_w}, {CFG.diamond_h})" in tres
    assert "TileSetAtlasSource" in tres and "0:" in tres        # at least one tile
    gd = Path(paths["gdscript"]).read_text()
    assert "func paint" in gd and "pick_atlas_coords" in gd


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:  # noqa
            failed += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
