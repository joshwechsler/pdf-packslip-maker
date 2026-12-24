"""Import a layout from a PDF made by another program (Canva, Word, a browser's Save as PDF…).

Deterministic: the PDF's own text (with its position, size and bold/italic), its lines and boxes, and its
pictures become template boxes in the same places. Text in one style that runs over several lines is one
paragraph box; a change of style in a line ("**INGREDIENTS:** Shrimp…") starts a new box. The Operator then
picks, for each piece of text, whether it stays as typed or fills from a field (import_window.py).
PDFs that are only a picture (scans) have no text to read and are refused.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from dataclasses import dataclass, field

from reportlab.pdfbase.pdfmetrics import stringWidth

from . import fonts, storage, template as T
from .layout import LEADING, ascent, pdf_font

MAX_PAGES = 2            # front and (pack slips) back


class PdfImportError(Exception):
    """A PDF that can't be imported, with a reason the Operator can act on."""


@dataclass
class Piece:
    """One box to be: text, a box/line, or a picture. Positions in points from the page's top-left."""
    id: str
    kind: str                       # "text" | "box" | "logo"
    x: float
    y: float
    w: float
    h: float
    text: str = ""
    font: str = "Helvetica"
    size: float = 11.0
    bold: bool = False
    italic: bool = False
    align: str = "left"
    fill: str = ""
    border: str = ""
    border_width: float = 1.0
    image: bytes | None = None
    image_ext: str = "png"


@dataclass
class ImportedPdf:
    page: str
    landscape: bool
    width: float
    height: float
    pages: list[list[Piece]] = field(default_factory=list)


@dataclass
class _Seg:
    """Text on one line in one style (pieces of the same line are merged first)."""
    text: str
    x: float
    base: float          # baseline, from the top of the page
    size: float
    family: str
    bold: bool
    italic: bool

    @property
    def style(self):
        return self.family, self.bold, self.italic, round(self.size * 2) / 2

    @property
    def width(self) -> float:
        return stringWidth(self.text, pdf_font(self.family, self.bold, self.italic), self.size)


# ----------------------------------------------------------------------------- reading
def split_label(text: str) -> tuple[str, str] | None:
    """'Delivery: 12/27/26' -> ('Delivery:', '12/27/26'): a short label ending in a colon, then the value."""
    m = re.match(r"^\s*([^:\n]{1,30}:)\s*(\S.*)$", text, re.S)
    return (m.group(1).strip(), m.group(2).strip()) if m else None


def _family(base_font: str) -> tuple[str, bool, bool]:
    name = re.sub(r"^[A-Z]{6}\+", "", base_font.lstrip("/"))
    flat = name.lower().replace("-", "").replace(" ", "").replace(",", "")
    bold = bool(re.search(r"bold|black|heavy|semibold|demi", flat))
    italic = bool(re.search(r"italic|oblique", flat))
    for fam in fonts.families():
        if fam not in fonts.BUILTIN and flat.startswith(fam.lower().replace(" ", "")):
            return fam, bold, italic
    if "courier" in flat or "mono" in flat:
        return "Courier", bold, italic
    if "times" in flat or "georgia" in flat or ("serif" in flat and "sans" not in flat) or "garamond" in flat:
        return "Times", bold, italic
    return "Helvetica", bold, italic


def _color(values) -> str:
    v = [float(x) for x in values]
    if len(v) == 1:
        r = g = b = v[0]
    elif len(v) == 3:
        r, g, b = v
    elif len(v) == 4:  # CMYK
        c, m, y, k = v
        r, g, b = (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    else:
        return "#000000"
    return "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, round(x * 255))) for x in (r, g, b)))


def _mul(a, b):
    """Multiply two PDF matrices (a then b)."""
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def _text_segments(page, ox: float, oy: float, height: float) -> list[_Seg]:
    runs: list[_Seg] = []

    def visit(text, cm, tm, font_dict, font_size):
        text = (text or "").replace("\xa0", " ").replace("\n", " ")
        if not text.strip() or not font_size:
            return
        m = _mul([float(x) for x in tm], [float(x) for x in cm])
        if abs(m[1]) > 0.01 * abs(m[0] or 1) or abs(m[2]) > 0.01 * abs(m[3] or 1):
            return  # rotated text isn't supported by the designer
        size = round(float(font_size) * abs(m[3] or m[0]), 2)
        family, bold, italic = _family(str((font_dict or {}).get("/BaseFont", "Helvetica")))
        lead = len(text) - len(text.lstrip())
        x = m[4] - ox + stringWidth(" " * lead, pdf_font(family, bold, italic), size)
        runs.append(_Seg(" ".join(text.split()), x, height - (m[5] - oy), size, family, bold, italic))

    page.extract_text(visitor_text=visit)
    runs.sort(key=lambda s: (round(s.base), s.x))
    # Pieces of the same line in the same style, close together, are one segment.
    merged: list[_Seg] = []
    for s in runs:
        p = merged[-1] if merged else None
        if p and abs(p.base - s.base) < 0.3 * s.size and p.style == s.style:
            gap = s.x - (p.x + p.width)
            if -0.5 * s.size < gap < 0.8 * s.size:
                p.text = p.text + (" " if gap > 0.12 * s.size else "") + s.text
                continue
        merged.append(s)
    return merged


def _shapes(reader, page, ox: float, oy: float, height: float, width: float) -> list[Piece]:
    """Filled and outlined rectangles, straight lines and pictures from the page's drawing commands."""
    from pypdf.generic import ContentStream
    try:
        ops = ContentStream(page.get_contents(), reader).operations
    except Exception:  # noqa: BLE001 - a page we can't parse just has no shapes
        return []
    out: list[Piece] = []
    ctm = [1.0, 0, 0, 1.0, 0, 0]
    fill, stroke, lw = "#000000", "#000000", 1.0
    stack = []
    rects: list[tuple[float, float, float, float]] = []
    lines: list[tuple[float, float, float, float]] = []
    cur = None

    def pt(x, y):
        return (ctm[0] * x + ctm[2] * y + ctm[4] - ox, height - (ctm[1] * x + ctm[3] * y + ctm[5] - oy))

    def scale():
        return math.sqrt(abs(ctm[0] * ctm[3] - ctm[1] * ctm[2])) or 1.0

    def emit(filled: bool, stroked: bool):
        for (x0, y0, x1, y1) in rects:
            x, y, w, h = min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)
            if filled and not (fill == "#FFFFFF" and w >= 0.9 * width and h >= 0.9 * height):
                if not (fill == "#FFFFFF" and not stroked):  # white fills are page background, not design
                    out.append(Piece("", "box", x, y, max(w, 0.5), max(h, 0.5), fill=fill,
                                     border=stroke if stroked else "", border_width=lw * scale()))
                    continue
            if stroked:
                out.append(Piece("", "box", x, y, max(w, 0.5), max(h, 0.5), border=stroke, border_width=lw * scale()))
        if stroked:
            t = max(lw * scale(), 0.5)
            for (x0, y0, x1, y1) in lines:
                if abs(y0 - y1) < 0.5:     # horizontal
                    out.append(Piece("", "box", min(x0, x1), y0 - t / 2, abs(x1 - x0), t, fill=stroke))
                elif abs(x0 - x1) < 0.5:   # vertical
                    out.append(Piece("", "box", x0 - t / 2, min(y0, y1), t, abs(y1 - y0), fill=stroke))

    for operands, op in ops:
        op = op.decode("latin-1") if isinstance(op, bytes) else op
        try:
            if op == "q":
                stack.append((list(ctm), fill, stroke, lw))
            elif op == "Q" and stack:
                ctm, fill, stroke, lw = stack.pop()
            elif op == "cm":
                ctm = _mul([float(v) for v in operands], ctm)
            elif op == "w":
                lw = float(operands[0])
            elif op in ("rg", "g", "k", "sc", "scn") and operands and all(
                    isinstance(v, (int, float)) or hasattr(v, "as_numeric") for v in operands):
                fill = _color(operands)
            elif op in ("RG", "G", "K", "SC", "SCN") and operands and all(
                    isinstance(v, (int, float)) or hasattr(v, "as_numeric") for v in operands):
                stroke = _color(operands)
            elif op == "re":
                x, y, w, h = (float(v) for v in operands)
                (ax, ay), (bx, by) = pt(x, y), pt(x + w, y + h)
                rects.append((ax, ay, bx, by))
            elif op == "m":
                cur = pt(float(operands[0]), float(operands[1]))
            elif op == "l" and cur is not None:
                nxt = pt(float(operands[0]), float(operands[1]))
                lines.append((cur[0], cur[1], nxt[0], nxt[1]))
                cur = nxt
            elif op in ("f", "F", "f*"):
                emit(True, False)
                rects, lines, cur = [], [], None
            elif op in ("B", "B*", "b", "b*"):
                emit(True, True)
                rects, lines, cur = [], [], None
            elif op in ("S", "s"):
                emit(False, True)
                rects, lines, cur = [], [], None
            elif op == "n":
                rects, lines, cur = [], [], None    # a clipping path: not drawn
            elif op == "Do":
                pic = _picture(page, operands[0])
                if pic:
                    (ax, ay), (bx, by) = pt(0, 0), pt(1, 1)
                    out.append(Piece("", "logo", min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay),
                                     image=pic[0], image_ext=pic[1]))
        except (ValueError, TypeError, IndexError):
            continue
    return out


def _picture(page, name) -> tuple[bytes, str] | None:
    """PNG bytes of an image the page draws (None for anything else)."""
    try:
        xobj = page["/Resources"]["/XObject"][name].get_object()
        if xobj.get("/Subtype") != "/Image":
            return None
        from pypdf.filters import _xobj_to_image
        img = _xobj_to_image(xobj)[2]
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), "png"
    except Exception:  # noqa: BLE001 - a picture that can't be read is left out
        return None


def _layout_text(segs: list[_Seg], width: float) -> list[Piece]:
    """Segments -> text boxes: paragraphs joined, alignment guessed, each box wide enough for longer data."""
    if not segs:
        return []
    margin = max(4.0, min(s.x for s in segs))
    line_left = {}
    for s in segs:
        k = round(s.base)
        line_left[k] = min(line_left.get(k, s.x), s.x)
    paras: list[list[_Seg]] = []
    for s in sorted(segs, key=lambda s: (s.base, s.x)):
        leftmost = s.x <= line_left[round(s.base)] + 0.5
        for p in paras:
            last = p[-1]
            step = s.base - last.base
            if last.style != s.style or not (0.5 * s.size < step <= 1.7 * s.size):
                continue
            same_column = abs(s.x - p[0].x) < 2
            hangs_under_lead = leftmost and line_left[round(p[0].base)] - 2 <= s.x <= p[0].x + 2
            if same_column or hangs_under_lead:
                p.append(s)
                break
        else:
            paras.append([s])

    boxes = []
    for p in paras:
        first = p[0]
        right = max(s.x + s.width for s in p)
        x = first.x
        top = first.base - ascent(pdf_font(first.family, first.bold, first.italic), first.size)
        bottom = p[-1].base + first.size * 0.3
        boxes.append([p, x, top, right, max(bottom - top, len(p) * first.size * LEADING)])

    pieces = []
    for i, (p, x, top, right, h) in enumerate(boxes):
        s = p[0]
        band = [b for j, b in enumerate(boxes) if j != i and b[2] < top + h and top < b[2] + b[4]]
        align = "left"
        if len(p) == 1 and x > width * 0.4 and width - right <= margin + 3:
            align = "right"
        elif len(p) == 1 and abs((x + right) / 2 - width / 2) < 4 and x > margin + 20:
            align = "center"
        if align == "right":
            left_limit = max([b[3] + 4 for b in band if b[3] <= x] + [margin])
            bx, bw = left_limit, right - left_limit
        elif align == "center":
            bx, bw = margin, width - 2 * margin
        else:
            right_limit = min([b[1] - 4 for b in band if b[1] >= right - 1] + [width - margin])
            bx, bw = x, max(right_limit - x, right - x + 2)
        pieces.append(Piece("", "text", bx, top, max(bw, 4.0), h + s.size * 0.15,
                            text=" ".join(seg.text for seg in p), font=s.family, size=s.size,
                            bold=s.bold, italic=s.italic, align=align))
    return pieces


def read_pdf(path) -> ImportedPdf:
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path))
        pages = reader.pages[:MAX_PAGES]
        box = pages[0].mediabox
    except Exception as e:  # noqa: BLE001 - pypdf raises several kinds for damaged files
        raise PdfImportError(f"This PDF couldn't be read ({e}). Export it again from the program you designed it "
                             "in, then try again.") from e
    ox, oy, width, height = float(box.left), float(box.bottom), float(box.width), float(box.height)
    page_name, landscape = T.page_for_size(width, height)
    out = ImportedPdf(page_name, landscape, width, height)
    for n, page in enumerate(pages):
        segs = _text_segments(page, ox, oy, height)
        if n == 0 and not segs:
            raise PdfImportError("This PDF has no text in it that can be read, only a picture (for example a scan "
                                 "or a photo). Export the design as a PDF from the program you made it in instead.")
        pieces = _shapes(reader, page, ox, oy, height, width) + _layout_text(segs, width)
        for i, pc in enumerate(pieces):
            pc.id = f"p{n}-{i}"
        out.pages.append(pieces)
    return out


# ----------------------------------------------------------------------------- building the template
def make_template(pdf: ImportedPdf, name: str, kind: str, choices: dict[str, tuple[str | None, bool]]) -> T.Template:
    """The template for the Operator's choices: {piece id: (field key or None for "keep as is", keep label)}."""
    t = T.Template(name=name, page=pdf.page, landscape=pdf.landscape, kind=kind,
                   upgrades=["pickup_access", "driver", "pickup_bag_6", "meal_wrap"])   # nothing gets added on load

    def elements(pieces):
        els = []
        for pc in sorted(pieces, key=lambda p: {"box": 0, "logo": 1, "text": 2}[p.kind]):
            if pc.kind == "box":
                els.append(T.make_element("box", pc.x, pc.y, pc.w, pc.h, fill=pc.fill, border=pc.border,
                                          border_width=round(pc.border_width, 2)))
            elif pc.kind == "logo":
                fname = f"imported-{hashlib.sha1(pc.image).hexdigest()[:10]}.{pc.image_ext}"
                target = storage.assets_dir() / fname
                if not target.exists():
                    target.write_bytes(pc.image)
                els.append(T.make_element("logo", pc.x, pc.y, pc.w, pc.h, image=fname))
            else:
                style = dict(font=pc.font, size=pc.size, bold=pc.bold, italic=pc.italic, align=pc.align,
                             color="#000000", shrink=True)
                key, keep_label = choices.get(pc.id, (None, False))
                if key:
                    parts = split_label(pc.text) if keep_label else None
                    els.append(T.make_element("field", pc.x, pc.y, pc.w, pc.h, field=key,
                                              label=parts[0] if parts else "", **style))
                else:
                    els.append(T.make_element("text", pc.x, pc.y, pc.w, pc.h, text=pc.text, **style))
        return els

    t.elements = elements(pdf.pages[0])
    if kind == T.SLIP and len(pdf.pages) > 1:
        t.two_sided = True
        t.back_elements = elements(pdf.pages[1])
    return t
