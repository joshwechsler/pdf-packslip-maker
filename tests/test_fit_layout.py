"""Changing the page size rescales the layout; "Fit everything onto the page" pulls stray items back."""

from packslip import template as T


def _boxes(els):
    return [(round(e["x"], 1), round(e["y"], 1), round(e["w"], 1), round(e["h"], 1)) for e in els]


def test_page_size_change_rescales_both_sides_and_keeps_text_size():
    t = T.default_template("A")                                   # Letter: 612 x 792
    t.two_sided = True
    t.back_elements = [T.make_element("text", 306, 396, 306, 396, text="Back", size=14)]
    sizes = [e.get("size") for e in t.elements]
    T.resize_page(t, "6 × 9 in")                                  # 432 x 648
    assert t.page == "6 × 9 in"
    pw, ph = t.page_size
    for e in t.elements + t.back_elements:
        assert e["x"] >= 0 and e["y"] >= 0 and e["x"] + e["w"] <= pw + 0.5 and e["y"] + e["h"] <= ph + 0.5
    assert _boxes(t.back_elements) == [(216.0, 324.0, 216.0, 324.0)]   # same spot, proportionally
    assert [e.get("size") for e in t.elements] == sizes


def test_landscape_page_rescales_the_same_way():
    t = T.landscape_template("L")                                 # landscape Letter, laid out for it
    assert T.off_page(t) == []
    T.resize_page(t, "6 × 9 in")
    pw, ph = t.page_size
    assert (pw, ph) == (648.0, 432.0)
    assert all(e["x"] + e["w"] <= pw + 0.5 and e["y"] + e["h"] <= ph + 0.5 for e in t.elements)


def test_fit_onto_page_pulls_stray_items_back_and_keeps_the_arrangement():
    t = T.Template(name="F", page="6 × 9 in")                     # 432 x 648
    inside = T.make_element("text", 36, 36, 100, 20)
    stray = T.make_element("text", 500, 300, 200, 20)            # hanging off the right edge (to 700)
    t.elements = [inside, stray]
    assert T.off_page(t) == [stray["id"]]
    moved = T.fit_onto_page(t)
    assert moved and T.off_page(t) == []
    assert stray["x"] + stray["w"] <= 432.5 and inside["x"] < stray["x"]       # still left of it
    assert abs(inside["y"] - 36) < 0.01 and abs(inside["h"] - 20) < 0.01     # nothing off vertically: y untouched


def test_fit_onto_page_does_nothing_when_everything_is_on_the_page():
    t = T.default_template("N")
    before = _boxes(t.elements)
    assert T.fit_onto_page(t) is False and _boxes(t.elements) == before
