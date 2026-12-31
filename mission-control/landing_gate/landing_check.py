"""Landing-page gate for GBOGEB root READMEs (shared skeleton R2).

Moves the structure guard piloted in GEMINI (``tests/test_readme_landing.py``,
``docs/landing/LANDING_SKELETON.md``) into the Hub so every repository runs one
copy, and adds a snapshot freshness reading.

Checks, all on the README text:

* the fixed part order: ``## At a glance`` then ``## 1.`` .. ``## 9.``, each once;
* the seven "At a glance" card slots, each with a value;
* one snapshot SHA on the default branch (``<branch>@<sha>``) and its date;
* every relative link resolves and every in-page anchor exists.

Freshness is not computed here: the parsed snapshot date is handed to the owner
module ``mission-control/federation-atlas/source_freshness.py`` (AGENTS.md L4).
Stdlib only; Python >= 3.9. Advisory for engineering content: a PASS proves the
page's shape and link integrity, never that its statements are true.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Optional
from urllib.parse import unquote

SCHEMA = "hub.landing_gate.check.v1"
SKELETON_REF = "GBOGEB/GEMINI:docs/landing/LANDING_SKELETON.md"
PARTS = ["At a glance"] + [f"{n}. " for n in range(1, 10)]
SLOTS = [
    "Domain",
    "EPICs carried here",
    "Owner and decision authority",
    "Role in the federation",
    "Owns",
    "Does not own",
    "Status snapshot",
]
DEFAULT_TTL_DAYS = 30

_LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_REFERENCE_DEF = re.compile(
    r"^ {0,3}\[([^\[\]\n]+)\]:[ \t]*(?:\n[ \t]*)?"
    r"(?:<([^>\n]*)>|([^\s<>]+))"
    r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^)\n]*\)))?[ \t]*$""",
    re.MULTILINE,
)
_REFERENCE_USE = re.compile(r"(?<!\\)\[([^\[\]\n]+)\](?:\[([^\[\]\n]*)\])?")
_CODE_SPAN = re.compile(r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)", re.DOTALL)
_INLINE_MARKUP = re.compile(r"(?<!\\)\[[^\[\]\n]*\]\([^)\n]*\)")
_HEADING = re.compile(r"^(#{1,6}) (.+?)\s*#*\s*$")
_EXPLICIT_ID = re.compile(r"""<a\s+(?:name|id)=["']([^"']+)["']""")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_SNAP = re.compile(r"(?<![\w/.-])([A-Za-z0-9][\w./-]*)@([0-9a-f]{7,40})\b")
_READ_ON = re.compile(r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{4}-\d{2}-\d{2})\b")

_FRESHNESS_PATH = Path(__file__).resolve().parents[1] / "federation-atlas" / "source_freshness.py"


def _load_freshness():
    spec = importlib.util.spec_from_file_location("hub_source_freshness", _FRESHNESS_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - layout guard
        raise ImportError(f"cannot load {_FRESHNESS_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def prose(text: str) -> str:
    """Text with fenced code blocks removed (Mermaid labels are not links)."""
    out, fence = [], None
    for line in text.splitlines():
        stripped = line.lstrip()
        marker = stripped[:3]
        if fence is None and marker in ("```", "~~~"):
            fence = marker
            continue
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            continue
        out.append(line)
    return "\n".join(out)


def github_slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, drop punctuation, spaces to hyphens."""
    text = re.sub(r"<[^>]+>", "", heading)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(text: str) -> set:
    found, seen = set(), {}
    for line in prose(text).splitlines():
        m = _HEADING.match(line)
        if not m:
            continue
        base = github_slug(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        found.add(base if n == 0 else f"{base}-{n}")
    found |= set(_EXPLICIT_ID.findall(text))
    return found


def h2(text: str) -> list:
    return [line[3:].strip() for line in prose(text).splitlines() if line.startswith("## ")]


def _card_rows(text: str) -> list:
    """Only slot rows inside the At a glance section (fenced code excluded)."""
    rows, inside = [], False
    for line in prose(text).splitlines():
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) <= 2:
            if inside:
                break
            if heading.group(1) == "##" and heading.group(2).startswith("At a glance"):
                inside = True
            continue
        if not inside:
            continue
        m = re.match(r"^\|\s*\*\*(.+?)\*\*\s*\|\s*(.*?)\s*\|\s*$", line)
        if m:
            rows.append((m.group(1), m.group(2)))
    return rows


def card(text: str) -> dict:
    """Card slot -> first value; check() refuses duplicate required slots."""
    rows = {}
    for slot, value in _card_rows(text):
        rows.setdefault(slot, value)
    return rows


def _parse_day(value: str) -> Optional[str]:
    for fmt in ("%d %B %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def snapshot(text: str, default_branch: Optional[str] = None) -> dict:
    """Parse the Status snapshot slot and every ``<branch>@<sha>`` in prose.

    Only references on the default branch count towards the single-SHA rule; a
    page may cite other repositories' ``main@...`` heads in prose.
    """
    slot = card(text).get("Status snapshot", "")
    slot_refs = _SNAP.findall(slot)
    branch = default_branch or (slot_refs[0][0] if slot_refs else None)
    refs = [(b, s) for b, s in _SNAP.findall(prose(text)) if branch and b == branch]
    shas = sorted({s for _, s in refs})
    # a short SHA and its long form are one snapshot
    distinct = [s for s in shas if not any(o != s and o.startswith(s) for o in shas)]
    read = None
    for m in _READ_ON.finditer(slot):
        if _parse_day(m.group(1)):
            read = m
            break
    return {
        "branch": branch,
        "slot_sha": slot_refs[0][1] if slot_refs and slot_refs[0][0] == branch else None,
        "shas": distinct,
        "read_on": _parse_day(read.group(1)) if read else None,
    }


def _is_external(target: str) -> bool:
    return bool(_SCHEME.match(target)) or target.startswith("//")


def links(text: str) -> Iterable[str]:
    """Inline plus used full, collapsed and shortcut reference destinations.

    Definitions are document-wide; labels are case/whitespace insensitive and
    the first definition wins. Bare undefined brackets are prose, not links.
    This remains a bounded README checker rather than a CommonMark renderer.
    """
    body = prose(text)
    inline = _LINK.findall(body)
    definitions = {}

    def label(value: str) -> str:
        return " ".join(value.split()).casefold()

    def capture(match) -> str:
        target = match.group(2) if match.group(2) is not None else match.group(3)
        definitions.setdefault(label(match.group(1)), target)
        return ""

    # Remove definitions, inline code and inline links from reference uses.
    # Capture before matching uses so forward references work.
    uses = _REFERENCE_DEF.sub(capture, body)
    uses = _INLINE_MARKUP.sub("", _CODE_SPAN.sub("", uses))
    for match in _REFERENCE_USE.finditer(uses):
        key = label(match.group(2) or match.group(1))
        if key in definitions:
            inline.append(definitions[key])
    return inline


def _norm(path: str, base: str = "") -> Optional[str]:
    """Repo-relative POSIX path, or None when it climbs out of the repository."""
    parts = []
    for piece in PurePosixPath(base, unquote(path)).parts:
        if piece in ("", "."):
            continue
        if piece == "..":
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(piece)
    return "/".join(parts)


def tree_exists(paths: Iterable[str]) -> Callable[[str], bool]:
    """exists() over a git tree listing (files; directories are derived)."""
    files = set(paths)
    dirs = {""}
    for p in files:
        parent = PurePosixPath(p).parent
        while str(parent) not in ("", "."):
            dirs.add(str(parent))
            parent = parent.parent
    return lambda rel: rel.rstrip("/") in files or rel.rstrip("/") in dirs


def fs_exists(root: Path) -> Callable[[str], bool]:
    return lambda rel: (root / rel).exists()


def adopted(text: str) -> bool:
    heads = h2(text)
    return any(h.startswith("At a glance") for h in heads) and sum(
        1 for p in PARTS[1:] if any(h.startswith(p) for h in heads)) >= 3


def check(text: str, exists: Callable[[str], bool], default_branch: Optional[str] = None) -> dict:
    errors = []
    heads = h2(text)
    positions = []
    for part in PARTS:
        hits = [i for i, h in enumerate(heads) if h.startswith(part)]
        if len(hits) != 1:
            errors.append({"rule": "PART", "detail": f"'## {part}' found {len(hits)} times"})
        else:
            positions.append(hits[0])
    if positions != sorted(positions):
        errors.append({"rule": "PART_ORDER", "detail": "parts out of order"})

    slots = card(text)
    slot_names = [name for name, _ in _card_rows(text)]
    for slot in SLOTS:
        if slot_names.count(slot) > 1:
            errors.append({"rule": "SLOT", "detail": f"card slot '{slot}' appears more than once"})
        value = slots.get(slot, "")
        if not value or value in ("-", "—", "TBD", "TODO"):
            errors.append({"rule": "SLOT", "detail": f"card slot '{slot}' missing or empty"})
        elif "{{" in value:
            errors.append({"rule": "SLOT", "detail": f"card slot '{slot}' has an unfilled placeholder"})

    snap = snapshot(text, default_branch)
    if not snap["slot_sha"]:
        errors.append({"rule": "SNAPSHOT", "detail": f"Status snapshot has no '{snap['branch'] or '<default branch>'}@<sha>'"})
    if len(snap["shas"]) > 1:
        errors.append({"rule": "SNAPSHOT", "detail": f"more than one {snap['branch']} snapshot SHA: {snap['shas']}"})
    if not snap["read_on"]:
        errors.append({"rule": "SNAPSHOT", "detail": "Status snapshot has no parseable date ('15 November 2026' or '2026-11-15')"})

    ids = anchors(text)
    for target in links(text):
        if _is_external(target):
            continue
        path, _, frag = target.partition("#")
        if not path:
            if frag and frag not in ids:
                errors.append({"rule": "ANCHOR", "detail": f"#{frag}"})
            continue
        rel = _norm(path)
        if rel is None:
            errors.append({"rule": "LINK", "detail": f"{path} climbs out of the repository"})
        elif not exists(rel):
            errors.append({"rule": "LINK", "detail": f"{path} does not exist"})
    return {"schema": SCHEMA, "skeleton": SKELETON_REF, "adopted": adopted(text),
            "pass": not errors, "errors": errors, "snapshot": snap}


def freshness(snap: dict, observed_on: Optional[str], ttl_days: int = DEFAULT_TTL_DAYS) -> dict:
    """Snapshot age via the owner module; UNKNOWN without an explicit observation day."""
    rows = _load_freshness().annotate(
        [{"name": "landing_snapshot", "as_of": snap.get("read_on"), "as_of_basis": "snapshot_at"}],
        observed_on=observed_on, ttl_days=ttl_days)
    return rows["sources"][0]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("root", nargs="?", default=".", help="repository root holding README.md")
    ap.add_argument("--default-branch", default=None, help="snapshot branch (default: read from the slot)")
    ap.add_argument("--observed-on", default=None, help="YYYY-MM-DD; enables the freshness reading")
    ap.add_argument("--ttl-days", type=int, default=DEFAULT_TTL_DAYS)
    ap.add_argument("--strict-freshness", action="store_true", help="exit 2 when the snapshot is not FRESH")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    readme = root / "README.md"
    if not readme.is_file():
        print(f"FAIL {root}: no README.md", file=sys.stderr)
        return 1
    text = readme.read_text(encoding="utf-8")
    result = check(text, fs_exists(root), args.default_branch)
    result["freshness"] = freshness(result["snapshot"], args.observed_on, args.ttl_days)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        state = "PASS" if result["pass"] else "FAIL"
        snap = result["snapshot"]
        print(f"{state} structure ({len(result['errors'])} errors); snapshot "
              f"{snap['branch']}@{(snap['slot_sha'] or '?')[:7]} read {snap['read_on'] or '?'}; "
              f"freshness {result['freshness']['state']}")
        for err in result["errors"]:
            print(f"  {err['rule']}: {err['detail']}")
    if not result["pass"]:
        return 1
    if args.strict_freshness and result["freshness"]["state"] != "FRESH":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
