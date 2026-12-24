"""Import from PDF: name and type, then for each piece of text "keep as typed" or "fill from a field"."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from . import template as T
from .mapping import Mapping
from .meal_labels import MEAL_LABEL_FIELDS
from .pdf_import import ImportedPdf, make_template, split_label
from .ui_common import ScrollFrame, center_on, dropdown, make_modal

KEEP = "Keep as typed"
KINDS = [(T.SLIP, "Pack slip"), (T.LABEL, "Bag label"), (T.MEAL, "Meal label")]


def field_choices(kind: str) -> list[tuple[str, str]]:
    """(key, label) of the fields a layout of this kind can show."""
    if kind == T.MEAL:
        return [(k, label) for k, label, _ in MEAL_LABEL_FIELDS]
    return [(f["key"], f["label"]) for f in Mapping().all_fields()]


class ImportPdfDialog(tk.Toplevel):
    """Modal. After it closes, `.result` is the new Template (not saved yet), or None if cancelled."""

    def __init__(self, master, pdf: ImportedPdf, pdf_path: Path, kind: str, taken_names: set[str]):
        super().__init__(master)
        self.title("Import from PDF")
        self.transient(master)
        self.minsize(900, 560)
        self.pdf, self.taken = pdf, {n.lower() for n in taken_names}
        self.result: T.Template | None = None
        self._choice: dict[str, tk.StringVar] = {}
        self._keep_label: dict[str, tk.BooleanVar] = {}

        f = ttk.Frame(self, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Import from PDF", font=("Helvetica", 15, "bold")).pack(anchor="w")
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(8, 0))
        ttk.Label(top, text="Name").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=pdf_path.stem)
        ttk.Entry(top, textvariable=self.name_var, width=36).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(top, text="It's a").grid(row=1, column=0, sticky="w", pady=(6, 0))
        kinds = ttk.Frame(top)
        kinds.grid(row=1, column=1, sticky="w", padx=8, pady=(6, 0))
        self.kind_var = tk.StringVar(value=kind)
        for value, text in KINDS:
            ttk.Radiobutton(kinds, text=text, value=value, variable=self.kind_var,
                            command=self._fill_rows).pack(side="left", padx=(0, 12))
        orient = "landscape" if pdf.landscape else "portrait"
        texts = sum(1 for p in pdf.pages[0] if p.kind == "text")
        self.info = ttk.Label(f, text="", foreground="#555555", wraplength=860, justify="left")
        self.info.pack(anchor="w", pady=(8, 4))
        self._info_base = (f"Page: {pdf.page}, {orient} (from the PDF). {texts} pieces of text, plus its lines, "
                           "boxes and pictures, go where they are in the PDF.")
        ttk.Label(f, text="For each piece of text: keep it as typed, or fill it from a field (it then shows each "
                          "customer's or meal's own value).", wraplength=860).pack(anchor="w", pady=(4, 6))
        self.rows = ScrollFrame(f, height=300)
        self.rows.pack(fill="both", expand=True)
        self.error = ttk.Label(f, text="", foreground="#B00020")
        self.error.pack(anchor="w", pady=(6, 0))
        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="Import", command=self._import, default="active").pack(side="right", padx=8)
        self.bind("<Escape>", lambda e: self.destroy())
        self._fill_rows()
        center_on(self, master)
        make_modal(self)

    def _fill_rows(self):
        kind = self.kind_var.get()
        two = kind == T.SLIP and len(self.pdf.pages) > 1
        extra = (" Its 2nd page becomes the back (two-sided)." if two else
                 " Only the first page is used." if len(self.pdf.pages) > 1 else "")
        self.info.configure(text=self._info_base + extra)
        fields = field_choices(kind)
        labels = [KEEP] + [label for _, label in fields]
        self._key_for = {label: key for key, label in fields}
        for w in self.rows.inner.winfo_children():
            w.destroy()
        r = 0
        for n, pieces in enumerate(self.pdf.pages[:2 if two else 1]):
            if two:
                tk.Label(self.rows.inner, text="Front" if n == 0 else "Back", font=("Helvetica", 12, "bold")).grid(
                    row=r, column=0, sticky="w", pady=(6 if n else 0, 2))
                r += 1
            for pc in pieces:
                if pc.kind != "text":
                    continue
                shown = pc.text if len(pc.text) <= 40 else pc.text[:39] + "…"
                tk.Label(self.rows.inner, text=shown, anchor="w", width=38,
                         font=("Helvetica", 12, "bold" if pc.bold else "normal")).grid(
                    row=r, column=0, sticky="w", padx=(4, 8), pady=1)
                var = self._choice.setdefault(pc.id, tk.StringVar(value=KEEP))
                if var.get() not in labels:
                    var.set(KEEP)
                dropdown(self.rows.inner, var, labels, width=24).grid(row=r, column=1, sticky="w", pady=1)
                parts = split_label(pc.text)
                if parts:
                    keep = self._keep_label.setdefault(pc.id, tk.BooleanVar(value=True))
                    ttk.Checkbutton(self.rows.inner, text=f"keep “{parts[0]}” in front", variable=keep).grid(
                        row=r, column=2, sticky="w", padx=(8, 0))
                r += 1

    def _import(self):
        name = " ".join(self.name_var.get().split())
        if not name:
            self.error.configure(text="Give the template a name.")
            return
        if name.lower() in self.taken:
            self.error.configure(text=f"There's already a template called “{name}”. Pick another name.")
            return
        choices = {}
        for pid, var in self._choice.items():
            key = self._key_for.get(var.get())
            if key:
                choices[pid] = (key, bool(self._keep_label.get(pid) and self._keep_label[pid].get()))
        self.result = make_template(self.pdf, name, self.kind_var.get(), choices)
        self.destroy()
