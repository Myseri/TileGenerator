#!/usr/bin/env python3
"""Desktop GUI for the procedural tileset generator (Tkinter, no extra deps).

    python app.py

Controls on the left (seed, biome, tile size, elevation, map size, toggles, and a
3-stop colour picker per terrain), live preview on the right. Generation runs on a
background thread so the window stays responsive.
"""
from __future__ import annotations

import atexit
import os
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, colorchooser, filedialog, messagebox

from PIL import Image, ImageTk

from tilegen.config import (TileConfig, Palette, TERRAINS, BIOMES,
                            SEASONS, GROUND_COVERS, seasoned_palettes)
from tilegen.pipeline import generate
from tilegen import objects as objmod

TILE_SIZES = ["64", "128", "256"]
TERRAINS_UI = ["grass", "dirt", "water"]
STOPS = ["shadow", "base", "highlight"]
PREVIEW_MAX = (760, 600)


def _rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


class _Tooltip:
    """Lightweight hover tooltip (Tkinter has none built in)."""
    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 16
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, justify="left", background="#ffffe0",
                 foreground="#222", relief="solid", borderwidth=1,
                 wraplength=280, padx=6, pady=4).pack()

    def _hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class App:
    def __init__(self, controller):
        self.controller = controller
        self.root = tk.Toplevel(controller.root)   # peer window (not the hidden root)
        self.root.title("Tilegen — Terrain Generator")
        self.root.minsize(940, 560)
        self.root.geometry("1200x780")
        self.root.protocol("WM_DELETE_WINDOW", lambda: controller.close("terrain"))

        self.q: queue.Queue = queue.Queue()
        self.results: dict = {}
        self._preview_img = None  # keep a reference so Tk doesn't GC it
        # renders go to a temp working dir; only copied out when the user hits Save
        self.tmp = tempfile.mkdtemp(prefix="tilegen_terrain_")
        atexit.register(self.cleanup)

        # --- state vars
        self.map_seed = tk.StringVar(value="1234")     # layout: terrain + heights
        self.tex_seed = tk.StringVar(value="1234")     # tile art / noise / brush
        self.biome = tk.StringVar(value="grassland")
        self.season = tk.StringVar(value="summer")
        self.ground_cover = tk.StringVar(value="none")
        self.freeze_water = tk.BooleanVar(value=False)
        self._rot = 0          # preview rotation index (0..3), switches pre-rendered angles
        self._zoom = 1.0       # preview zoom factor
        self._base_img = None  # cached PIL image for current selection+angle
        self.tile_size = tk.StringVar(value="128")
        self.depths = tk.IntVar(value=4)
        self.map_w = tk.IntVar(value=24)
        self.map_h = tk.IntVar(value=24)
        self.macro = tk.IntVar(value=6)
        self.decorations = tk.BooleanVar(value=True)
        self.scatter_objects = tk.BooleanVar(value=False)
        self.godot = tk.BooleanVar(value=True)
        self.out_dir = tk.StringVar(value=os.path.abspath("output"))
        self.preview_choice = tk.StringVar(value="elevation_decorated")
        self.status = tk.StringVar(value="Ready.")
        # style controls (fine-tune the look after picking a texture seed)
        self.detail = tk.DoubleVar(value=TileConfig.detail_strength)
        self.brush_density = tk.DoubleVar(value=TileConfig.brush_density)
        self.brush_strength = tk.DoubleVar(value=TileConfig.brush_strength)
        self.bleed = tk.DoubleVar(value=TileConfig.boundary_bleed)
        self.bands = tk.DoubleVar(value=float(TileConfig.texel_bands))
        # palette hex per terrain/stop, seeded from the selected biome + season
        self.palette = self._biome_palette_hex()
        self._swatches = {}

        menubar = tk.Menu(self.root)
        gens = tk.Menu(menubar, tearoff=0)
        gens.add_command(label="Terrain Generator", command=controller.open_terrain)
        gens.add_command(label="Object Generator…", command=controller.open_objects)
        menubar.add_cascade(label="Generators", menu=gens)
        self.root.config(menu=menubar)

        self._build_layout()
        self.root.after(100, self._poll)

    @property
    def win(self):
        return self.root

    # ---------------------------------------------------------------- layout
    def _build_layout(self):
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(0, weight=1)

        # Left: scrollable controls (so nothing is ever off-screen)
        left = ttk.Frame(outer)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        canvas = tk.Canvas(left, borderwidth=0, highlightthickness=0, width=330)
        vsb = ttk.Scrollbar(left, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        controls = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=controls, anchor="nw")
        controls.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        def _wheel(e):
            canvas.yview_scroll(-1 if (e.delta > 0 or getattr(e, "num", 0) == 4) else 1, "units")
        canvas.bind_all("<MouseWheel>", _wheel)
        canvas.bind_all("<Button-4>", _wheel)
        canvas.bind_all("<Button-5>", _wheel)
        self._build_controls(controls)
        # size the viewport to the controls' natural width so nothing is clipped
        controls.update_idletasks()
        canvas.configure(width=controls.winfo_reqwidth())

        right = ttk.Frame(outer)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        self._build_preview(right)

        status = ttk.Label(self.root, textvariable=self.status, relief="sunken",
                           anchor="w", padding=(8, 3))
        status.pack(fill="x", side="bottom")

    def _build_controls(self, parent):
        gen = ttk.LabelFrame(parent, text="Generation", padding=8)
        gen.pack(fill="x")
        r = 0

        def row(label, widget):
            nonlocal r
            ttk.Label(gen, text=label).grid(row=r, column=0, sticky="w", pady=2)
            widget.grid(row=r, column=1, sticky="ew", pady=2, padx=(6, 0))
            r += 1
        gen.columnconfigure(1, weight=1)

        def seed_row(var, tip):
            f = ttk.Frame(gen)
            ent = ttk.Entry(f, textvariable=var, width=12)
            ent.pack(side="left", fill="x", expand=True)
            ttk.Button(f, text="🎲", width=3, command=lambda: self._randomize(var)).pack(side="left", padx=(4, 0))
            _Tooltip(ent, tip)
            return f
        row("Map seed", seed_row(self.map_seed, "Seed for the terrain + height LAYOUT (the map shape)."))
        row("Texture seed", seed_row(self.tex_seed,
            "Seed for the tile ART (noise/brush). Reroll for a new look on the same map."))
        biome_cb = ttk.Combobox(gen, textvariable=self.biome, values=list(BIOMES.keys()),
                                state="readonly")
        biome_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_biome_palette())
        _Tooltip(biome_cb, "Base ecosystem palette + plants (grassland, wetland cattails, "
                           "arid cacti, tundra).")
        row("Biome", biome_cb)
        season_cb = ttk.Combobox(gen, textvariable=self.season, values=SEASONS, state="readonly")
        season_cb.bind("<<ComboboxSelected>>", lambda e: self._on_season())
        _Tooltip(season_cb, "Colour filter over the biome: spring vibrant, fall gold/brown, "
                            "winter muted (auto-freezes water).")
        row("Season", season_cb)
        gc_cb = ttk.Combobox(gen, textvariable=self.ground_cover, values=GROUND_COVERS, state="readonly")
        _Tooltip(gc_cb, "Overlay on the ground: snow blanket (grass pokes through), "
                        "snow patches, or leaf litter.")
        row("Ground cover", gc_cb)
        freeze_cb = ttk.Checkbutton(gen, text="Freeze water (ice + frozen falls)",
                                    variable=self.freeze_water)
        freeze_cb.grid(row=r, column=0, columnspan=2, sticky="w", pady=2); r += 1
        _Tooltip(freeze_cb, "Render water as cracked ice and waterfalls as icicles.")
        row("Tile size", ttk.Combobox(gen, textvariable=self.tile_size, values=TILE_SIZES, state="readonly"))
        row("Elevation depths", ttk.Spinbox(gen, from_=1, to=6, textvariable=self.depths))
        row("Map width", ttk.Spinbox(gen, from_=8, to=40, textvariable=self.map_w))
        row("Map height", ttk.Spinbox(gen, from_=8, to=40, textvariable=self.map_h))
        row("Sheet period (macro)", ttk.Spinbox(gen, from_=2, to=12, textvariable=self.macro))
        ttk.Checkbutton(gen, text="Decorations", variable=self.decorations).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=2); r += 1
        obj_cb = ttk.Checkbutton(gen, text="Objects (scatter trees/rocks on map)",
                                 variable=self.scatter_objects)
        obj_cb.grid(row=r, column=0, columnspan=2, sticky="w", pady=2); r += 1
        _Tooltip(obj_cb, "Adds an 'elevation_objects' preview: biome objects scattered "
                         "on the terrain (trees, cacti, pines, boulders) at their heights.")
        ttk.Checkbutton(gen, text="Godot export (.tres + autotiler)", variable=self.godot).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=2); r += 1

        style = ttk.LabelFrame(parent, text="Style (fine-tune, then regenerate)", padding=8)
        style.pack(fill="x", pady=(10, 0))
        style.columnconfigure(1, weight=1)
        self._slider_updaters = []

        def slider(rr, label, var, lo, hi, tip, integer=False):
            lbl = ttk.Label(style, text=label)
            lbl.grid(row=rr, column=0, sticky="w")
            val = ttk.Label(style, width=5, anchor="e")

            def upd(*_):
                v = var.get()
                val.configure(text=(str(int(round(v))) if integer else f"{v:.2f}"))
            sc = ttk.Scale(style, from_=lo, to=hi, variable=var, command=lambda e: upd())
            sc.grid(row=rr, column=1, sticky="ew", padx=6)
            val.grid(row=rr, column=2, sticky="e")
            upd()
            self._slider_updaters.append(upd)
            _Tooltip(sc, tip)
            _Tooltip(lbl, tip)
        slider(0, "Detail", self.detail, 0.0, 0.5,
               "Fine grass-fleck surface texture. Higher = busier, more mottled ground.")
        slider(1, "Brush density", self.brush_density, 0.0, 0.15,
               "How many stamped grass/dirt marks per tile. Higher = denser texture.")
        slider(2, "Brush strength", self.brush_strength, 0.0, 1.5,
               "Contrast of the stamped marks. Higher = bolder blades and flecks.")
        slider(3, "Edge bleed", self.bleed, 0.05, 0.5,
               "How far one terrain stipples into its neighbour at borders. "
               "Higher = wider, softer transition.")
        slider(4, "Texel bands", self.bands, 3, 12,
               "Number of discrete shading steps per material. "
               "Fewer = chunkier, more retro; more = smoother.", integer=True)
        ttk.Button(style, text="Reset style", command=self._reset_style).grid(
            row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))

        pal = ttk.LabelFrame(parent, text="Palette (click a swatch)", padding=8)
        pal.pack(fill="x", pady=(10, 0))
        ttk.Label(pal, text="").grid(row=0, column=0)
        for c, s in enumerate(STOPS):
            ttk.Label(pal, text=s).grid(row=0, column=c + 1, padx=2)
        for ri, t in enumerate(TERRAINS_UI):
            ttk.Label(pal, text=t).grid(row=ri + 1, column=0, sticky="w", padx=(0, 6))
            self._swatches[t] = {}
            for c, s in enumerate(STOPS):
                # tk.Label (not Button): its bg colour renders on macOS too
                sw = tk.Label(pal, width=5, height=2, relief="ridge", bd=2,
                              bg=self.palette[t][s], cursor="hand2")
                sw.bind("<Button-1>", lambda e, t=t, s=s: self._pick_color(t, s))
                sw.grid(row=ri + 1, column=c + 1, padx=2, pady=2)
                self._swatches[t][s] = sw
        ttk.Button(pal, text="Reset to biome default", command=self._reset_palette).grid(
            row=len(TERRAINS_UI) + 1, column=0, columnspan=4, sticky="ew", pady=(6, 0))

        out = ttk.LabelFrame(parent, text="Save to (only written when you click Save)", padding=8)
        out.pack(fill="x", pady=(10, 0))
        out.columnconfigure(0, weight=1)
        ttk.Entry(out, textvariable=self.out_dir).grid(row=0, column=0, sticky="ew")
        ttk.Button(out, text="Browse…", command=self._browse).grid(row=0, column=1, padx=(4, 0))
        self.save_btn = ttk.Button(out, text="Save render → folder", command=self._save, state="disabled")
        self.save_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(out, text="Open folder", command=self._open_folder).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        self.gen_btn = ttk.Button(parent, text="Generate (preview only)", command=self._on_generate)
        self.gen_btn.pack(fill="x", pady=(12, 0), ipady=4)

    def _build_preview(self, parent):
        bar = ttk.Frame(parent)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(bar, text="Preview:").pack(side="left")
        self.preview_combo = ttk.Combobox(bar, textvariable=self.preview_choice,
                                          values=[], state="readonly", width=20)
        self.preview_combo.pack(side="left", padx=(6, 0))
        self.preview_combo.bind("<<ComboboxSelected>>", lambda e: self._select_preview())
        # rotate (cycles pre-rendered angles, no re-render) + zoom
        self.rot_btn = ttk.Button(bar, text="⟲", width=3, command=lambda: self._rotate(-1))
        self.rot_btn.pack(side="left", padx=(10, 0))
        ttk.Button(bar, text="⟳", width=3, command=lambda: self._rotate(1)).pack(side="left")
        ttk.Button(bar, text="–", width=3, command=lambda: self._zoom_by(1 / 1.25)).pack(side="left", padx=(10, 0))
        ttk.Button(bar, text="+", width=3, command=lambda: self._zoom_by(1.25)).pack(side="left")
        ttk.Button(bar, text="Fit", width=4, command=self._zoom_fit).pack(side="left", padx=(4, 0))

        # scrollable canvas so zoomed images can be panned by dragging
        self.canvas = tk.Canvas(parent, background="#141118", highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self._canvas_text = self.canvas.create_text(
            10, 10, anchor="nw", fill="#888", text="Set parameters and click Generate.")
        self.canvas.bind("<ButtonPress-1>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B1-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom_by(1.1 if e.delta > 0 else 1 / 1.1))
        self.canvas.bind("<Button-4>", lambda e: self._zoom_by(1.1))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_by(1 / 1.1))

    # ---------------------------------------------------------------- actions
    def _randomize(self, var):
        var.set(str(random.randint(0, 2_147_483_647)))

    def _pick_color(self, terrain, stop):
        current = self.palette[terrain][stop]
        rgb, hexval = colorchooser.askcolor(color=current, title=f"{terrain} {stop}")
        if hexval:
            self.palette[terrain][stop] = hexval
            self._swatches[terrain][stop].configure(bg=hexval)

    def _biome_palette_hex(self):
        """{terrain: {stop: hex}} for the current biome + season (grass/dirt/water)."""
        pals = seasoned_palettes(self.biome.get(), self.season.get())
        return {t: {s: _rgb_to_hex(getattr(pals[t], s)) for s in STOPS}
                for t in TERRAINS_UI if t in pals}

    def _apply_biome_palette(self):
        """Fill swatches with the current biome + season defaults (overwrites tweaks)."""
        self.palette = self._biome_palette_hex()
        for t in self.palette:
            for s in STOPS:
                if t in self._swatches:
                    self._swatches[t][s].configure(bg=self.palette[t][s])
        self.status.set(f"Palette set to {self.biome.get()} / {self.season.get()}.")

    def _reset_palette(self):
        self._apply_biome_palette()

    def _on_season(self):
        # winter freezes water by default (still a manual toggle afterwards)
        self.freeze_water.set(self.season.get() == "winter")
        self._apply_biome_palette()

    def _reset_style(self):
        self.detail.set(TileConfig.detail_strength)
        self.brush_density.set(TileConfig.brush_density)
        self.brush_strength.set(TileConfig.brush_strength)
        self.bleed.set(TileConfig.boundary_bleed)
        self.bands.set(float(TileConfig.texel_bands))
        for upd in self._slider_updaters:
            upd()
        self.status.set("Style reset to defaults.")

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get() or ".")
        if d:
            self.out_dir.set(d)

    def _open_folder(self):
        path = self.out_dir.get()
        if not os.path.isdir(path):
            messagebox.showinfo("Open folder", "Folder doesn't exist yet — generate first.")
            return
        if sys.platform == "darwin":
            subprocess.run(["open", path])
        elif sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore
        else:
            subprocess.run(["xdg-open", path])

    @staticmethod
    def _as_seed(text):
        try:
            return int(text)
        except ValueError:
            return abs(hash(text)) % (2 ** 31)

    def _build_config(self) -> TileConfig:
        tile = int(self.tile_size.get())
        overrides = {
            t: Palette(shadow=_hex_to_rgb(self.palette[t]["shadow"]),
                       base=_hex_to_rgb(self.palette[t]["base"]),
                       highlight=_hex_to_rgb(self.palette[t]["highlight"]))
            for t in TERRAINS_UI
        }
        return TileConfig(
            seed=self._as_seed(self.tex_seed.get()),
            map_seed=self._as_seed(self.map_seed.get()),
            biome=self.biome.get(),
            season=self.season.get(),
            ground_cover=self.ground_cover.get(),
            freeze_water=self.freeze_water.get(),
            tile_size=tile,
            texture_res=min(tile, TileConfig.texel_max_res),
            detail_strength=self.detail.get(),
            brush_density=self.brush_density.get(),
            brush_strength=self.brush_strength.get(),
            boundary_bleed=self.bleed.get(),
            texel_bands=int(round(self.bands.get())),
            palette_overrides=overrides,
        )

    def _on_generate(self):
        cfg = self._build_config()
        for f in os.listdir(self.tmp):                    # clear stale render
            try:
                os.remove(os.path.join(self.tmp, f))
            except OSError:
                pass
        params = dict(out=self.tmp, map_w=self.map_w.get(), map_h=self.map_h.get(),
                      macro=self.macro.get(), depths=self.depths.get(),
                      decorations=self.decorations.get(), godot=self.godot.get(),
                      objects=self.scatter_objects.get(),
                      rotations=(0, 1, 2, 3))
        self.gen_btn.configure(state="disabled")
        self.status.set("Starting…")
        threading.Thread(target=self._worker, args=(cfg, params), daemon=True).start()

    def _worker(self, cfg, params):
        try:
            results = generate(cfg, progress=lambda m: self.q.put(("progress", m)), **params)
            self.q.put(("done", results))
        except Exception as e:  # surface any failure to the UI
            self.q.put(("error", f"{type(e).__name__}: {e}"))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "progress":
                    self.status.set(payload)
                elif kind == "done":
                    self.results = payload
                    self._on_done()
                elif kind == "error":
                    self.status.set("Error.")
                    self.gen_btn.configure(state="normal")
                    messagebox.showerror("Generation failed", payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _on_done(self):
        self.gen_btn.configure(state="normal")
        self.save_btn.configure(state="normal")
        keys = list(self.results.keys())
        order = ["elevation_objects", "elevation_decorated", "elevation_map",
                 "sample_map", "tileset", "contact_sheet"]
        keys = [k for k in order if k in self.results] + [k for k in keys if k not in order]
        self.preview_combo.configure(values=keys)
        if self.preview_choice.get() not in keys:
            self.preview_choice.set(keys[0])
        self.status.set("Preview ready — Save to write files (drag to pan, wheel to zoom).")
        self._rot = 0
        self._select_preview(fit=True)

    def _save(self):
        if not self.results:
            return
        dest = self.out_dir.get()
        try:
            os.makedirs(dest, exist_ok=True)
            n = 0
            for f in os.listdir(self.tmp):
                shutil.copy2(os.path.join(self.tmp, f), os.path.join(dest, f))
                n += 1
            self.status.set(f"Saved {n} files to {dest}")
        except OSError as e:
            messagebox.showerror("Save failed", str(e))

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _current_path(self):
        entry = self.results.get(self.preview_choice.get())
        if isinstance(entry, list):
            return entry[self._rot % len(entry)] if entry else None
        return entry

    def _rotatable(self):
        return isinstance(self.results.get(self.preview_choice.get()), list)

    def _select_preview(self, fit=False):
        """Load the base image for the current selection+angle (re-reads file once)."""
        path = self._current_path()
        self.rot_btn.configure(state=("normal" if self._rotatable() else "disabled"))
        if not path or not os.path.exists(path):
            return
        self._base_img = Image.open(path).convert("RGB")
        if fit:
            self._zoom_fit()
        else:
            self._redraw()

    def _redraw(self):
        if self._base_img is None:
            return
        w = max(1, int(self._base_img.width * self._zoom))
        h = max(1, int(self._base_img.height * self._zoom))
        self._preview_img = ImageTk.PhotoImage(self._base_img.resize((w, h), Image.NEAREST))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self._preview_img)
        self.canvas.configure(scrollregion=(0, 0, w, h))

    def _rotate(self, d):
        if not self._rotatable():
            return
        self._rot = (self._rot + d) % 4
        self._select_preview()

    def _zoom_by(self, f):
        if self._base_img is None:
            return
        self._zoom = max(0.1, min(6.0, self._zoom * f))
        self._redraw()

    def _zoom_fit(self):
        if self._base_img is None:
            return
        self.canvas.update_idletasks()
        cw = max(50, self.canvas.winfo_width())
        ch = max(50, self.canvas.winfo_height())
        self._zoom = min(cw / self._base_img.width, ch / self._base_img.height)
        self._redraw()


class ObjectWindow:
    """Separate window: generate standalone terrain features (biome-aware)."""
    def __init__(self, controller):
        self.controller = controller
        self.win = tk.Toplevel(controller.root)
        self.win.title("Tilegen — Object Generator")
        self.win.minsize(760, 480)
        self.win.geometry("900x600")
        self.win.protocol("WM_DELETE_WINDOW", lambda: controller.close("objects"))
        self._preview_img = None

        menubar = tk.Menu(self.win)
        gens = tk.Menu(menubar, tearoff=0)
        gens.add_command(label="Terrain Generator", command=controller.open_terrain)
        gens.add_command(label="Object Generator…", command=controller.open_objects)
        menubar.add_cascade(label="Generators", menu=gens)
        self.win.config(menu=menubar)

        self.seed = tk.StringVar(value="1234")
        self.biome = tk.StringVar(value="grassland")
        self.season = tk.StringVar(value="summer")
        self.size = tk.IntVar(value=128)
        self.variants = tk.IntVar(value=6)
        self.four_facing = tk.BooleanVar(value=True)
        self.godot = tk.BooleanVar(value=True)
        self.out_dir = tk.StringVar(value=os.path.abspath("objects_out"))
        self.status = tk.StringVar(value="Choose a biome and click Generate.")
        self.tmp = tempfile.mkdtemp(prefix="tilegen_objects_")
        atexit.register(self.cleanup)

        outer = ttk.Frame(self.win, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(0, weight=1)

        ctrl = ttk.Frame(outer)
        ctrl.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        s = ttk.LabelFrame(ctrl, text="Settings", padding=8)
        s.pack(fill="x")
        s.columnconfigure(1, weight=1)

        def row(rr, label, widget):
            ttk.Label(s, text=label).grid(row=rr, column=0, sticky="w", pady=2)
            widget.grid(row=rr, column=1, sticky="ew", pady=2, padx=(6, 0))
        seedf = ttk.Frame(s)
        ttk.Entry(seedf, textvariable=self.seed, width=12).pack(side="left", fill="x", expand=True)
        ttk.Button(seedf, text="🎲", width=3,
                   command=lambda: self.seed.set(str(random.randint(0, 2_147_483_647)))).pack(side="left", padx=(4, 0))
        row(0, "Seed", seedf)
        bcb = ttk.Combobox(s, textvariable=self.biome, values=list(objmod.BIOME_OBJECTS.keys()), state="readonly")
        _Tooltip(bcb, "Which biome's objects to generate (tundra pines, arid cacti, etc.).")
        row(1, "Biome", bcb)
        row(2, "Season", ttk.Combobox(s, textvariable=self.season, values=SEASONS, state="readonly"))
        row(3, "Size (px)", ttk.Spinbox(s, from_=48, to=256, increment=8, textvariable=self.size))
        row(4, "Variants", ttk.Spinbox(s, from_=1, to=10, textvariable=self.variants))
        ff = ttk.Checkbutton(s, text="4-facing (N/E/S/W renders)", variable=self.four_facing)
        ff.grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        _Tooltip(ff, "Render each object from 4 iso camera angles so it can rotate with "
                     "the map. Exports 4 sprites per variant in the atlas + manifest.")
        gd = ttk.Checkbutton(s, text="Godot export (facing-aware library)", variable=self.godot)
        gd.grid(row=6, column=0, columnspan=2, sticky="w", pady=2)
        _Tooltip(gd, "Also write objects_library.gd — a data-driven Godot 4 helper that "
                     "builds bottom-centre sprites and swaps facing as the camera rotates.")

        o = ttk.LabelFrame(ctrl, text="Save to (written only on Save)", padding=8)
        o.pack(fill="x", pady=(10, 0))
        o.columnconfigure(0, weight=1)
        ttk.Entry(o, textvariable=self.out_dir).grid(row=0, column=0, sticky="ew")
        ttk.Button(o, text="Browse…", command=self._browse).grid(row=0, column=1, padx=(4, 0))
        self.save_btn = ttk.Button(o, text="Save objects → folder", command=self._save, state="disabled")
        self.save_btn.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        ttk.Button(ctrl, text="Generate (preview only)", command=self._generate).pack(fill="x", pady=(12, 0), ipady=4)
        scene_btn = ttk.Button(ctrl, text="Scene preview (on terrain)", command=self._scene)
        scene_btn.pack(fill="x", pady=(6, 0), ipady=4)
        _Tooltip(scene_btn, "Composite these objects onto an isometric ground plane so you "
                            "can judge them in context (slower — builds a terrain).")

        self.canvas = tk.Label(outer, background="#3c4a3a", anchor="center",
                               text="Objects preview", foreground="#aaa")
        self.canvas.grid(row=0, column=1, sticky="nsew")
        ttk.Label(self.win, textvariable=self.status, relief="sunken",
                  anchor="w", padding=(8, 3)).pack(fill="x", side="bottom")

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get() or ".")
        if d:
            self.out_dir.set(d)

    def _generate(self):
        try:
            seed = int(self.seed.get())
        except ValueError:
            seed = abs(hash(self.seed.get())) % (2 ** 31)
        self.status.set("Generating…")
        self.win.update_idletasks()
        try:
            spec = objmod.ObjectSpec(seed=seed, size=int(self.size.get()),
                                     variants=int(self.variants.get()),
                                     season=self.season.get(), biome=self.biome.get(),
                                     facings=4 if self.four_facing.get() else 1)
            objs = objmod.build_objects(spec)
            for f in os.listdir(self.tmp):
                try:
                    os.remove(os.path.join(self.tmp, f))
                except OSError:
                    pass
            manifest = objmod.export_objects(objs, self.tmp, "objects")
            if self.godot.get():
                from tilegen.export import write_godot_objects
                write_godot_objects(manifest, self.tmp, "objects")
            preview = objmod.contact_sheet(objs, os.path.join(self.tmp, "objects_preview.png"))
            img = Image.open(preview).convert("RGB")
            img.thumbnail((820, 560), Image.NEAREST)
            self._preview_img = ImageTk.PhotoImage(img)
            self.canvas.configure(image=self._preview_img, text="")
            self.save_btn.configure(state="normal")
            self.status.set("Preview ready — Save to write objects.png + manifest.")
        except Exception as e:
            self.status.set("Error.")
            messagebox.showerror("Object generation failed", f"{type(e).__name__}: {e}")

    def _scene(self):
        try:
            seed = int(self.seed.get())
        except ValueError:
            seed = abs(hash(self.seed.get())) % (2 ** 31)
        self.status.set("Building scene (terrain + objects)…")
        self.win.update_idletasks()
        try:
            spec = objmod.ObjectSpec(seed=seed, size=int(self.size.get()),
                                     variants=int(self.variants.get()),
                                     season=self.season.get(), biome=self.biome.get())
            path = os.path.join(self.tmp, "objects_scene.png")
            objmod.scene_preview(spec, path, gw=10, gh=10)
            img = Image.open(path).convert("RGB")
            img.thumbnail((820, 560), Image.NEAREST)
            self._preview_img = ImageTk.PhotoImage(img)
            self.canvas.configure(image=self._preview_img, text="")
            self.status.set("Scene preview ready (not part of Save — sheet + manifest are).")
        except Exception as e:
            self.status.set("Error.")
            messagebox.showerror("Scene preview failed", f"{type(e).__name__}: {e}")

    def _save(self):
        dest = self.out_dir.get()
        try:
            os.makedirs(dest, exist_ok=True)
            n = 0
            for f in os.listdir(self.tmp):
                shutil.copy2(os.path.join(self.tmp, f), os.path.join(dest, f))
                n += 1
            self.status.set(f"Saved {n} files to {dest}")
        except OSError as e:
            messagebox.showerror("Save failed", str(e))

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class AppController:
    """Owns a hidden root and the peer windows, so closing one window doesn't kill
    the app and either window can be (re)opened from the Generators menu."""
    def __init__(self, root):
        self.root = root
        self.windows = {}   # name -> window object with a .win Toplevel

    def _open(self, name, factory):
        w = self.windows.get(name)
        if w is not None and w.win.winfo_exists():
            w.win.deiconify()
            w.win.lift()
            w.win.focus_force()
            return
        self.windows[name] = factory(self)

    def open_terrain(self):
        self._open("terrain", App)

    def open_objects(self):
        self._open("objects", ObjectWindow)

    def close(self, name):
        w = self.windows.pop(name, None)
        if w is not None:
            if hasattr(w, "cleanup"):
                try:
                    w.cleanup()
                except Exception:
                    pass
            if w.win.winfo_exists():
                w.win.destroy()
        if not self.windows:                # last window closed -> quit
            self.root.destroy()


def main():
    root = tk.Tk()
    root.withdraw()                          # hidden holder; real UI is in Toplevels
    try:
        ttk.Style().theme_use("clam")
    except tk.TclError:
        pass
    controller = AppController(root)
    controller.open_terrain()
    root.mainloop()


if __name__ == "__main__":
    main()
