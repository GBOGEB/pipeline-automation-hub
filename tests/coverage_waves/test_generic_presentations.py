"""Presentations in the public repository are generic twins that keep only the structure."""
import io
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("pptx")
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Emu

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import generic_presentations as gp


@pytest.fixture
def original(tmp_path):
    folder = tmp_path / "originals"
    folder.mkdir()
    deck = Presentation()
    deck.core_properties.title = "Zebrafinch plant"
    box = (Emu(100000), Emu(100000), Emu(900000), Emu(500000))
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Zebrafinch layout"
    slide.placeholders[1].text = "Pump at 73519 rpm\nMarmalade valve"
    group = slide.shapes.add_group_shape()
    pump = group.shapes.add_shape(MSO_SHAPE.OVAL, *box)
    pump.name, pump.text_frame.text = "Zebrafinch pump", "Marmalade"
    group.shapes.add_group_shape().shapes.add_textbox(*box).text_frame.text = "Zebrafinch"
    slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, *box)
    slide.shapes.add_picture(io.BytesIO(gp.placeholder_png() + b"zebrafinch"), *box)
    table = slide.shapes.add_table(2, 2, *box).table
    table.cell(0, 0).text = "Marmalade flow"
    slide.shapes.build_freeform(0, 0).add_line_segments([(900, 0), (900, 900)]).convert_to_shape()
    slide.notes_slide.notes_text_frame.text = "Do not share the zebrafinch"
    deck.slides.add_slide(deck.slide_layouts[6])
    deck.save(folder / "Plant.pptx")
    return folder


def write(original, tmp_path):
    target = tmp_path / "public"
    target.mkdir()
    assert gp.main(["--from", str(original), "--write", "--folder", str(target)]) == 0
    return target / "Plant.pptx"


def test_tracked_presentations_are_twins():
    assert gp.problems() == []


def test_structure_is_kept_and_content_is_not(original, tmp_path):
    twin = write(original, tmp_path)
    slides = gp.deck_outline(twin)
    assert slides == gp.deck_outline(original / "Plant.pptx") and len(slides) == 2
    kinds = [kind for kind, _ in slides[0][0]]
    assert kinds == ["TEXT", "TEXT", "GROUP", "LINE", "PICTURE", "TABLE", "TEXT"]
    assert slides[0][1] == [5] and slides[1] == ([], None)
    with zipfile.ZipFile(twin) as packed:
        everything = b" ".join(packed.read(name) for name in packed.namelist()).lower()
    assert not [w for w in (b"zebrafinch", b"marmalade", b"73519", b"rpm") if w in everything]


def test_the_build_is_reproducible(original, tmp_path):
    first = write(original, tmp_path).read_bytes()
    (tmp_path / "public" / "Plant.pptx").unlink()
    (tmp_path / "public").rmdir()
    assert write(original, tmp_path).read_bytes() == first


def test_a_real_deck_is_refused(original, capsys):
    assert gp.main(["--check", "--folder", str(original)]) == 1
    out = capsys.readouterr().out
    assert "not marked" in out and "not on the generic list" in out and "1 real picture(s)" in out


def test_unreadable_and_missing_decks_are_reported(tmp_path):
    assert "no presentations" in gp.problems(tmp_path)[0]
    (tmp_path / "x.pptx").write_bytes(b"PK\x03\x04")
    assert "unreadable" in gp.problems(tmp_path)[0]


def test_a_twin_with_another_structure_is_refused(original, tmp_path, monkeypatch):
    monkeypatch.setattr(gp.Builder, "draw", lambda *_: None)
    with pytest.raises(gp.TwinError):
        gp.build(original / "Plant.pptx", tmp_path / "t.pptx")


def test_originals_and_twins_may_not_share_a_folder(original):
    for extra in (["--write"], []):
        folder = str(original) if extra else str(original.parent)
        with pytest.raises(SystemExit):
            gp.main(["--from", str(original), "--folder", folder, *extra])
