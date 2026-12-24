"""Layout designer (FR-4, FR-5, FR-6, FR-10).

A canvas showing the slip at scale with real (or sample) customer data. Items
can be dragged, resized from their corners, nudged with the arrow keys, and
styled from the panel on the right. Templates are saved as named JSON files.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from . import fonts, pdf_import, storage, template_io
from .import_window import ImportPdfDialog
from . import template as T
from .layout import ascent, fit_text, inner_box, items_primitives, text_top
from .mapping import COMPUTED_KEYS, ITEMS_KEY, Mapping, copy_mapping, delete_mapping, load_mapping, rename_mapping
from .drivers import is_pickup
from .pdfgen import item_total, bag_count, render_preview_pdf
from .spreadsheet import Sheet
from .meal_labels import MealFields, guess_meal_columns
from .snapping import snap_edge, snap_move, targets
from .ui_common import IS_MAC, ColorSwatch, ask_name, dropdown, open_path

MARGIN = 24          # px around the page on the canvas
HANDLE = 7           # px, resize handle size
SELECT = "#2F80ED"
SNAP_GUIDE = "#E5398F"    # snap-to-align guide lines
SNAP_PX = 5          # how close (screen pixels) counts as lined up
# Hold Option (Mac) / Alt to drag without snapping. Tk reports Option as Mod2 on macOS, Alt as Mod1 elsewhere.
FREE_MOVE_MASK = 0x0010 if IS_MAC else 0x0008
GUIDE = "#9DB7D5"
PT_PER_IN = 72.0
PT_PER_MM = 72.0 / 25.4
RULER = 22           # px, ruler thickness
ZOOMS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0]
OFF_PAGE = "#D93025"      # outline for boxes that reach past the page edge


KIND_NAMES = {T.SLIP: "Pack Slips", T.LABEL: "Bag Labels", T.MEAL: "Meal Labels"}
NEW_NAMES = {T.SLIP: "Standard", T.LABEL: T.LABEL_NAME, T.MEAL: T.CUSTOM_MEAL_NAME}


def _starter(kind: str, name: str) -> T.Template:
    """A new template of this kind, from the built-in one."""
    if kind == T.LABEL:
        return T.pickup_label_template(name)
    if kind == T.MEAL:
        return T.custom_meal_template(name)
    return T.default_template(name)


class Designer(tk.Toplevel):
    def __init__(self, master, template_name: str, mapping: Mapping, sheet: Sheet | None, on_close=None,
                 extra_values=None, meal_sheet: Sheet | None = None):
        super().__init__(master)
        self.title("Templates")
        self.geometry("1180x820")
        self.minsize(1060, 640)
        self.mapping = mapping
        self.sheet = sheet
        # Meal-label layouts preview the meal label file and use its fields; other layouts use the orders.
        self._orders_sheet, self._meal_sheet = sheet, meal_sheet
        self.on_close = on_close
        self.extra_values = extra_values  # callable -> dict, e.g. the chosen delivery date
        self.preview_index = 0
        self.selected: str | None = None
        self.dirty = False
        self._drag = None
        self._guides: tuple[list[float], list[float]] = ([], [])  # snap guides shown while dragging
        self._syncing = False
        self._fonts: dict = {}
        self._images: dict = {}
        self._tk_images: list = []
        self.scale = 1.0
        self.ox = self.oy = MARGIN

        self.tpl = T.load_template(template_name) or T.default_template(template_name)
        if self.tpl.kind == T.MEAL:
            self.sheet, self.mapping = self._meal_sheet, self._meal_fields()

        self._build_toolbar()
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.panel = ttk.Frame(body, padding=(12, 8), width=320)
        self.panel.pack(side="right", fill="y")
        self.zoom: float | None = None          # None = fit everything in the window
        self.units = (storage.load_settings().get("designer_units") or "in")
        self._build_work_area(body)
        self.panel.pack_propagate(False)
        self._build_panel()

        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_motion)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.canvas.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self._nudge(dx, dy, 1))
            self.canvas.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self._nudge(dx, dy, 10))
        self.canvas.bind("<Delete>", lambda e: self._delete_selected())
        self.canvas.bind("<BackSpace>", lambda e: self._delete_selected())
        self.bind("<Command-s>" if self._tk_ws() == "aqua" else "<Control-s>", lambda e: self._save())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._refresh_template_list()
        self._show_props()

    def _tk_ws(self):
        try:
            return self.tk.call("tk", "windowingsystem")
        except tk.TclError:
            return "x11"

    # ------------------------------------------------------------------ UI
    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(10, 8))
        bar.pack(fill="x")
        # Save and Preview first, so they keep their place however narrow the window is.
        ttk.Button(bar, text="Save", command=self._save, default="active").pack(side="right")
        ttk.Button(bar, text="Preview PDF", command=self._preview_pdf).pack(side="right", padx=6)
        ttk.Label(bar, text="Building:").pack(side="left")
        self.kind_var = tk.StringVar(value=KIND_NAMES[self.tpl.kind])
        dropdown(bar, self.kind_var, list(KIND_NAMES.values()), command=self._kind_chosen, width=11).pack(
            side="left", padx=(4, 10))
        ttk.Label(bar, text="Template:").pack(side="left")
        self.tpl_var = tk.StringVar(value=self.tpl.name)
        self.tpl_combo = ttk.Combobox(bar, textvariable=self.tpl_var, state="readonly", width=18)
        self.tpl_combo.pack(side="left", padx=(4, 6))
        self.tpl_combo.bind("<<ComboboxSelected>>", lambda e: self._switch_template(self.tpl_var.get()))
        manage = ttk.Menubutton(bar, text="Manage ▾")  # New, Duplicate, Rename, Delete
        menu = tk.Menu(manage, tearoff=0)
        for text, cmd in (("New template…", self._new_template), ("Duplicate this template…", self._duplicate_template),
                          ("Rename this template…", self._rename_template), (None, None),
                          ("Export this template…", self._export_template),
                          ("Import a template file…", self._import_template_file),
                          ("Import from PDF…", self._import_from_pdf), (None, None),
                          ("Delete this template…", self._delete_template)):
            if text is None:
                menu.add_separator()
            else:
                menu.add_command(label=text, command=cmd)
        manage["menu"] = menu
        manage.pack(side="left", padx=2)


        bar2 = ttk.Frame(self, padding=(10, 0, 10, 8))
        bar2.pack(fill="x")
        ttk.Label(bar2, text="Add:").pack(side="left")
        self.field_menu_btn = ttk.Menubutton(bar2, text="Field ▾")
        self.field_menu = tk.Menu(self.field_menu_btn, tearoff=0)
        self.field_menu_btn["menu"] = self.field_menu
        self.field_menu_btn.pack(side="left", padx=4)
        self._rebuild_field_menu()
        ttk.Button(bar2, text="Item List", command=self._add_items).pack(side="left", padx=2)
        ttk.Button(bar2, text="Text", command=self._add_text).pack(side="left", padx=2)
        ttk.Button(bar2, text="Logo…", command=self._add_logo).pack(side="left", padx=2)
        ttk.Button(bar2, text="Box / Line", command=self._add_box).pack(side="left", padx=2)

        nav = ttk.Frame(bar2)
        nav.pack(side="right")
        ttk.Button(nav, text="◀", width=3, command=lambda: self._step_preview(-1)).pack(side="left")
        self.preview_label = ttk.Label(nav, text="", width=32, anchor="center")
        self.preview_label.pack(side="left", padx=4)
        ttk.Button(nav, text="▶", width=3, command=lambda: self._step_preview(1)).pack(side="left")

    def _rebuild_field_menu(self):
        self.field_menu.delete(0, "end")
        for f in self.mapping.all_fields():
            mapped = self.mapping.columns.get(f["key"]) or f["key"] in COMPUTED_KEYS or (
                f["key"] in ("items", "quantity") and self.mapping.items_mode == "columns")
            label = f["label"] if mapped else f"{f['label']}  (not matched to a column)"
            self.field_menu.add_command(label=label, command=lambda k=f["key"]: self._add_field(k))

    def _build_panel(self):
        p = self.panel
        ttk.Label(p, text="Page", font=("Helvetica", 13, "bold")).pack(anchor="w")
        page_row = ttk.Frame(p)
        page_row.pack(fill="x", pady=(4, 0))
        orient_row = ttk.Frame(p)
        orient_row.pack(fill="x", pady=(4, 10))
        self.page_var = tk.StringVar(value=self.tpl.page)
        page = self.page_combo = ttk.Combobox(page_row, textvariable=self.page_var, values=list(T.PAGE_SIZES),
                                              state="readonly",
                            width=24)
        page.pack(side="left")
        page.bind("<<ComboboxSelected>>", lambda e: self._set_page(self.page_var.get()))
        self.orient_var = tk.StringVar(value=self.tpl.orientation)
        orient = ttk.Combobox(orient_row, textvariable=self.orient_var, values=T.ORIENTATIONS, state="readonly", width=12)
        orient.pack(side="left")
        orient.bind("<<ComboboxSelected>>", lambda e: self._set_orientation(self.orient_var.get()))
        ttk.Label(p, text="Brand", font=("Helvetica", 13, "bold")).pack(anchor="w")
        brand = ttk.Frame(p)
        brand.pack(fill="x", pady=(4, 2))
        self.brand_swatches = {}
        for i, (key, label) in enumerate((("primary", "Primary color"), ("accent", "Accent color"))):
            ttk.Label(brand, text=label).grid(row=i, column=0, sticky="w", pady=2)
            sw = ColorSwatch(brand, lambda: self.tpl.brand, value=self.tpl.brand[key], allow_none=False,
                             brand_choices=False, command=lambda v, k=key: self._set_brand(k, v))
            sw.grid(row=i, column=1, sticky="w", padx=8)
            self.brand_swatches[key] = sw
        ttk.Label(p, text="Items set to a brand color update when you change it here.",
                  foreground="#666666", wraplength=290).pack(anchor="w", pady=(0, 6))
        # Settings for one kind of layout only; _show_kind_options shows the right ones.
        self.kind_box = ttk.Frame(p)
        self.kind_box.pack(fill="x")
        bags = self.bags_row = ttk.Frame(self.kind_box)
        ttk.Label(bags, text="Max items per bag").pack(side="left")
        self.bag_var = tk.StringVar(value=str(self.tpl.bag_size))
        ttk.Spinbox(bags, from_=0, to=99, increment=1, textvariable=self.bag_var, width=4).pack(side="left", padx=8)
        self.bag_var.trace_add("write", lambda *_: self._set_bag_size())
        self.bag_help = ttk.Label(self.kind_box, text="", foreground="#666666", wraplength=290)
        # Pack slips only: an optional back side, printed after every slip.
        self.side = "front"
        self.sides_box = ttk.Frame(self.kind_box)
        self.two_sided_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.sides_box, text="Two-sided (a back on every slip)", variable=self.two_sided_var,
                        command=self._set_two_sided).pack(anchor="w")
        self.side_row = ttk.Frame(self.sides_box)
        ttk.Label(self.side_row, text="Editing").pack(side="left")
        self.side_var = tk.StringVar(value="front")
        for value, text in (("front", "Front"), ("back", "Back")):
            ttk.Radiobutton(self.side_row, text=text, value=value, variable=self.side_var,
                            command=lambda v=value: self._set_side(v)).pack(side="left", padx=(8, 0))
        self.sides_help = ttk.Label(self.sides_box, text="Print double-sided, “flip on long edge” for a portrait "
                                    "page (short edge for landscape).", foreground="#666666", wraplength=290)
        # Bag-label layouts only: which orders get labels.
        self.label_opts = ttk.Frame(self.kind_box)
        ttk.Label(self.label_opts, text="Labels for").pack(side="left")
        self.label_orders_var = tk.StringVar()
        lo = ttk.Combobox(self.label_opts, textvariable=self.label_orders_var, values=list(T.LABEL_ORDERS.values()),
                          state="readonly", width=15)
        lo.pack(side="left", padx=8)
        lo.bind("<<ComboboxSelected>>", lambda e: self._set_label_orders())
        # Meal-label layouts only: which meals use this layout.
        self.meal_opts = ttk.Frame(self.kind_box)
        ttk.Label(self.meal_opts, text="Use for").pack(side="left")
        self.meal_for_var = tk.StringVar()
        mf = ttk.Combobox(self.meal_opts, textvariable=self.meal_for_var, values=list(T.MEAL_FOR.values()),
                          state="readonly", width=16)
        mf.pack(side="left", padx=8)
        mf.bind("<<ComboboxSelected>>", lambda e: self._set_meal_for())
        self.meal_help = ttk.Label(self.kind_box, text="Custom meals = Product starts with \u201cCustom\u201d. "
                                   "Fields that are blank for a meal (e.g. Day, Meal) don't print.",
                                   foreground="#666666", wraplength=290)
        self._show_kind_options()
        ttk.Separator(p).pack(fill="x", pady=8)
        self.props = ttk.Frame(p)
        self.props.pack(fill="both", expand=True)

        help_text = ("Drag items to move them. Drag a corner to resize. Items snap into line with other "
                     f"items (pink guide); hold {'⌥ Option' if IS_MAC else 'Alt'} to move freely. Arrow keys "
                     "nudge (hold Shift for bigger steps). Delete removes the selected item.")
        ttk.Label(p, text=help_text, foreground="#666666", wraplength=290).pack(side="bottom", anchor="w", pady=(8, 0))

    # ------------------------------------------------------- preview values
    def _records(self) -> list:
        return self.mapping.records(self.sheet.rows) if self.sheet else []

    def _values(self) -> dict:
        records = self._records()
        if records:
            self.preview_index %= len(records)
            vals = self.mapping.values_for_row(records[self.preview_index])
            if self.tpl.bag_size > 0:  # the preview shows the first bag's slip
                one = is_pickup(vals) and self.tpl.kind != T.LABEL  # pack slips: pickups get one slip
                bags = 1 if one else bag_count(item_total(vals), self.tpl.bag_size)
                vals["bag"] = f"1/{bags}"
        else:
            vals = self.mapping.sample_values()
        if self.extra_values:
            vals.update(self.extra_values())
        return vals

    def _step_preview(self, d):
        records = self._records()
        if records:
            self.preview_index = (self.preview_index + d) % len(records)
        self.redraw()

    def _update_preview_label(self):
        records = self._records()
        if records:
            name = self._values().get("customer_name") or "customer"
            self.preview_label.configure(
                text=f"Previewing: {name[:22]}  ({self.preview_index + 1} of {len(records)})")
        else:
            self.preview_label.configure(text="Previewing sample data")

    def _font_row(self, grid, add_row, el, bind_var):
        """Font list plus "Add Font…" (a .ttf from this Mac, kept in the app's font folder)."""
        font_var = tk.StringVar(value=el["font"])
        combo = ttk.Combobox(grid, textvariable=font_var, values=fonts.families(), state="readonly", width=18)
        add_row("Font", combo)
        bind_var(font_var, "font")

        def add():
            picked = filedialog.askopenfilenames(
                parent=self, title="Add a font (.ttf)", initialdir=str(Path.home() / "Downloads"),
                filetypes=[("Font files", "*.ttf *.otf *.ttc *.TTF *.OTF"), ("All files", "*")])
            if not picked:
                return
            try:
                added = fonts.add_font_files(picked)
            except fonts.FontError as e:
                messagebox.showerror("Can't use that font", str(e), parent=self)
                return
            combo.configure(values=fonts.families())
            if added:
                font_var.set(added[0])
                messagebox.showinfo("Font added", f"Added {', '.join(added)}. It's now in the Font list "
                                    "for every layout on this Mac.", parent=self)
        add_row("", ttk.Button(grid, text="Add Font…", command=add))
        if not fonts.available(el["font"]):
            add_row("", ttk.Label(grid, text=f"“{el['font']}” isn't on this Mac: it prints in Helvetica. "
                                             "Add it with Add Font…", foreground="#B00020", wraplength=260))

    # -------------------------------------------------------------- drawing
    def _font(self, family, px, bold, italic):
        key = (family, px, bold, italic)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(family=family, size=-max(px, 1),
                                           weight="bold" if bold else "normal",
                                           slant="italic" if italic else "roman")
        return self._fonts[key]

    def _logo_image(self, name, w, h):
        if not name:
            return None
        key = (name, w, h)
        if key in self._images:
            return self._images[key]
        img = None
        try:
            with Image.open(storage.assets_dir() / name) as src:
                src.load()
                im = src.convert("RGBA")
            im.thumbnail((max(w, 1), max(h, 1)), Image.LANCZOS)
            img = ImageTk.PhotoImage(im, master=self.canvas)
        except Exception:
            img = None
        if len(self._images) > 40:
            self._images.clear()
        self._images[key] = img
        return img

    # --------------------------------------------- work area: rulers, scrolling, zoom
    def _build_work_area(self, body):
        work = ttk.Frame(body)
        work.pack(side="left", fill="both", expand=True)
        work.columnconfigure(1, weight=1)
        work.rowconfigure(1, weight=1)
        bg = "#F4F5F7"
        tk.Frame(work, width=RULER, height=RULER, background=bg).grid(row=0, column=0, sticky="nsew")
        self.ruler_x = tk.Canvas(work, height=RULER, background=bg, highlightthickness=0)
        self.ruler_y = tk.Canvas(work, width=RULER, background=bg, highlightthickness=0)
        self.canvas = tk.Canvas(work, background="#E6E8EB", highlightthickness=0)
        self.ruler_x.grid(row=0, column=1, sticky="ew")
        self.ruler_y.grid(row=1, column=0, sticky="ns")
        self.canvas.grid(row=1, column=1, sticky="nsew")
        vbar = ttk.Scrollbar(work, orient="vertical", command=self._yview)
        hbar = ttk.Scrollbar(work, orient="horizontal", command=self._xview)
        vbar.grid(row=1, column=2, sticky="ns")
        hbar.grid(row=2, column=1, sticky="ew")
        self.canvas.configure(xscrollcommand=lambda *a: (hbar.set(*a), self._draw_rulers()),
                              yscrollcommand=lambda *a: (vbar.set(*a), self._draw_rulers()))
        for r in (self.ruler_x, self.ruler_y):
            r.bind("<Configure>", lambda e: self._draw_rulers())
        for seq in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>",
                    "<Shift-Button-4>", "<Shift-Button-5>"):
            self.canvas.bind(seq, self._on_wheel)

        bar = ttk.Frame(work, padding=(4, 4))
        bar.grid(row=3, column=0, columnspan=3, sticky="ew")
        ttk.Label(bar, text="Zoom").pack(side="left")
        ttk.Button(bar, text="−", width=2, command=lambda: self._step_zoom(-1)).pack(side="left", padx=(6, 0))
        self.zoom_label = ttk.Label(bar, text="Fit", width=5, anchor="center")
        self.zoom_label.pack(side="left")
        ttk.Button(bar, text="+", width=2, command=lambda: self._step_zoom(1)).pack(side="left")
        ttk.Button(bar, text="100%", width=5, command=lambda: self._set_zoom(1.0)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Fit", width=4, command=lambda: self._set_zoom(None)).pack(side="left", padx=(4, 0))
        ttk.Label(bar, text="Ruler").pack(side="left", padx=(18, 0))
        self.units_var = tk.StringVar(value=self.units)
        for value, text in (("in", "inches"), ("mm", "mm")):
            ttk.Radiobutton(bar, text=text, value=value, variable=self.units_var,
                            command=self._set_units).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Fit everything onto the page", command=self._fit_onto_page).pack(side="right")

    def _px_per_pt(self) -> float:
        try:
            return self.canvas.winfo_fpixels("1i") / PT_PER_IN
        except tk.TclError:
            return 1.0

    def _set_zoom(self, zoom):
        self.zoom = zoom
        self.redraw()

    def _step_zoom(self, direction: int):
        current = self.scale / self._px_per_pt()
        if direction > 0:
            nxt = next((z for z in ZOOMS if z > current + 0.01), ZOOMS[-1])
        else:
            nxt = next((z for z in reversed(ZOOMS) if z < current - 0.01), ZOOMS[0])
        self._set_zoom(nxt)

    def _xview(self, *args):
        self.canvas.xview(*args)
        self._draw_rulers()

    def _yview(self, *args):
        self.canvas.yview(*args)
        self._draw_rulers()

    def _on_wheel(self, e):
        if e.num in (4, 5):
            step = -1 if e.num == 4 else 1
        else:
            step = -e.delta if IS_MAC else -int(e.delta / 120) or (-1 if e.delta > 0 else 1)
        if e.state & 0x0001:  # Shift: sideways (also what a trackpad sends for a sideways swipe on a Mac)
            self.canvas.xview_scroll(step, "units")
        else:
            self.canvas.yview_scroll(step, "units")
        self._draw_rulers()
        return "break"

    def _set_units(self):
        self.units = self.units_var.get()
        settings = storage.load_settings()
        settings["designer_units"] = self.units
        storage.save_settings(settings)
        self._draw_rulers()
        self._show_props()

    def _unit_pt(self) -> float:
        return PT_PER_MM if self.units == "mm" else PT_PER_IN

    def _fit_onto_page(self):
        if not T.off_page(self.tpl):
            messagebox.showinfo("All on the page", "Everything is already on the page.", parent=self)
            return
        T.fit_onto_page(self.tpl)
        self._mark_dirty()
        self._sync_geometry_vars()
        self.redraw()

    def _layout(self):
        """Scale and position of the page on the canvas, and the scrollable area (the page plus every box)."""
        cv = self.canvas
        pw, ph = self.tpl.page_size
        els = self._els
        x0 = min([0.0] + [e["x"] for e in els])
        y0 = min([0.0] + [e["y"] for e in els])
        x1 = max([pw] + [e["x"] + e["w"] for e in els])
        y1 = max([ph] + [e["y"] + e["h"] for e in els])
        cw, ch = max(cv.winfo_width(), 100), max(cv.winfo_height(), 100)
        if self.zoom is None:
            self.scale = max(min((cw - 2 * MARGIN) / (x1 - x0), (ch - 2 * MARGIN) / (y1 - y0)), 0.1)
        else:
            self.scale = self.zoom * self._px_per_pt()
        total_w, total_h = (x1 - x0) * self.scale + 2 * MARGIN, (y1 - y0) * self.scale + 2 * MARGIN
        self.ox = MARGIN + max(0.0, cw - total_w) / 2 - x0 * self.scale
        self.oy = MARGIN - y0 * self.scale
        cv.configure(scrollregion=(0, 0, max(total_w, cw), max(total_h, ch)))
        self.zoom_label.configure(text=f"{self.scale / self._px_per_pt() * 100:.0f}%")

    def _draw_rulers(self):
        """Inch or mm marks along the top and left, lined up with the page; the selected box is shaded."""
        if not hasattr(self, "ruler_x"):
            return
        unit = self._unit_pt()
        px_per_unit = unit * self.scale
        if self.units == "mm":
            minor, label_every = (1, 10) if px_per_unit >= 4 else (5, 10) if px_per_unit >= 1 else (10, 50)
        else:
            minor = 1 / 8 if px_per_unit >= 120 else 1 / 4 if px_per_unit >= 50 else 1 / 2 if px_per_unit >= 25 else 1
            label_every = 1 if px_per_unit >= 30 else 2
        pw, ph = self.tpl.page_size
        sel = self.tpl.find(self.selected) if self.selected else None
        for ruler, horizontal in ((self.ruler_x, True), (self.ruler_y, False)):
            ruler.delete("all")
            length = ruler.winfo_width() if horizontal else ruler.winfo_height()
            offset = self.canvas.canvasx(0) if horizontal else self.canvas.canvasy(0)
            origin = (self.ox if horizontal else self.oy) - offset   # screen position of the page's 0
            page_len = pw if horizontal else ph

            def at(pt):
                return origin + pt * self.scale
            a, b = at(0), at(page_len)
            if horizontal:
                ruler.create_rectangle(a, 0, b, RULER, fill="#FFFFFF", outline="")
            else:
                ruler.create_rectangle(0, a, RULER, b, fill="#FFFFFF", outline="")
            if sel:
                s0, s1 = (sel["x"], sel["x"] + sel["w"]) if horizontal else (sel["y"], sel["y"] + sel["h"])
                if horizontal:
                    ruler.create_rectangle(at(s0), 0, at(s1), RULER, fill="#D6E6FB", outline="")
                else:
                    ruler.create_rectangle(0, at(s0), RULER, at(s1), fill="#D6E6FB", outline="")
            first = int((0 - origin) / px_per_unit / minor) - 1
            last = int((length - origin) / px_per_unit / minor) + 1
            for k in range(first, last + 1):
                value = k * minor
                pos = at(value * unit)
                labelled = abs(value / label_every - round(value / label_every)) < 1e-6
                whole = abs(value - round(value)) < 1e-6
                tick = RULER if labelled else RULER * (0.45 if whole else 0.28)
                if horizontal:
                    ruler.create_line(pos, RULER, pos, RULER - tick, fill="#6B7280")
                    if labelled:
                        ruler.create_text(pos + 2, 1, text=f"{round(value)}", anchor="nw", fill="#374151",
                                          font=("Helvetica", 9))
                else:
                    ruler.create_line(RULER, pos, RULER - tick, pos, fill="#6B7280")
                    if labelled:
                        ruler.create_text(1, pos + 2, text=f"{round(value)}", anchor="nw", fill="#374151",
                                          font=("Helvetica", 9))
            ruler.create_text(length - 2 if horizontal else 2, RULER - 2 if horizontal else length - 2,
                              text=self.units, anchor="se" if horizontal else "sw", fill="#9AA5B1",
                              font=("Helvetica", 8))

    def _c(self, x, y):
        return self.ox + x * self.scale, self.oy + y * self.scale

    def _p(self, cx, cy):
        return (cx - self.ox) / self.scale, (cy - self.oy) / self.scale

    # The side being edited: pack slips can have a back (printed after every slip, for double-sided).
    @property
    def _els(self) -> list[dict]:
        return self.tpl.back_elements if self.side == "back" else self.tpl.elements

    @_els.setter
    def _els(self, value: list[dict]):
        if self.side == "back":
            self.tpl.back_elements = value
        else:
            self.tpl.elements = value

    def _set_two_sided(self):
        on = self.two_sided_var.get()
        if on == self.tpl.two_sided:
            return
        self.tpl.two_sided = on
        if not on:
            self._set_side("front")
        self._show_kind_options()
        self._mark_dirty()

    def _set_side(self, side: str):
        self.side_var.set(side)
        if side == self.side:
            return
        self.side = side
        self.selected = None
        self._show_props()
        self.redraw()

    def redraw(self):
        cv = self.canvas
        cv.delete("all")
        pw, ph = self.tpl.page_size
        if not self._drag:  # keep the view still while a box is being dragged
            self._layout()
        x0, y0 = self._c(0, 0)
        x1, y1 = self._c(pw, ph)
        cv.create_rectangle(x0 + 3, y0 + 3, x1 + 3, y1 + 3, fill="#C5C9CF", outline="")
        cv.create_rectangle(x0, y0, x1, y1, fill="#FFFFFF", outline="#B0B4BA")

        values = self._values()
        brand = self.tpl.brand
        s = self.scale
        if self.side == "back":
            cv.create_text(x0 + 6, y0 - 4, anchor="sw", text="BACK SIDE", fill="#1F5FAD",
                           font=self._font("Helvetica", 11, True, False))
        for el in self._els:
            ex0, ey0 = self._c(el["x"], el["y"])
            ex1, ey1 = self._c(el["x"] + el["w"], el["y"] + el["h"])
            t = el["type"]
            fill = T.resolve_color(el.get("fill", ""), brand)
            border = T.resolve_color(el.get("border", ""), brand)
            if t in ("box", "field", "text") and (fill or border):
                cv.create_rectangle(ex0, ey0, ex1, ey1, fill=fill or "", outline=border or "",
                                    width=max(1, float(el.get("border_width", 1) or 1) * s) if border else 0)
            if t == "logo":
                img = self._logo_image(el.get("image", ""), int(ex1 - ex0), int(ey1 - ey0))
                if img:
                    self._tk_images.append(img)
                    cv.create_image((ex0 + ex1) / 2, (ey0 + ey1) / 2, image=img)
                else:
                    cv.create_rectangle(ex0, ey0, ex1, ey1, outline=GUIDE, dash=(4, 3))
                    cv.create_text((ex0 + ex1) / 2, (ey0 + ey1) / 2, text="Your logo\n(select, then “Choose Image…”)",
                                   fill="#7C8A9C", justify="center", font=self._font("Helvetica", 11, False, False))
                continue
            if t == "items":
                cv.create_rectangle(ex0, ey0, ex1, ey1, outline="#D6DEE8", dash=(2, 3))
                color = T.resolve_color(el.get("color", "#222222"), brand) or "#222222"
                line_color = T.resolve_color(el.get("line_color", ""), brand)
                prims = items_primitives(el, values.get(ITEMS_KEY, []), color, line_color)
                if not prims:
                    cv.create_text(ex0 + 3, ey0 + 2, anchor="nw", fill="#9AA5B1", text="[Items – none ordered]",
                                   font=self._font("Helvetica", max(int(9 * s), 8), False, True))
                for prim in prims:
                    self._draw_primitive(prim)
                continue
            if t not in ("field", "text"):
                continue
            # Designer-only outline so empty or white-on-white items are still findable.
            cv.create_rectangle(ex0, ey0, ex1, ey1, outline="#D6DEE8", dash=(2, 3))
            text = T.element_text(el, values, self.mapping)
            if not text.strip():
                if t == "field":
                    cv.create_text(ex0 + 3, ey0 + 2, anchor="nw", fill="#9AA5B1",
                                   text=f"[{self.mapping.field_label(el.get('field', ''))} – empty]",
                                   font=self._font("Helvetica", max(int(9 * s), 8), False, True))
                continue
            ix, iy, iw, ih = inner_box(el)
            lay = fit_text(text, el["font"], el["bold"], el["italic"], el["size"], iw, ih, el.get("shrink", True))
            f = self._font(el["font"], int(round(lay.size * s)), el["bold"], el["italic"])
            asc_pdf = ascent(lay.font, lay.size)
            top = text_top(el, lay, ih)
            tk_asc = f.metrics("ascent")
            color = T.resolve_color(el.get("color", "#000000"), brand) or "#000000"
            for i, line in enumerate(lay.lines):
                base_y = self.oy + (iy + top + asc_pdf + i * lay.leading) * s
                y = base_y - tk_asc
                if el["align"] == "right":
                    cv.create_text(self.ox + (ix + iw) * s, y, text=line, anchor="ne", font=f, fill=color)
                elif el["align"] == "center":
                    cv.create_text(self.ox + (ix + iw / 2) * s, y, text=line, anchor="n", font=f, fill=color)
                else:
                    cv.create_text(self.ox + ix * s, y, text=line, anchor="nw", font=f, fill=color)

        sel = self.tpl.find(self.selected) if self.selected else None
        if sel:
            sx0, sy0 = self._c(sel["x"], sel["y"])
            sx1, sy1 = self._c(sel["x"] + sel["w"], sel["y"] + sel["h"])
            cv.create_rectangle(sx0 - 1, sy0 - 1, sx1 + 1, sy1 + 1, outline=SELECT, width=2)
            for hx, hy in self._handles(sel).values():
                cv.create_rectangle(hx - HANDLE / 2, hy - HANDLE / 2, hx + HANDLE / 2, hy + HANDLE / 2,
                                    fill="#FFFFFF", outline=SELECT, width=1.5)
        pw, ph = self.tpl.page_size
        for gx in self._guides[0]:
            cv.create_line(*self._c(gx, 0), *self._c(gx, ph), fill=SNAP_GUIDE, width=2)
        for gy in self._guides[1]:
            cv.create_line(*self._c(0, gy), *self._c(pw, gy), fill=SNAP_GUIDE, width=2)
        off = set(T.off_page(self.tpl))
        for el in self._els:
            if el["id"] in off:
                cv.create_rectangle(*self._c(el["x"], el["y"]), *self._c(el["x"] + el["w"], el["y"] + el["h"]),
                                    outline=OFF_PAGE, width=2, dash=(5, 3))
        self._tk_images = self._tk_images[-60:]
        self._update_preview_label()
        self._draw_rulers()

    def _draw_primitive(self, prim):
        cv, s = self.canvas, self.scale
        kind = prim[0]
        if kind == "text":
            _, x, base, text, family, bold, italic, size, color, align = prim
            f = self._font(family, int(round(size * s)), bold, italic)
            y = self.oy + base * s - f.metrics("ascent")
            cv.create_text(self.ox + x * s, y, text=text, anchor="ne" if align == "right" else "nw",
                           font=f, fill=color)
        elif kind == "rect":
            _, x, y, w, h, color = prim
            x0, y0 = self._c(x, y)
            x1, y1 = self._c(x + w, y + h)
            cv.create_rectangle(x0, y0, x1, y1, outline=color)
        elif kind == "line":
            _, x1, y1, x2, y2, color = prim
            cv.create_line(*self._c(x1, y1), *self._c(x2, y2), fill=color)

    def _handles(self, el):
        x0, y0 = self._c(el["x"], el["y"])
        x1, y1 = self._c(el["x"] + el["w"], el["y"] + el["h"])
        return {"nw": (x0, y0), "ne": (x1, y0), "sw": (x0, y1), "se": (x1, y1)}

    # ---------------------------------------------------------- mouse/keys
    def _hit(self, cx, cy):
        px, py = self._p(cx, cy)
        tol = 3 / self.scale
        for el in reversed(self._els):
            if el["x"] - tol <= px <= el["x"] + el["w"] + tol and el["y"] - tol <= py <= el["y"] + el["h"] + tol:
                return el
        return None

    def _handle_at(self, cx, cy):
        sel = self.tpl.find(self.selected) if self.selected else None
        if not sel:
            return None
        for name, (hx, hy) in self._handles(sel).items():
            if abs(cx - hx) <= HANDLE and abs(cy - hy) <= HANDLE:
                return name
        return None

    def _canvas_xy(self, e):
        e.x, e.y = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)

    def _on_motion(self, e):
        self._canvas_xy(e)
        h = self._handle_at(e.x, e.y)
        cursor = ""
        if h:
            cursor = "sizing"
        elif self._hit(e.x, e.y):
            cursor = "fleur"
        try:
            self.canvas.configure(cursor=cursor)
        except tk.TclError:
            pass

    def _on_press(self, e):
        self._canvas_xy(e)
        self.canvas.focus_set()
        handle = self._handle_at(e.x, e.y)
        if handle:
            el = self.tpl.find(self.selected)
            self._drag = ("resize", handle, dict(el), e.x, e.y)
            return
        el = self._hit(e.x, e.y)
        if el is None:
            self._select(None)
            self._drag = None
            return
        if el["id"] != self.selected:
            self._select(el["id"])
        self._drag = ("move", None, dict(el), e.x, e.y)

    def _on_drag(self, e):
        if not self._drag:
            return
        self._canvas_xy(e)
        mode, handle, orig, sx, sy = self._drag
        el = self.tpl.find(self.selected)
        if not el:
            return
        dx = round((e.x - sx) / self.scale)
        dy = round((e.y - sy) / self.scale)
        pw, ph = self.tpl.page_size
        snap = not (e.state & FREE_MOVE_MASK)
        xs, ys = targets(self._els, el["id"], pw, ph) if snap else ([], [])
        tol = SNAP_PX / self.scale
        gx = gy = None
        if mode == "move":
            x = float(min(max(orig["x"] + dx, -orig["w"] + 8), pw - 8))
            y = float(min(max(orig["y"] + dy, -orig["h"] + 8), ph - 8))
            el["x"], el["y"], gx, gy = snap_move(x, y, orig["w"], orig["h"], xs, ys, tol)
        else:
            x0, y0 = orig["x"], orig["y"]
            x1, y1 = orig["x"] + orig["w"], orig["y"] + orig["h"]
            if "w" in handle:
                x0, gx = snap_edge(min(x0 + dx, x1 - 4), xs, tol)
                x0 = min(x0, x1 - 4)
            if "e" in handle:
                x1, gx = snap_edge(max(x1 + dx, x0 + 4), xs, tol)
                x1 = max(x1, x0 + 4)
            if "n" in handle:
                y0, gy = snap_edge(min(y0 + dy, y1 - 1), ys, tol)
                y0 = min(y0, y1 - 1)
            if "s" in handle:
                y1, gy = snap_edge(max(y1 + dy, y0 + 1), ys, tol)
                y1 = max(y1, y0 + 1)
            el["x"], el["y"], el["w"], el["h"] = float(x0), float(y0), float(x1 - x0), float(y1 - y0)
        self._guides = ([gx] if gx is not None else [], [gy] if gy is not None else [])
        self._mark_dirty()
        self._sync_geometry_vars()
        self.redraw()

    def _on_release(self, e):
        self._drag = None
        self._guides = ([], [])
        self.redraw()  # the scrollable area may have grown

    def _nudge(self, dx, dy, step):
        el = self.tpl.find(self.selected) if self.selected else None
        if not el:
            return "break"
        el["x"] += dx * step
        el["y"] += dy * step
        self._mark_dirty()
        self._sync_geometry_vars()
        self.redraw()
        return "break"

    # ------------------------------------------------------------- editing
    def _mark_dirty(self):
        if not self.dirty:
            self.dirty = True
            self.title("Templates — unsaved changes")

    def _select(self, element_id):
        self.selected = element_id
        self._show_props()
        self.redraw()

    def _place(self, w, h):
        """A free-ish spot near the middle of the visible page for a new item."""
        pw, ph = self.tpl.page_size
        n = sum(1 for _ in self._els) % 8
        return min(pw / 2 - w / 2 + n * 8, pw - w), min(ph / 3 + n * 8, ph - h)

    def _append(self, el):
        self._els.append(el)
        self._mark_dirty()
        self._select(el["id"])

    def _add_field(self, key):
        w, h = 220, 18
        x, y = self._place(w, h)
        self._append(T.make_element("field", x, y, w, h, field=key))

    def _add_items(self):
        pw, _ = self.tpl.page_size
        w, h = min(400, pw - 72), 220
        x, y = self._place(w, h)
        self._append(T.make_element("items", x, y, w, h))

    def _add_text(self):
        w, h = 200, 18
        x, y = self._place(w, h)
        self._append(T.make_element("text", x, y, w, h, text="New text"))
        self.after(50, self._focus_text_box)

    def _add_box(self):
        w, h = 200, 4
        x, y = self._place(w, h)
        self._append(T.make_element("box", x, y, w, h, fill="brand:accent"))

    def _add_logo(self):
        name = self._choose_image()
        if not name:
            return
        w, h = 160, 60
        x, y = 36, 36
        self._append(T.make_element("logo", x, y, w, h, image=name))

    def _choose_image(self) -> str | None:
        path = filedialog.askopenfilename(
            parent=self, title="Choose your logo",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.tif *.tiff"), ("All files", "*.*")])
        if not path:
            return None
        src = Path(path)
        try:
            with Image.open(src) as im:
                im.verify()
        except Exception:
            messagebox.showerror("Can't use that image",
                                 f"“{src.name}” isn't an image this app can read.\n\n"
                                 "Please choose a PNG or JPEG file.", parent=self)
            return None
        digest = hashlib.sha1(src.read_bytes()).hexdigest()[:8]
        dest_name = f"{src.stem}-{digest}{src.suffix.lower()}"
        dest = storage.assets_dir() / dest_name
        if not dest.exists():
            shutil.copy2(src, dest)
        return dest_name

    def _delete_selected(self):
        if not self.selected:
            return "break"
        self._els = [e for e in self._els if e["id"] != self.selected]
        self._mark_dirty()
        self._select(None)
        return "break"

    def _duplicate_selected(self):
        el = self.tpl.find(self.selected) if self.selected else None
        if not el:
            return
        dup = T.normalize_element(dict(el, id=T.new_id(), x=el["x"] + 12, y=el["y"] + 12))
        self._append(dup)

    def _reorder(self, to_front: bool):
        el = self.tpl.find(self.selected) if self.selected else None
        if not el:
            return
        self._els.remove(el)
        if to_front:
            self._els.append(el)
        else:
            self._els.insert(0, el)
        self._mark_dirty()
        self.redraw()

    def _set_brand(self, key, value):
        self.tpl.brand[key] = value
        self._mark_dirty()
        self._show_props()
        self.redraw()

    def _set_page(self, page):
        if page == self.tpl.page:
            return
        # Rescale the whole layout (both sides) to the new page; text sizes are kept.
        T.resize_page(self.tpl, page)
        self._mark_dirty()
        self._sync_geometry_vars()
        self.redraw()

    def _show_kind_options(self):
        """Settings that differ between pack-slip, bag-label and meal-label layouts."""
        for w in self.kind_box.winfo_children():
            w.pack_forget()
        if self.tpl.kind == T.MEAL:
            self.meal_for_var.set(T.MEAL_FOR[self.tpl.meal_for])
            self.meal_opts.pack(anchor="w", pady=(4, 0))
            self.meal_help.pack(anchor="w", pady=(2, 6))
            return
        self.bags_row.pack(fill="x", pady=(4, 0))
        self.bag_help.pack(anchor="w", pady=(2, 6))
        if self.tpl.kind == T.LABEL:
            self.bag_help.configure(text="One label per bag (\u201cBag 2/3\u201d), A\u2013Z by last name. "
                                         "0 = one label per order.")
            self.label_orders_var.set(T.LABEL_ORDERS[self.tpl.label_orders])
            self.label_opts.pack(anchor="w", pady=(0, 6))
        else:
            self.bag_help.configure(text="Bigger delivery orders get an extra slip per bag (\u201cBag: 2/2\u201d). "
                                         "Items ticked \u201cFirst bag only\u201d are left off the extra slips. 0 = off.")
            self.two_sided_var.set(self.tpl.two_sided)
            self.sides_box.pack(fill="x", pady=(2, 6))
            for w in self.sides_box.winfo_children()[1:]:
                w.pack_forget()
            if self.tpl.two_sided:
                self.side_row.pack(anchor="w", pady=(4, 0))
                self.sides_help.pack(anchor="w", pady=(2, 0))

    def _set_meal_for(self):
        key = next(k for k, v in T.MEAL_FOR.items() if v == self.meal_for_var.get())
        if key != self.tpl.meal_for:
            self.tpl.meal_for = key
            self._mark_dirty()

    def _meal_fields(self) -> MealFields:
        sheet = self._meal_sheet
        return MealFields(guess_meal_columns(sheet.headers) if sheet else None)

    def _set_label_orders(self):
        key = next(k for k, v in T.LABEL_ORDERS.items() if v == self.label_orders_var.get())
        if key != self.tpl.label_orders:
            self.tpl.label_orders = key
            self._mark_dirty()

    def _set_bag_size(self):
        if self._syncing:
            return
        try:
            size = max(0, int(self.bag_var.get() or 0))
        except ValueError:
            return
        if size != self.tpl.bag_size:
            self.tpl.bag_size = size
            self._mark_dirty()

    def _set_orientation(self, orientation):
        landscape = orientation == "Landscape"
        if landscape == self.tpl.landscape:
            return
        old = self.tpl.page_size
        self.tpl.landscape = landscape
        T.rescale(self.tpl, old)  # stretch the layout to the turned page; text sizes are kept
        self._mark_dirty()
        self.redraw()

    # ---------------------------------------------------------- properties
    def _show_props(self):
        for w in self.props.winfo_children():
            w.destroy()
        el = self.tpl.find(self.selected) if self.selected else None
        p = self.props
        if not el:
            ttk.Label(p, text="Nothing selected", font=("Helvetica", 13, "bold")).pack(anchor="w")
            ttk.Label(p, text="Click an item on the slip to change it, or use the Add buttons above.",
                      wraplength=290, foreground="#666666").pack(anchor="w", pady=4)
            return
        titles = {"field": "Spreadsheet field", "text": "Text", "logo": "Logo", "box": "Box / Line",
                  "items": "Item list"}
        ttk.Label(p, text=titles[el["type"]], font=("Helvetica", 13, "bold")).pack(anchor="w")
        grid = ttk.Frame(p)
        grid.pack(fill="x", pady=6)
        grid.columnconfigure(1, weight=1)
        row = [0]

        def add_row(label, widget):
            ttk.Label(grid, text=label).grid(row=row[0], column=0, sticky="w", pady=3, padx=(0, 8))
            widget.grid(row=row[0], column=1, sticky="w", pady=3)
            row[0] += 1

        def bind_var(var, key, conv=lambda v: v):
            def changed(*_):
                if self._syncing:
                    return
                try:
                    el[key] = conv(var.get())
                except (tk.TclError, ValueError):
                    return
                self._mark_dirty()
                self.redraw()
            var.trace_add("write", changed)

        def swatch(key, allow_none=True):
            return ColorSwatch(grid, lambda: self.tpl.brand, value=el.get(key, ""), allow_none=allow_none,
                               command=lambda v: (el.__setitem__(key, v), self._mark_dirty(), self.redraw()))

        t = el["type"]
        if t == "field":
            labels = [f["label"] for f in self.mapping.all_fields()]
            fvar = tk.StringVar(value=self.mapping.field_label(el.get("field", "")))
            combo = ttk.Combobox(grid, textvariable=fvar, values=labels, state="readonly", width=20)
            add_row("Shows", combo)

            def field_changed(*_):
                for f in self.mapping.all_fields():
                    if f["label"] == fvar.get():
                        el["field"] = f["key"]
                self._mark_dirty()
                self.redraw()
            combo.bind("<<ComboboxSelected>>", field_changed)
            lvar = tk.StringVar(value=el.get("label", ""))
            add_row("Label before it", ttk.Entry(grid, textvariable=lvar, width=22))
            bind_var(lvar, "label")
        elif t == "text":
            txt = tk.Text(grid, width=26, height=3, wrap="word", font=("Helvetica", 12),
                          highlightthickness=1, highlightbackground="#B0B4BA")
            txt.insert("1.0", el.get("text", ""))
            add_row("Text", txt)
            self._text_widget = txt

            def text_changed(_e=None):
                el["text"] = txt.get("1.0", "end-1c")
                self._mark_dirty()
                self.redraw()
            txt.bind("<KeyRelease>", text_changed)
            hint = ("Tip: type a field name in curly brackets, e.g. {Customer Name}, "
                    "to drop in that customer's value.")
            ttk.Label(grid, text=hint, foreground="#666666", wraplength=280).grid(
                row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1

        if t == "items":
            ttk.Label(grid, text="Lists every item this customer ordered, with quantity.",
                      foreground="#666666", wraplength=280).grid(row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            self._font_row(grid, add_row, el, bind_var)
            size_var = tk.DoubleVar(value=el["size"])
            add_row("Size", ttk.Spinbox(grid, from_=5, to=40, increment=1, textvariable=size_var, width=6))
            bind_var(size_var, "size", lambda v: max(4.0, min(float(v), 60.0)))
            add_row("Text color", swatch("color", allow_none=False))
            add_row("Row lines", swatch("line_color"))
            for key, text in (("show_boxes", "Tick boxes for packing"), ("row_lines", "Lines between items"),
                              ("shrink", "Shrink text to fit the box")):
                var = tk.BooleanVar(value=el.get(key, True))
                ttk.Checkbutton(grid, text=text, variable=var).grid(row=row[0], column=0, columnspan=2, sticky="w")
                row[0] += 1
                bind_var(var, key)
        if t in ("field", "text"):
            self._font_row(grid, add_row, el, bind_var)
            size_var = tk.DoubleVar(value=el["size"])
            add_row("Size", ttk.Spinbox(grid, from_=5, to=96, increment=1, textvariable=size_var, width=6))
            bind_var(size_var, "size", lambda v: max(4.0, min(float(v), 200.0)))
            style = ttk.Frame(grid)
            bvar, ivar = tk.BooleanVar(value=el["bold"]), tk.BooleanVar(value=el["italic"])
            ttk.Checkbutton(style, text="Bold", variable=bvar).pack(side="left")
            ttk.Checkbutton(style, text="Italic", variable=ivar).pack(side="left", padx=8)
            bind_var(bvar, "bold")
            bind_var(ivar, "italic")
            add_row("Style", style)
            align = ttk.Frame(grid)
            avar = tk.StringVar(value=el["align"])
            for a in ("left", "center", "right"):
                ttk.Radiobutton(align, text=a.title(), value=a, variable=avar).pack(side="left")
            bind_var(avar, "align")
            add_row("Align", align)
            add_row("Text color", swatch("color", allow_none=False))
            add_row("Background", swatch("fill"))
            add_row("Border", swatch("border"))
            shrink = tk.BooleanVar(value=el.get("shrink", True))
            cb = ttk.Checkbutton(grid, text="Shrink text to fit the box", variable=shrink)
            cb.grid(row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            bind_var(shrink, "shrink")
            middle = tk.BooleanVar(value=el.get("valign") == "middle")
            ttk.Checkbutton(grid, text="Center vertically in the box", variable=middle).grid(
                row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            bind_var(middle, "valign", lambda v: "middle" if v else "top")
        if t == "field":
            split = tk.BooleanVar(value=el.get("split_lines", False))
            bullets = tk.BooleanVar(value=el.get("bullets", False))
            ttk.Checkbutton(grid, text="One item per line (splits at , and ;)",
                            variable=split).grid(row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            ttk.Checkbutton(grid, text="Add bullet points", variable=bullets).grid(
                row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            bind_var(split, "split_lines")
            bind_var(bullets, "bullets")
        if t == "logo":
            ttk.Button(grid, text="Choose Image…", command=lambda: self._replace_logo(el)).grid(
                row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
            ttk.Label(grid, text="The logo keeps its shape and fits inside the box.",
                      foreground="#666666", wraplength=280).grid(row=row[0], column=0, columnspan=2, sticky="w")
            row[0] += 1
        if t == "box":
            add_row("Fill", swatch("fill"))
            add_row("Border", swatch("border"))
            rvar = tk.DoubleVar(value=el.get("radius", 0))
            add_row("Rounded corners", ttk.Spinbox(grid, from_=0, to=40, increment=1, textvariable=rvar, width=6))
            bind_var(rvar, "radius", lambda v: max(0.0, float(v)))

        first_only = tk.BooleanVar(value=bool(el.get("first_bag_only")))
        ttk.Checkbutton(grid, text="First bag only (left off extra bag slips)", variable=first_only).grid(
            row=row[0], column=0, columnspan=2, sticky="w", pady=(4, 0))
        row[0] += 1
        bind_var(first_only, "first_bag_only")

        # Position & size in the ruler's unit (inches or mm), not points.
        ttk.Separator(p).pack(fill="x", pady=6)
        geo = ttk.Frame(p)
        geo.pack(fill="x")
        unit = self._unit_pt()
        mm = self.units == "mm"
        ttk.Label(geo, text=f"Position & size ({'mm' if mm else 'inches'})").grid(row=0, column=0, columnspan=4,
                                                                                sticky="w")
        self._geo_vars = {}
        for i, (key, label) in enumerate((("x", "Left"), ("y", "Top"), ("w", "Width"), ("h", "Height"))):
            var = tk.StringVar(value=f"{el[key] / unit:.{1 if mm else 2}f}")
            ttk.Label(geo, text=label).grid(row=1 + i // 2, column=(i % 2) * 2, sticky="w", pady=2)
            ttk.Spinbox(geo, from_=-130 if mm else -5, to=800 if mm else 30, increment=1 if mm else 0.05,
                        textvariable=var, width=6, format="%.1f" if mm else "%.2f").grid(
                row=1 + i // 2, column=(i % 2) * 2 + 1, sticky="w", padx=(4, 12), pady=2)
            minimum = 1.0 if key in ("w", "h") else -1e9
            bind_var(var, key, lambda v, m=minimum, u=unit: max(m, round(float(v) * u, 1)))
            self._geo_vars[key] = var

        actions = ttk.Frame(p)
        actions.pack(fill="x", pady=(10, 0))
        ttk.Button(actions, text="Duplicate", command=self._duplicate_selected).grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Delete", command=self._delete_selected).grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Bring to Front", command=lambda: self._reorder(True)).grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Send to Back", command=lambda: self._reorder(False)).grid(row=1, column=1, sticky="ew", padx=2, pady=2)

    def _sync_geometry_vars(self):
        el = self.tpl.find(self.selected) if self.selected else None
        if not el or not getattr(self, "_geo_vars", None):
            return
        self._syncing = True
        try:
            unit, digits = self._unit_pt(), 1 if self.units == "mm" else 2
            for key, var in self._geo_vars.items():
                var.set(f"{el[key] / unit:.{digits}f}")
        finally:
            self._syncing = False

    def _focus_text_box(self):
        w = getattr(self, "_text_widget", None)
        if w is not None and w.winfo_exists():
            w.focus_set()
            w.tag_add("sel", "1.0", "end-1c")

    def _replace_logo(self, el):
        name = self._choose_image()
        if name:
            el["image"] = name
            self._mark_dirty()
            self.redraw()

    # ------------------------------------------------------- templates I/O
    def _kind_chosen(self):
        """Switch to the first template of the chosen kind (pack slips, bag labels or meal labels)."""
        kind = next(k for k, v in KIND_NAMES.items() if v == self.kind_var.get())
        if kind == self.tpl.kind:
            return
        if not self._confirm_discard():
            self.kind_var.set(KIND_NAMES[self.tpl.kind])
            return
        names = T.list_templates(kind)
        tpl = T.load_template(names[0]) if names else None
        if tpl is None:  # none of this kind yet: start from the built-in one
            tpl = _starter(kind, NEW_NAMES[kind])
            T.save_template(tpl)
        self._load(tpl)

    def _refresh_template_list(self):
        self.kind_var.set(KIND_NAMES[self.tpl.kind])
        names = T.list_templates(self.tpl.kind)
        if self.tpl.name not in names:
            names.append(self.tpl.name)
        self.tpl_combo.configure(values=sorted(names, key=str.lower))
        self.tpl_var.set(self.tpl.name)
        self.page_var.set(self.tpl.page)
        # A custom size (from an imported PDF) is offered alongside the usual ones while it's in use.
        self.page_combo.configure(values=list(T.PAGE_SIZES) + ([self.tpl.page] if self.tpl.page not in T.PAGE_SIZES
                                                               else []))
        self.orient_var.set(self.tpl.orientation)
        self._show_kind_options()
        self._syncing = True
        try:
            self.bag_var.set(str(self.tpl.bag_size))
        finally:
            self._syncing = False
        for key, sw in self.brand_swatches.items():
            sw.set(self.tpl.brand[key])

    def _confirm_discard(self) -> bool:
        """True if it's OK to leave the current template (saved, discarded, or unchanged)."""
        if not self.dirty:
            return True
        ans = messagebox.askyesnocancel("Save changes?",
                                        f"Save your changes to the “{self.tpl.name}” layout first?", parent=self)
        if ans is None:
            return False
        if ans:
            self._save()
        return True

    def _load(self, tpl: T.Template):
        self.tpl = tpl
        self.side = "front"
        self.side_var.set("front")
        if tpl.kind == T.MEAL:  # meal labels: the meal label file's fields
            self.sheet, self.mapping = self._meal_sheet, self._meal_fields()
        else:  # each pack-slip / bag-label layout has its own column matches
            self.sheet, self.mapping = self._orders_sheet, load_mapping(tpl.name) or Mapping()
        self._rebuild_field_menu()
        self.selected = None
        self.dirty = False
        self.title("Templates")
        self._refresh_template_list()
        self._show_props()
        self.redraw()

    def _switch_template(self, name):
        if name == self.tpl.name:
            return
        if not self._confirm_discard():
            self.tpl_var.set(self.tpl.name)
            return
        self._load(T.load_template(name) or T.default_template(name))

    def _unique_name_ok(self, name, current=None) -> bool:
        existing = {n.lower() for n in T.list_templates()}
        if current:
            existing.discard(current.lower())
        if name.lower() in existing:
            messagebox.showwarning("Name taken", f"There's already a layout called “{name}”.", parent=self)
            return False
        return True

    def _new_template(self):
        if not self._confirm_discard():
            return
        kind = self.tpl.kind
        prompt = ("A new pack slip template starts fresh, with its own spreadsheet columns and logo\n"
                  "(use it for a different business)." if kind == T.SLIP else
                  f"A new {KIND_NAMES[kind].lower()[:-1]} template starts from the built-in one.")
        name = ask_name(self, "New Template", f"{prompt} To make a variation of this one, use Duplicate "
                                              "instead.\n\nName for the new template:")
        if not name or not self._unique_name_ok(name):
            return
        tpl = _starter(kind, name)
        for el in tpl.elements:
            if el["type"] == "logo":
                el["image"] = ""
        T.save_template(tpl)
        self._load(tpl)

    def _export_template(self):
        if not self._confirm_discard():
            return
        if not T.template_path(self.tpl.name).exists():
            T.save_template(self.tpl)
        dest = filedialog.asksaveasfilename(
            parent=self, title="Export template", initialfile=f"{storage.safe_filename(self.tpl.name)}{template_io.EXTENSION}",
            defaultextension=template_io.EXTENSION, filetypes=[("Packs Be Slippin' template", f"*{template_io.EXTENSION}")])
        if not dest:
            return
        try:
            template_io.export_template(self.tpl.name, Path(dest))
        except (OSError, template_io.TemplateFileError) as e:
            messagebox.showerror("Couldn't export", str(e), parent=self)
            return
        messagebox.showinfo("Template exported", f"Saved “{Path(dest).name}”.\n\nOn another Mac: Templates → Manage ▾ → "
                            "Import a template file…, then pick this file. It brings the layout (front and back), "
                            "its logos, column matches and any fonts you added.", parent=self)

    def _import_template_file(self):
        if not self._confirm_discard():
            return
        path = filedialog.askopenfilename(parent=self, title="Import a template file",
                                          filetypes=[("Packs Be Slippin' template", f"*{template_io.EXTENSION}"),
                                                     ("All files", "*")])
        if not path:
            return
        new_name = None
        while True:
            try:
                name = template_io.import_template(Path(path), new_name)
                break
            except template_io.TemplateFileError as e:
                messagebox.showerror("Can't import that file", str(e), parent=self)
                return
            except template_io.NameTaken as e:
                new_name = ask_name(self, "Name taken", f"There's already a template called “{e.name}” on this Mac. "
                                                        "Name for the imported one:", f"{e.name} (imported)")
                if not new_name:
                    return
        self.dirty = False
        self._load(T.load_template(name))
        messagebox.showinfo("Template imported", f"“{name}” is ready. Check it, then click Save if you change it.",
                            parent=self)

    def _import_from_pdf(self):
        if not self._confirm_discard():
            return
        path = filedialog.askopenfilename(parent=self, title="Import a layout from a PDF",
                                          filetypes=[("PDF", "*.pdf *.PDF"), ("All files", "*")])
        if not path:
            return
        try:
            pdf = pdf_import.read_pdf(Path(path))
        except pdf_import.PdfImportError as e:
            messagebox.showerror("Can't import that PDF", str(e), parent=self)
            return
        dlg = ImportPdfDialog(self, pdf, Path(path), self.tpl.kind, set(T.list_templates()))
        if dlg.winfo_exists():
            self.wait_window(dlg)
        tpl = dlg.result
        if tpl is None:
            return
        T.save_template(tpl)
        note = ""
        if tpl.kind != T.MEAL and self.tpl.kind == tpl.kind:
            copy_mapping(self.tpl.name, tpl.name)  # same spreadsheet columns as the layout it was imported from
        elif tpl.kind != T.MEAL:
            note = "\n\nThen match its columns: Remap Fields on the main window."
        self.dirty = False
        self._load(tpl)
        messagebox.showinfo("Imported", f"“{tpl.name}” is ready. Check it over: drag anything that needs tidying, "
                            f"then click Save.{note}", parent=self)

    def _duplicate_template(self):
        name = ask_name(self, "Duplicate Layout", "Name for the copy:", f"{self.tpl.name} copy")
        if not name or not self._unique_name_ok(name):
            return
        tpl = self.tpl.copy(name)
        T.save_template(tpl)
        copy_mapping(self.tpl.name, name)
        self.dirty = False
        self._load(tpl)

    def _rename_template(self):
        old = self.tpl.name
        name = ask_name(self, "Rename Layout", "New name:", old)
        if not name or name == old or not self._unique_name_ok(name, current=old):
            return
        self.tpl.name = name
        T.save_template(self.tpl)
        T.delete_template(old)
        rename_mapping(old, name)
        settings = storage.load_settings()
        by_layout = settings.get("delivery_weekday_by_layout", {})
        if old in by_layout:
            by_layout[name] = by_layout.pop(old)
        if settings.get("template") == old:
            settings["template"] = name
            storage.save_settings(settings)
        self.dirty = False
        self.title("Templates")
        self._refresh_template_list()

    def _delete_template(self):
        names = T.list_templates(self.tpl.kind)
        if len(names) <= 1 and self.tpl.name in names:
            messagebox.showinfo("Can't delete", f"You need at least one template for {KIND_NAMES[self.tpl.kind].lower()}. "
                                "Create another one first.", parent=self)
            return
        if not messagebox.askyesno("Delete layout?", f"Delete the “{self.tpl.name}” layout? This can't be undone.",
                                   parent=self):
            return
        T.delete_template(self.tpl.name)
        delete_mapping(self.tpl.name)
        remaining = T.list_templates(self.tpl.kind) or T.ensure_default_template()
        self.dirty = False
        self._load(T.load_template(remaining[0]) or T.default_template())

    def _save(self):
        T.save_template(self.tpl)
        self.dirty = False
        self.title("Templates — saved")
        self.after(1500, lambda: self.winfo_exists() and not self.dirty and self.title("Templates"))
        self._refresh_template_list()

    def _preview_pdf(self):
        out = Path(tempfile.gettempdir()) / f"Pack Slip Preview - {storage.safe_filename(self.tpl.name)}.pdf"
        try:
            render_preview_pdf(out, self.tpl, self.mapping, self._values())
        except OSError as e:
            messagebox.showerror("Preview failed", f"The preview couldn't be created: {e}", parent=self)
            return
        open_path(out)

    def _close(self):
        if not self._confirm_discard():
            return
        name = self.tpl.name if T.template_path(self.tpl.name).exists() else None
        self.destroy()
        if self.on_close:
            self.on_close(name)
