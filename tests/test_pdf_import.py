"""Import from PDF: text, lines and boxes become template boxes in the same places; the Operator picks fields."""

import pytest
from reportlab.pdfgen.canvas import Canvas

from packslip import pdf_import, template as T

W, H = 360.0, 216.0   # a 3 x 5 in label turned sideways


def _label_pdf(path, pages=1, size=(W, H), scanned=False):
    c = Canvas(str(path), pagesize=size)
    for n in range(pages):
        if scanned:
            c.setFillColorRGB(0.5, 0.5, 0.5)
            c.rect(0, 0, size[0], size[1], fill=1, stroke=0)    # just a picture, no text
        elif n == 0:
            c.setFont("Helvetica-Bold", 17)
            c.drawRightString(348, 190, "Bershaw")                   # right-aligned surname
            c.setFillColorRGB(0, 0, 0)
            c.rect(12, 160, 336, 1.2, fill=1, stroke=0)              # a divider line
            c.setFont("Helvetica-Bold", 15)
            c.drawString(12, 140, "Cajun Shrimp Tacos")
            c.setFont("Helvetica", 9)
            c.drawString(270, 140, "Delivery: 12/27/26")             # label + value, same style
            c.setFont("Helvetica-Bold", 8)
            c.drawString(12, 110, "INGREDIENTS:")
            c.setFont("Helvetica", 8)
            c.drawString(70, 110, "Shrimp, flour tortillas, cabbage,")
            c.drawString(12, 100, "corn, black beans, tomato, red onion.")
            c.setStrokeColorRGB(0, 0, 0)
            c.rect(12, 40, 336, 30, fill=0, stroke=1)                # a bordered box
            c.drawString(20, 52, "HEATING: Microwave 60 sec.")
        else:
            c.setFont("Helvetica", 12)
            c.drawString(30, 100, "Thank you for ordering!")
        c.showPage()
    c.save()
    return path


def _texts(pieces):
    return {p.text: p for p in pieces if p.kind == "text"}


def test_text_lines_and_boxes_come_in_where_they_were(tmp_path):
    pdf = pdf_import.read_pdf(_label_pdf(tmp_path / "l.pdf"))
    assert (pdf.page, pdf.landscape) == ("Label (3 × 5 in)", True)
    pieces = pdf.pages[0]
    t = _texts(pieces)
    title = t["Cajun Shrimp Tacos"]
    assert title.bold and abs(title.size - 15) < 0.1 and abs(title.x - 12) < 1
    assert abs(title.y - (H - 140 - 15 * 0.718)) < 1.5                  # top of the text, from the top of the page
    assert t["Bershaw"].align == "right" and abs(t["Bershaw"].x + t["Bershaw"].w - 348) < 1.5
    # a paragraph of the same style is one box; its bold lead-in stays its own box
    para = next(p for p in pieces if p.kind == "text" and p.text.startswith("Shrimp"))
    assert "corn, black beans" in para.text and not para.bold and t["INGREDIENTS:"].bold
    kinds = [(p.kind, p.border, p.fill) for p in pieces if p.kind == "box"]
    assert ("box", "", "#000000") in kinds and ("box", "#000000", "") in kinds       # divider + bordered box


def test_label_and_value_split():
    assert pdf_import.split_label("Delivery: 12/27/26") == ("Delivery:", "12/27/26")
    assert pdf_import.split_label("Cajun Shrimp Tacos") is None
    assert pdf_import.split_label("HEATING: Microwave 60 sec. Then stir: carefully") == (
        "HEATING:", "Microwave 60 sec. Then stir: carefully")


def test_making_the_template_with_the_operators_choices(tmp_path):
    pdf = pdf_import.read_pdf(_label_pdf(tmp_path / "l.pdf"))
    t = _texts(pdf.pages[0])
    choices = {t["Bershaw"].id: ("last_name", False), t["Delivery: 12/27/26"].id: ("delivery_date_short", True),
               t["Cajun Shrimp Tacos"].id: ("product", False)}
    tpl = pdf_import.make_template(pdf, "Imported label", T.MEAL, choices)
    assert tpl.kind == T.MEAL and tpl.page == "Label (3 × 5 in)" and tpl.landscape and not tpl.two_sided
    by_field = {e.get("field"): e for e in tpl.elements if e["type"] == "field"}
    assert by_field["delivery_date_short"]["label"] == "Delivery:"
    assert by_field["last_name"]["align"] == "right" and by_field["last_name"]["bold"]
    assert any(e["type"] == "text" and e["text"] == "INGREDIENTS:" and e["bold"] for e in tpl.elements)
    assert all(e["x"] >= -1 and e["x"] + e["w"] <= W + 1 for e in tpl.elements)       # all on the page
    T.save_template(tpl)
    assert T.load_template("Imported label").page_size == (W, H)


def test_two_pages_make_a_two_sided_pack_slip(tmp_path):
    pdf = pdf_import.read_pdf(_label_pdf(tmp_path / "two.pdf", pages=2))
    tpl = pdf_import.make_template(pdf, "Two", T.SLIP, {})
    assert tpl.two_sided and any("Thank you" in e.get("text", "") for e in tpl.back_elements)
    assert not pdf_import.make_template(pdf, "L", T.LABEL, {}).two_sided           # labels: first page only


def test_odd_sizes_become_custom_pages(tmp_path):
    pdf = pdf_import.read_pdf(_label_pdf(tmp_path / "odd.pdf", size=(378, 252)))
    assert (pdf.page, pdf.landscape) == ("Custom (5.25 × 3.5 in)", False)


def test_scanned_or_picture_pdfs_are_refused_plainly(tmp_path):
    with pytest.raises(pdf_import.PdfImportError, match="no text"):
        pdf_import.read_pdf(_label_pdf(tmp_path / "scan.pdf", scanned=True))
    bad = tmp_path / "not.pdf"
    bad.write_text("hello")
    with pytest.raises(pdf_import.PdfImportError, match="couldn't be read"):
        pdf_import.read_pdf(bad)
