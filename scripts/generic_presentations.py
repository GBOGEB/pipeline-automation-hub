"""Generic twins of the presentations in app/public/master_input.

The real slides are controlled and live in the private project repository. A twin is built from an
empty presentation, never by editing the original, so no hidden part can survive. It keeps what slide
tools need: the number of slides, the kinds and nesting of shapes, table sizes, the number of words,
which slides have notes. All words come from a fixed list. Shapes are laid out on a plain grid and
connectors join neighbours, so the original drawing cannot be recognised.

    python scripts/generic_presentations.py --check
    python scripts/generic_presentations.py --from <folder with the originals> --write

``--check`` needs no originals and runs in CI. Both need python-pptx.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import random
import re
import struct
import sys
import zipfile
import zlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.util import Emu, Pt

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "app" / "public" / "master_input"
MARKER = "GENERIC TWIN: synthetic slides, not a source document"
WORDS = [
    "amber", "angle", "apple", "arrow", "autumn", "basket", "beacon", "birch", "blanket", "border", "bottle", "branch",
    "bright", "bronze", "brush", "button", "candle", "canvas", "carpet", "castle", "cedar", "circle", "cloud", "clover",
    "copper", "corner", "cotton", "cradle", "crystal", "dahlia", "desert", "diamond", "eagle", "ember", "evening",
    "falcon", "feather", "fiddle", "flower", "forest", "garden", "gentle", "ginger", "golden", "granite", "grass",
    "harbor", "harvest", "hazel", "hollow", "honey", "ivory", "jasmine", "kettle", "ladder", "lantern", "laurel",
    "lemon", "lily", "linen", "maple", "marble", "meadow", "mellow", "mirror", "morning", "mosaic", "nectar", "olive",
    "orange", "orchard", "otter", "pebble", "pepper", "pillow", "planet", "pocket", "poppy", "purple", "quarry",
    "rabbit", "raven", "ribbon", "river", "rocket", "saffron", "scarlet", "silver", "spring", "stone", "summer",
    "teapot", "thistle", "timber", "tulip", "velvet", "violet", "walnut", "willow", "winter", "wooden", "yellow",
]
COLUMNS = 8
EPOCH = (2000, 1, 1, 0, 0, 0)


class TwinError(RuntimeError):
    """A twin does not have the shape of its original."""


def placeholder_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"\xc8" * 16 for _ in range(16))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def kind_of(shape: Any) -> str:
    """The kind a twin keeps. Anything python-pptx cannot create becomes the closest simple shape."""
    try:
        kind = shape.shape_type
    except NotImplementedError:
        return "TEXT"
    if kind == MSO_SHAPE_TYPE.GROUP:
        return "GROUP"
    if kind == MSO_SHAPE_TYPE.TABLE:
        return "TABLE"
    if kind == MSO_SHAPE_TYPE.LINE:
        return "LINE"
    if kind in (MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.LINKED_PICTURE, MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT):
        return "PICTURE"
    if kind == MSO_SHAPE_TYPE.AUTO_SHAPE:
        return "BOX"
    return "TEXT"


def word_counts(frame: Any) -> list[int]:
    return [len(re.findall(r"\w+", paragraph.text)) for paragraph in frame.paragraphs]


def outline(shapes: Any) -> list[Any]:
    """The shapes of a slide as plain data: kind, words per paragraph, nesting."""
    out = []
    for shape in shapes:
        kind = kind_of(shape)
        if kind == "GROUP":
            out.append((kind, outline(shape.shapes)))
        elif kind == "TABLE":
            out.append((kind, [[word_counts(cell.text_frame) for cell in row.cells] for row in shape.table.rows]))
        else:
            words = word_counts(shape.text_frame) if kind in ("BOX", "TEXT") and shape.has_text_frame else []
            out.append((kind, words or ([0] if kind in ("BOX", "TEXT") else [])))
    return out


def deck_outline(path: Path) -> list[tuple[list[Any], list[int] | None]]:
    deck = Presentation(str(path))
    return [(outline(slide.shapes),
             word_counts(slide.notes_slide.notes_text_frame)
             if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None else None)
            for slide in deck.slides]


class Builder:
    def __init__(self, seed: int) -> None:
        self.pick = random.Random(seed)  # nosec B311 - word choice, not security

    def fill(self, frame: Any, counts: list[int], size: int = 7) -> None:
        for i, count in enumerate(counts):
            paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            if count:
                run = paragraph.add_run()
                run.text = " ".join(self.pick.choice(WORDS) for _ in range(count))
                run.font.size = Pt(size)

    def draw(self, shapes: Any, items: list[Any], area: tuple[int, int, int, int]) -> None:
        left, top, width, height = area
        rows = max(1, -(-len(items) // COLUMNS))
        step_x, step_y = width // COLUMNS, height // rows
        for i, (kind, content) in enumerate(items):
            x, y = left + (i % COLUMNS) * step_x, top + (i // COLUMNS) * step_y
            w, h = max(1, step_x * 9 // 10), max(1, step_y * 8 // 10)
            if kind == "GROUP":
                self.draw(shapes.add_group_shape().shapes, content, (x, y, w, h))
            elif kind == "TABLE":
                table = shapes.add_table(len(content), max(len(r) for r in content), Emu(x), Emu(y), Emu(w), Emu(h)).table
                for r, row in enumerate(content):
                    for c, counts in enumerate(row):
                        self.fill(table.cell(r, c).text_frame, counts, 5)
            elif kind == "PICTURE":
                shapes.add_picture(io.BytesIO(placeholder_png()), Emu(x), Emu(y), Emu(w), Emu(h))
            elif kind == "LINE":
                shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Emu(x), Emu(y + h // 2), Emu(x + w), Emu(y + h // 2))
            else:
                shape = (shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(x), Emu(y), Emu(w), Emu(h)) if kind == "BOX"
                         else shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h)))
                shape.text_frame.word_wrap = True
                self.fill(shape.text_frame, content)


def neutral_names(xml: bytes) -> bytes:
    """Shape names carry a kind and a number only; python-pptx already writes them that way."""
    return re.sub(rb' descr="[^"]*"', b' descr=""', xml)


def build(source: Path, target: Path) -> None:
    slides = deck_outline(source)
    original = Presentation(str(source))
    twin = Presentation()
    twin.slide_width, twin.slide_height = original.slide_width, original.slide_height
    builder = Builder(int.from_bytes(hashlib.sha256(target.name.encode()).digest()[:4], "big"))
    width, height = twin.slide_width, twin.slide_height
    for items, notes in slides:
        slide = twin.slides.add_slide(twin.slide_layouts[6])
        builder.draw(slide.shapes, items, (width // 40, height // 40, width * 38 // 40, height * 38 // 40))
        if notes is not None:
            builder.fill(slide.notes_slide.notes_text_frame, notes, 10)
    props = twin.core_properties
    props.author = props.last_modified_by = "generic twin"
    props.title = MARKER
    props.created = props.modified = datetime(*EPOCH)
    buffer = io.BytesIO()
    twin.save(buffer)
    with zipfile.ZipFile(buffer) as packed, zipfile.ZipFile(target, "w") as out:
        for name in sorted(packed.namelist()):
            info = zipfile.ZipInfo(name, EPOCH)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o600 << 16
            data = packed.read(name)
            out.writestr(info, neutral_names(data) if name.startswith("ppt/slides/slide") else data, compresslevel=9)
    if deck_outline(target) != slides:
        raise TwinError(f"{target.name}: the twin has a different structure")


def texts(path: Path) -> Iterator[str]:
    """Every text a reader or a tool could find on a slide or in its notes."""
    with zipfile.ZipFile(path) as packed:
        for name in packed.namelist():
            if re.match(r"ppt/(slides|notesSlides)/[^/]+\.xml$", name):
                yield from re.findall(r"<a:t>([^<]*)</a:t>", packed.read(name).decode("utf-8"))


def problems(folder: Path = FOLDER) -> list[str]:
    out = []
    files = sorted(folder.glob("*.pptx"))
    if not files:
        return [f"{folder}: no presentations"]
    for path in files:
        try:
            title = Presentation(str(path)).core_properties.title
        except Exception as exc:  # noqa: BLE001 - an unreadable file is a finding, not a crash
            out.append(f"{path.name}: unreadable ({type(exc).__name__})")
            continue
        foreign = {w for t in texts(path) for w in re.findall(r"\w+", t.lower())} - set(WORDS)
        with zipfile.ZipFile(path) as packed:
            names = packed.namelist()
            media = [n for n in names if "/media/" in n and packed.read(n) != placeholder_png()]
        extra = [n for n in names if re.search(r"customXml|embeddings|comments|docProps/custom", n)]
        if title != MARKER:
            out.append(f"{path.name}: not marked as a generic twin; real slides belong in the private repository")
        if foreign:
            out.append(f"{path.name}: {len(foreign)} word(s) not on the generic list")
        if media or extra:
            out.append(f"{path.name}: {len(media)} real picture(s) and {len(extra)} hidden part(s)")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="check the tracked twins; needs no originals")
    parser.add_argument("--from", dest="originals", type=Path, help="folder with the originals")
    parser.add_argument("--write", action="store_true", help="replace the tracked twins")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    args = parser.parse_args(argv)
    if args.originals:
        if args.originals.resolve() == args.folder.resolve():
            parser.error("the originals must be in another folder")
        if not args.write:
            parser.error("--from needs --write")
        sources = sorted(args.originals.glob("*.pptx"))
        for source in sources:
            build(source, args.folder / source.name)
        print(f"GENERIC_PRESENTATIONS=WRITTEN count={len(sources)}")
    found = problems(args.folder)
    print("\n".join(found) or "GENERIC_PRESENTATIONS_CHECK=PASS")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
