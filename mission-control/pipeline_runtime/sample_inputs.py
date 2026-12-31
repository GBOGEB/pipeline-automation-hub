#!/usr/bin/env python3
"""Write small sample .pptx packages for the Master_Input pipeline.

The pipeline reads a deck's file name, hash and package structure, never its slides, so each sample is a
minimal package with an empty presentation. The names cover every category in PPTProcessor.extract_filename_metadata,
including the default. Same bytes on every run.
"""
import sys
import zipfile
from pathlib import Path

SAMPLES = {
    "Sample architecture.pptx": "SYSTEM_ARCHITECTURE",
    "Sample values.pptx": "VALUES_POLICY",
    "Sample status.pptx": "PROJECT_STATUS",
    "Sample naming.pptx": "STANDARDS",
    "Sample compliance.pptx": "COMPLIANCE",
    "Sample buildings.pptx": "INFRASTRUCTURE",
    "Sample recovery.pptx": "SYSTEMS",
    "Sample misc.pptx": "GENERAL",
}
PARTS = {
    "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Override PartName="/ppt/presentation.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/></Types>',
    "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="ppt/presentation.xml"/></Relationships>',
    "ppt/presentation.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    '<p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>',
}


def write(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name in SAMPLES:
        path = folder / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
            for part, text in PARTS.items():
                z.writestr(zipfile.ZipInfo(part, (1980, 1, 1, 0, 0, 0)), text)
            z.comment = name.encode()  # keeps every sample's hash distinct
        out.append(path)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: sample_inputs.py <folder>")
    print(f"{len(write(Path(sys.argv[1])))} sample decks written")
