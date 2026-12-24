"""Export a template to one file and import it on another Mac: layout, logos, column matches, added fonts."""

import shutil
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from packslip import fonts, storage, template as T, template_io
from packslip.mapping import Mapping, load_mapping, save_mapping

BUNDLED = Path(fonts.__file__).parent / "assets" / "fonts"


def _other_mac(tmp_path, monkeypatch, name="mac2"):
    monkeypatch.setenv("PACKSLIP_DATA_DIR", str(tmp_path / name))
    fonts.reset()


def _template_with_everything(tmp_path):
    logo = storage.assets_dir() / "my-logo.png"
    Image.new("RGB", (20, 10), "red").save(logo)
    font = tmp_path / "BrandSans-Regular.ttf"
    shutil.copy(BUNDLED / "Lato" / "Lato-Regular.ttf", font)       # stands in for a font added on this Mac
    (family,) = fonts.add_font_files([font])
    t = T.default_template("Six by Nine")
    t.two_sided = True
    t.back_elements = [T.make_element("text", 10, 10, 200, 20, text="Thanks!", font=family)]
    t.elements.append(T.make_element("logo", 10, 10, 50, 25, image="my-logo.png"))
    T.save_template(t)
    save_mapping(Mapping(columns={"customer_name": "Customer"}), "Six by Nine")
    return t, family


def test_export_then_import_on_another_mac_brings_everything(tmp_path, monkeypatch):
    t, family = _template_with_everything(tmp_path)
    out = tmp_path / "share" / "six.pbs-template"
    out.parent.mkdir()
    template_io.export_template("Six by Nine", out)
    _other_mac(tmp_path, monkeypatch)
    assert T.load_template("Six by Nine") is None
    name = template_io.import_template(out)
    got = T.load_template(name)
    assert name == "Six by Nine" and got.two_sided and got.back_elements[0]["text"] == "Thanks!"
    assert [e["type"] for e in got.elements] == [e["type"] for e in t.elements]
    logo = next(e for e in got.elements if e["type"] == "logo" and e.get("image") == "my-logo.png")
    assert (storage.assets_dir() / logo["image"]).exists()
    assert load_mapping(name).columns["customer_name"] == "Customer"
    assert fonts.available(family)


def test_a_name_already_used_is_never_overwritten(tmp_path, monkeypatch):
    _template_with_everything(tmp_path)
    out = tmp_path / "six.pbs-template"
    template_io.export_template("Six by Nine", out)
    with pytest.raises(template_io.NameTaken):
        template_io.import_template(out)                        # same Mac: the name exists
    assert template_io.import_template(out, new_name="Six by Nine (copy)") == "Six by Nine (copy)"
    assert T.load_template("Six by Nine") is not None and T.load_template("Six by Nine (copy)") is not None


def test_a_different_logo_with_the_same_file_name_is_kept_apart(tmp_path, monkeypatch):
    _template_with_everything(tmp_path)
    out = tmp_path / "six.pbs-template"
    template_io.export_template("Six by Nine", out)
    _other_mac(tmp_path, monkeypatch)
    Image.new("RGB", (20, 10), "blue").save(storage.assets_dir() / "my-logo.png")   # another logo, same name
    name = template_io.import_template(out)
    logo = [e for e in T.load_template(name).elements if e["type"] == "logo"][-1]    # the one added above
    assert logo["image"] != "my-logo.png"
    assert Image.open(storage.assets_dir() / logo["image"]).getpixel((0, 0))[0] == 255     # the red one
    assert Image.open(storage.assets_dir() / "my-logo.png").getpixel((0, 0))[2] == 255     # blue one untouched


def test_files_that_arent_templates_are_refused_plainly(tmp_path):
    bad = tmp_path / "notes.pbs-template"
    bad.write_text("hello")
    with pytest.raises(template_io.TemplateFileError, match="isn't a template file"):
        template_io.import_template(bad)
    sneaky = tmp_path / "sneaky.pbs-template"
    with zipfile.ZipFile(sneaky, "w") as z:
        z.writestr("template.json", '{"name": "Sneaky", "elements": [{"type": "logo", "image": "../../evil.png"}]}')
        z.writestr("../../evil.png", b"x")
    name = template_io.import_template(sneaky)
    assert not (tmp_path / "evil.png").exists() and not (storage.data_dir().parent / "evil.png").exists()
    assert all("/" not in (e.get("image") or "") for e in T.load_template(name).elements)
