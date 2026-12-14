"""Two-sided pack slips: every slip page is followed by its back, so a duplex print lines up."""

from pypdf import PdfReader

from packslip import template as T
from packslip.mapping import Mapping, auto_map
from packslip.pdfgen import generate_pdf, render_preview_pdf
from packslip.spreadsheet import load

BACK = "Heat at 350 for 10 minutes"


def _sheet(tmp_path):
    p = tmp_path / "o.csv"
    p.write_text("Order,Customer,Fulfillment Type,Product,Quantity,Full Address\n"
                 '1,Ann Big,ScheduledDelivery,Oats,9,"1 A St, Milford, CT 06460"\n'
                 '1,Ann Big,ScheduledDelivery,Chili,6,"1 A St, Milford, CT 06460"\n'
                 '2,Bo Small,ScheduledDelivery,Tacos,4,"2 B St, Milford, CT 06460"\n'
                 '3,Cy Pickup,InStorePickup,Pie,12,\n')
    sheet = load(p)
    return sheet, auto_map(Mapping(), sheet.headers, sheet.rows)


def _two_sided(tpl):
    tpl.two_sided = True
    tpl.back_elements = [T.make_element("text", 20, 20, 300, 30, text=BACK, size=14)]
    return tpl


def _pages(path):
    return [p.extract_text() for p in PdfReader(path).pages]


def test_every_slip_including_extra_bag_slips_is_followed_by_the_back(tmp_path):
    sheet, m = _sheet(tmp_path)
    out = tmp_path / "two.pdf"
    tpl = _two_sided(T.landscape_template())
    assert generate_pdf(out, tpl, m, sheet) == 3
    pages = _pages(out)
    assert len(pages) == 8                                   # 4 slips (Ann has 2 bags) x 2 sides
    fronts, backs = pages[0::2], pages[1::2]
    assert all(BACK in b for b in backs) and not any(BACK in f for f in fronts)
    assert "Bag: 1/2" in fronts[0] and "Bag: 2/2" in fronts[1]


def test_delivery_list_is_padded_so_the_first_slip_starts_on_a_front(tmp_path):
    sheet, m = _sheet(tmp_path)
    out = tmp_path / "list.pdf"
    generate_pdf(out, _two_sided(T.default_template("D")), m, sheet, drivers={0: "Mike", 1: "Sara"})
    pages = _pages(out)
    is_list = ["Stop Customer Address" in t or "Pickups:" in t for t in pages]
    first_slip = next(i for i, t in enumerate(pages) if not is_list[i] and t.strip())
    assert sum(is_list) % 2 == 1                             # this list is an odd number of pages...
    assert not pages[first_slip - 1].strip()                 # ...so a blank page follows it
    assert first_slip % 2 == 0                               # 0-based even = a front side
    assert len(pages) % 2 == 0 and BACK in pages[first_slip + 1]


def test_one_sided_layouts_are_unchanged(tmp_path):
    sheet, m = _sheet(tmp_path)
    out = tmp_path / "one.pdf"
    generate_pdf(out, T.default_template("O"), m, sheet, drivers={0: "Mike", 1: "Sara"})
    assert not any(BACK in t for t in _pages(out))


def test_back_side_is_saved_and_previewed(tmp_path):
    tpl = _two_sided(T.default_template("Two"))
    T.save_template(tpl)
    again = T.load_template("Two")
    assert again.two_sided and again.back_elements[0]["text"] == BACK
    assert T.Template.from_json({"name": "Old"}).two_sided is False
    out = tmp_path / "p.pdf"
    render_preview_pdf(out, again, Mapping(), {})
    assert len(_pages(out)) == 2 and BACK in _pages(out)[1]


def test_fields_on_the_back_count_as_used():
    tpl = _two_sided(T.default_template("F"))
    front_only = tpl.used_field_keys()
    key = next(k for k in ("order_date", "paid", "total", "phone", "notes") if k not in front_only)
    tpl.back_elements.append(T.make_element("field", 20, 60, 200, 20, field=key))
    assert key in tpl.used_field_keys()
