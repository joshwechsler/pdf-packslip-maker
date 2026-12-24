"""Template files: one .pbs-template file holds a layout with everything it needs, to move it to another Mac.

The file is a zip: template.json (front and back), mapping.json (its column matches, if any),
assets/ (its logo pictures) and fonts/ (fonts added on this Mac that it uses; the built-in and bundled
fonts are in every copy of the app). Importing never overwrites a template or a different logo."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from . import fonts, storage, template as T
from .mapping import Mapping, load_mapping, save_mapping

EXTENSION = ".pbs-template"
FORMAT = 1
_MAX_FILE = 30 * 1024 * 1024   # bytes; nothing in a template file is anywhere near this


class TemplateFileError(Exception):
    """A file that can't be imported, with a reason the Operator can act on."""


class NameTaken(Exception):
    """A template with this name is already on this Mac; import with another name."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def _all_elements(t: T.Template) -> list[dict]:
    return t.elements + t.back_elements


def export_template(name: str, dest: Path) -> Path:
    t = T.load_template(name)
    if t is None:
        raise TemplateFileError(f"There's no template called “{name}” to export.")
    dest = Path(dest)
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("format.json", json.dumps({"format": FORMAT, "app": "Packs Be Slippin'"}))
        z.writestr("template.json", json.dumps(t.to_json(), indent=1))
        m = load_mapping(name)
        if m is not None:
            z.writestr("mapping.json", json.dumps(m.to_json(), indent=1))
        for image in sorted({e.get("image") for e in _all_elements(t) if e["type"] == "logo" and e.get("image")}):
            src = storage.assets_dir() / image
            if src.is_file():
                z.write(src, f"assets/{image}")
        for family in sorted({e.get("font") for e in _all_elements(t) if e.get("font")}):
            for f in fonts.added_files(family):
                z.write(f, f"fonts/{f.name}")
    return dest


def _safe_name(entry: str) -> str | None:
    """The file name inside a folder of the zip, or None for anything odd (no paths, no dot files)."""
    name = entry.rsplit("/", 1)[-1]
    if not name or name.startswith(".") or "\\" in name or name != storage.safe_filename(name):
        return None
    return name


def read_template_name(path: Path) -> str:
    """The name stored in a template file (to suggest it, or ask for another if it's taken)."""
    return _open(path)[1].get("name") or Path(path).stem


def _open(path: Path) -> tuple[zipfile.ZipFile, dict]:
    try:
        z = zipfile.ZipFile(path)
        data = json.loads(z.read("template.json"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise TemplateFileError(f"“{Path(path).name}” isn't a template file. Use a file made with Export Template "
                                f"(it ends in {EXTENSION}).") from e
    if not isinstance(data, dict):
        raise TemplateFileError(f"“{Path(path).name}” isn't a template file.")
    return z, data


def import_template(path: Path, new_name: str | None = None) -> str:
    """Add the template in `path` to this Mac and return its name. Raises NameTaken if its name is
    used and no new_name is given."""
    z, data = _open(path)
    with z:
        name = (new_name or data.get("name") or Path(path).stem).strip()
        if T.load_template(name) is not None:
            raise NameTaken(name)
        files = {i.filename: i for i in z.infolist() if not i.is_dir() and i.file_size <= _MAX_FILE}

        # Logos: copy each in; a different picture already using the name gets a new name.
        renamed: dict[str, str] = {}
        for entry in files:
            if not entry.startswith("assets/") or entry.count("/") != 1 or not (fname := _safe_name(entry)):
                continue
            blob = z.read(entry)
            target = storage.assets_dir() / fname
            if target.exists() and target.read_bytes() != blob:
                stem, dot, ext = fname.rpartition(".")
                fname = f"{stem or ext}-{hashlib.sha1(blob).hexdigest()[:8]}{dot}{ext if stem else ''}"
                target = storage.assets_dir() / fname
            if not target.exists():
                target.write_bytes(blob)
            renamed[entry.split("/", 1)[1]] = fname

        # Fonts it uses that this Mac doesn't have yet.
        new_fonts = []
        for entry in files:
            if entry.startswith("fonts/") and entry.count("/") == 1 and (fname := _safe_name(entry)):
                target = fonts.user_dir() / fname
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(entry))
                    new_fonts.append(target)
        if new_fonts:
            fonts.reset()

        t = T.Template.from_json(data)
        t.name = name
        for el in _all_elements(t):
            if el["type"] == "logo":
                el["image"] = renamed.get(el.get("image") or "", "")   # a logo that wasn't in the file: blank
        T.save_template(t)
        if "mapping.json" in files:
            try:
                save_mapping(Mapping.from_json(json.loads(z.read("mapping.json"))), name)
            except (ValueError, TypeError, KeyError):
                pass  # the layout still imports; its columns are matched again with Remap Fields
    return name
