"""Session census: the archive wireframe of every Claude Code desktop session. Read-only.

    python -I tools/threads/session_census.py --sessions-dir SESSIONS --pulse PULSE --out OUT \
        [--projects PROJECTS] [--memory MEMORY ...] [--notes NOTES] [--git-root DIR ...] \
        [--git-home-re RX ...] [--task-title TITLE ...]

SESSIONS is the desktop app's per-session JSON folder (`claude-code-sessions/<account>/<org>`),
which also holds sessions past the 200-row `list_sessions` cap. PROJECTS is the transcript root
(default `~/.claude/projects`), PULSE the handover folder searched for rescues, maps and mining
cards, MEMORY the memory folder(s) searched for index entries, NOTES the side-session notes root
(default `%APPDATA%/Claude/side-session-notes`). A `--git-root` folder holds git clones or
worktrees: a file there that is gone now was most likely committed; `--git-home-re` does the
same with a regex on the backslash path. `--task-title` marks a title
as a scheduled-task run when its session JSON carries no `scheduledTaskId`.

Reads the app's per-session JSON (title, archive state, parent, PRs, wrap-up) and each
session's transcript JSONL(s), and writes, for every session:

  SESSION_CENSUS.json   one record per session (machine-readable, for data and method mining)
  ARCHIVE_WIREFRAME.md  human tree: reserved-number families first, then parents with children,
                        each with state, capture verdict, risk flags and its wake line
  REENTRY_CARDS.md      one re-entry card per archived thread: keywords, wake triggers, outcome

All three hold session titles and transcript excerpts: keep OUT local and private and never
commit it (README "Rules").

Capture verdict for a thread (how losslessly it is recorded outside its transcript):
  CAPTURED  every output it wrote still exists or was rescued, and a PR, a rescue or an index
            entry records the outcome
  PARTIAL   recorded somewhere, but some outputs or pasted inputs exist only in the transcript
  AT_RISK   outputs or pasted inputs exist only in the transcript and nothing records the
            outcome (no merged PR, no rescue, no index or map entry)
  TASK_RUN  a scheduled-task run (pulse refresh, wake check): its output is the task's own record

Nothing is unarchived, sent, or changed.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import ntpath
import os
import re
import shlex
import sys
from pathlib import Path

# Titles of scheduled-task runs whose session JSON lacks a scheduledTaskId (--task-title adds more).
TASK_TITLES = frozenset({"Parked intents: daily wake check"})

# Reserved-number families. A number, once given to a use case, keeps it: a renamed or
# re-ordered thread keeps its number, and a new use case takes the next free number.
FAMILIES = [
    ("GROUP", re.compile(r"^(?P<n>[0-9]) · ")),
    ("M", re.compile(r"^M(?P<n>\d+)\b")),
    ("C", re.compile(r"^C(?P<n>\d+) [a-z]+ane\b")),
    ("L", re.compile(r"^L(?P<n>\d(?:\+L\d)?(?:-R\d|-fix)?)\b")),
    ("LANE", re.compile(r"^Lane (?P<n>[A-Z]\w*(?:-main)?)\b")),
    ("U", re.compile(r"^\[?U(?P<n>\d+)\b")),
    ("W", re.compile(r"\bW(?P<n>\d{3}[a-z]?)\b")),
    ("S", re.compile(r"^S(?P<n>\d F\d)\b")),
    ("K", re.compile(r"^K(?P<n>\d+)\b|K-series")),
    ("GM", re.compile(r"^GM-(?P<n>[IVX]+(?:-[A-Z])?)")),
    ("J", re.compile(r"\bJ(?P<n>\d{2})\b")),
    ("MR", re.compile(r"^MR (?P<n>[A-Z0-9]+)\b")),
    ("G", re.compile(r"\(G-(?P<n>[A-Z]+)\)")),
    ("P", re.compile(r"^P(?P<n>\d[a-z]?)\b")),
    ("NEXT", re.compile(r"^Next wave: (?P<n>.+)$")),
]

OUT_EXT = r"xlsx|xlsm|xls|pptx|docx|pdf|html?|svg|png|csv|zip|mmd|ipynb"
PATH_RE = re.compile(
    r"(?<![A-Za-z0-9/:\\])(?:[A-Za-z]:(?:\\{1,4}|/)|/[a-z]/|\\\\)(?!/)[^\s\"<>|*?\r\n`]*?\.(?:" + OUT_EXT + r")(?=$|[\s\"<>|*?\r\n`]|'(?=$|\s|[.,;:)\]}](?=$|\s))|[.,;:)\]}](?=$|\s))", re.I
)
def quoted_path_re(quote: str) -> re.Pattern[str]:
    """Accept the other quote style inside a quoted Windows/Unix path."""
    body = (
        r"(?P<path>(?:[A-Za-z]:(?:\\{1,4}|/)|/[a-z]/|\\\\)(?!/)[^"
        + re.escape(quote)
        + r"<>|*?\r\n" + "\x60"
        + r"]*?\.(?:" + OUT_EXT + r"))"
    )
    return re.compile(re.escape(quote) + body + re.escape(quote), re.I)


QUOTED_PATH_RES = tuple(quoted_path_re(q) for q in ('"', "'"))


def output_paths(text: str) -> set[str]:
    """Find deliverables, including Windows paths with spaces inside matching quotes."""
    paths = set(PATH_RE.findall(text))
    for quoted_re in QUOTED_PATH_RES:
        paths.update(m.group("path") for m in quoted_re.finditer(text))
    return paths


# A tool-result line that reports creating a file; other result lines are listings of inputs.
CREATED_RE = re.compile(r"\b(?:saved|wrote|written|created|exported|generated|rendered)\b", re.I)
# User sentences that ask for a file to be produced, versus ones that point at a source to read.
MAKE_INTENT_RE = re.compile(r"\b(?:build|create|make|write|save|export|generate|render|produce|draft|deliver)\b", re.I)
READ_INTENT_RE = re.compile(r"\b(?:read|review|summari[sz]e|open|analy[sz]e|from|based on|look at)\b", re.I)
# Assistant plans and read narration are not evidence of a produced file.
COMPLETED_OUTPUT_RE = re.compile(
    r"\b(?:saved|wrote|written|created|exported|generated|rendered|produced|delivered|built)\b"
    r"|(?:^|\s)(?:outputs?|deliverables?|files? (?:created|saved))\s*:", re.I)
NOT_COMPLETED_RE = re.compile(r"\b(?:will|would|could|should|plan(?:ned)?|intend|failed|unable|not|never)\b", re.I)


def assistant_output_paths(text: str) -> set[str]:
    paths = set()
    split = (r"(?<=[.!?;])\s+|\n+|\s+and\s+(?=(?:I\s+)?"
             r"(?:saved|wrote|created|exported|generated|rendered|produced|delivered|built)\b)")
    for clause in re.split(split, text, flags=re.I):
        match = COMPLETED_OUTPUT_RE.search(clause)
        if not match or NOT_COMPLETED_RE.search(clause):
            continue
        # A completion clause can still name source files after 'from' or 'based on'.
        # Only the produced part is evidence; do not promote earlier read narration.
        prefix, suffix = clause[:match.start()], clause[match.end():]
        if READ_INTENT_RE.search(prefix):
            continue
        source = READ_INTENT_RE.search(suffix)
        if source:
            suffix = suffix[:source.start()]
        paths.update(output_paths(prefix + " " + suffix))
    return paths


# Shell commands that only read or list files; their path arguments are inputs.
READONLY_CMD_RE = re.compile(
    r"^\s*(?:ls|dir|cat|type|head|tail|less|more|stat|wc|file|find|grep|rg|test|Test-Path|Get-ChildItem|gci"
    r"|Get-Content|gc|Get-Item|gi|Select-String|sls|Resolve-Path)(?:\s|$)", re.I)

def shell_output_paths(command: str) -> set[str]:
    """Collect redirection targets and outputs from non-read-only command segments.

    Preserve Windows path separators and matching quotes; don't treat read-only
    operands or quoted operator characters as output destinations.
    """
    lexer = shlex.shlex(command, posix=False, punctuation_chars=";&|>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        # Malformed quoting is not reliable evidence of a write.
        return set()
    outputs = set()
    segment = []
    def finish():
        text = " ".join(segment)
        if text and not READONLY_CMD_RE.match(text):
            verb = segment[0].lower()
            if verb in ("cp", "mv"):
                # SOURCE operands are never produced files. With target-directory
                # mode the final operand is a source; don't infer filenames from
                # the directory or filesystem state.
                args = segment[1:]
                flags = args[:args.index("--")] if "--" in args else args
                target_directory = any(
                    arg == "-t" or arg.startswith("--target-directory")
                    or (arg.startswith("-") and not arg.startswith("--") and "t" in arg[1:])
                    for arg in flags)
                if len(args) >= 2 and not target_directory and not args[-1].startswith("-"):
                    outputs.update(output_paths(args[-1]))
            else:
                outputs.update(output_paths(text))
        segment.clear()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in (">", ">>"):
            if i + 1 < len(tokens):
                outputs.update(output_paths(tokens[i + 1]))
                i += 1
        elif token in (">&", ">>&"):
            # Numeric file-descriptor duplication (e.g. 2>&1) is not a file.
            if i + 1 < len(tokens):
                i += 1
        elif token and all(ch in ";&|\n" for ch in token):
            finish()
        else:
            segment.append(token)
        i += 1
    finish()
    return outputs


# Placeholders, temp caches and pasted-image caches are never deliverables.
SKIP_RE = re.compile(
    r"\\path\\to\\|\\\.\.\.\\|[<{]|\\Temp\\tmp|\\Temp\\claude\\[^\\]+\\[^\\]+\\images\\", re.I
)
# App-made worktrees are always git homes; --git-root adds the user's clone and worktree folders.
# A file there that is gone now was most likely committed (check the PR) rather than lost.
GIT_HOME_RE = re.compile(r"\\\.claude\\worktrees\\", re.I)


def under(path: str, roots) -> bool:
    """True when the normalised `path` lies inside one of `roots`: a normalised folder (str) or
    a compiled regex searched against the path."""
    # Resolve Windows dot segments before containment; UNC shares are absolute.
    # A lexical prefix alone would admit \\server\\share\\repo\\..\\secret.
    canonical = ntpath.normcase(ntpath.normpath(path))
    for r in roots:
        if isinstance(r, str):
            root = ntpath.normcase(ntpath.normpath(r))
            if canonical.startswith(root.rstrip("\\") + "\\"):
                return True
        elif r.search(path):
            return True
    return False


def where(path: str, git_roots: tuple = ()) -> str:
    """Where a referenced file lived: skip, temp, scratchpad, scratch-ws, git-home, user-docs, other.

    `git_roots` holds normalised (norm()) folders, or compiled regexes, for git clones or worktrees.
    """
    if SKIP_RE.search(path):
        return "skip"
    pl = path.lower()
    if "\\appdata\\local\\temp\\" in pl:
        return "scratchpad" if "\\scratchpad\\" in pl else "temp"
    if "scratch-workspaces" in pl:
        return "scratch-ws"
    if GIT_HOME_RE.search(path) or under(path, git_roots):
        return "git-home"
    if any(k in pl for k in ("onedrive", "\\documents\\", "\\downloads\\", "\\desktop\\")):
        return "user-docs"
    return "other"


ARTIFACT_RE = re.compile(r"https://claude\.ai/(?:code/)?artifact/[A-Za-z0-9-]+")
PR_RE = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
LOCAL_RE = re.compile(r"local_([0-9a-f]{8})")
PASTE_RE = re.compile(r"<pasted_content[^>]*>(.*?)</pasted_content", re.S)
FOLDBACK_RE = re.compile(r"Method fold-back", re.I)


def ts(ms):
    if not ms:
        return "?"
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def family(title: str):
    for name, rx in FAMILIES:
        m = rx.search(title or "")
        if m:
            n = m.groupdict().get("n") or ""
            return name, f"{name}{n}" if name not in ("LANE", "NEXT", "GROUP") else f"{name}:{n}"
    return None, None


def norm(p: str) -> str:
    p = p.strip().rstrip(".,;:)]}")
    if re.match(r"^/[a-z]/", p):
        p = p[1].upper() + ":" + p[2:]
    p = p.replace("/", "\\")
    if p.startswith("\\\\"):
        # Preserve the two leading separators of an absolute UNC share.
        return "\\\\" + re.sub(r"\\{2,}", lambda _m: "\\", p[2:])
    return re.sub(r"\\{2,}", lambda _m: "\\", p)


_git_cache: dict[str, bool] = {}


def in_git(path: str) -> bool:
    d = os.path.dirname(path)
    seen = []
    while d and d not in _git_cache:
        seen.append(d)
        if os.path.isdir(os.path.join(d, ".git")) or os.path.isfile(os.path.join(d, ".git")):
            _git_cache[d] = True
            break
        nd = os.path.dirname(d)
        if nd == d:
            _git_cache[d] = False
            break
        d = nd
    val = _git_cache.get(d, False)
    for s in seen:
        _git_cache[s] = val
    return val


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for p in content or []:
        if isinstance(p, dict):
            if p.get("type") == "text":
                out.append(p.get("text", ""))
            elif p.get("type") == "tool_result":
                c = p.get("content")
                out.append(text_of(c)[:20000] if not isinstance(c, str) else c[:20000])
    return "\n".join(out)


def failed_tool_ids(paths: list[str]) -> set[str]:
    """Find explicit tool-result errors before recording any matching call evidence."""
    failed = set()
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(o, dict) or o.get("type") != "user":
                    continue
                c = (o.get("message") or {}).get("content")
                if isinstance(c, list):
                    for part in c:
                        if (isinstance(part, dict) and part.get("type") == "tool_result"
                                and part.get("is_error") is True
                                and isinstance(part.get("tool_use_id"), str)):
                            failed.add(part["tool_use_id"])
    return failed


def scan_transcript(paths: list[str]) -> dict:
    r = dict(bytes=0, user_turns=0, first_intent="", last_user="", last_outcome="",
             writes={}, edits=set(), outputs=set(), artifacts=set(), prs=set(),
             pasted=0, pasted_bytes=0, foldback=False, mentions=set(), compactions=0)
    failed = failed_tool_ids(paths)
    for path in paths:
        r["bytes"] += os.path.getsize(path)
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                t = o.get("type")
                msg = o.get("message") or {}
                c = msg.get("content")
                if t == "user":
                    is_tool = isinstance(c, list) and any(
                        isinstance(p, dict) and p.get("type") == "tool_result" for p in c)
                    txt = text_of(c)
                    if is_tool:
                        # A tool's listing names input/source paths, not produced files. Only a line
                        # that reports creating a file (e.g. "Saved D:\x.pdf") counts as an output,
                        # which keeps runtime-chosen output names a command reports.
                        for part in c:
                            if (not isinstance(part, dict) or part.get("type") != "tool_result"
                                    or part.get("is_error") is True
                                    or (isinstance(part.get("tool_use_id"), str)
                                        and part["tool_use_id"] in failed)):
                                continue
                            for ln in text_of(part.get("content")).splitlines():
                                if CREATED_RE.search(ln):
                                    for m in output_paths(ln):
                                        r["outputs"].add(norm(m))
                        continue
                    if "This session is being continued from a previous conversation" in txt:
                        r["compactions"] += 1
                        continue
                    clean = re.sub(r"<system-reminder>.*?</system-reminder>", "", txt, flags=re.S).strip()
                    if not clean or clean.startswith((
                            "Another Claude session", "<task-notification", "Base directory for this skill",
                            "<side-sessions-event", "<ci-monitor", "<cross-session")):
                        continue
                    r["user_turns"] += 1
                    if not r["first_intent"]:
                        r["first_intent"] = clean[:600]
                    r["last_user"] = clean[:400]
                    for pc in PASTE_RE.findall(clean):
                        r["pasted"] += 1
                        r["pasted_bytes"] += len(pc.encode("utf-8"))
                    # A path the user names is an input (a source to read) unless that sentence asks
                    # for it to be produced ("build the deck at D:/x.pptx").
                    for sent in re.split(r"(?<=[.!?\n])\s+", clean):
                        if MAKE_INTENT_RE.search(sent) and not READ_INTENT_RE.search(sent):
                            for m in output_paths(sent):
                                r["outputs"].add(norm(m))
                elif t == "assistant":
                    parts = ([{"type": "text", "text": c}] if isinstance(c, str)
                             else c if isinstance(c, list) else [])
                    for p in parts:
                        if not isinstance(p, dict):
                            continue
                        if p.get("type") == "text":
                            tx = p.get("text", "")
                            if tx.strip():
                                r["last_outcome"] = tx[:900]
                            if FOLDBACK_RE.search(tx):
                                r["foldback"] = True
                            for m in assistant_output_paths(tx):
                                r["outputs"].add(norm(m))
                            r["artifacts"].update(ARTIFACT_RE.findall(tx))
                            r["prs"].update(f"{a}#{b}" for a, b in PR_RE.findall(tx))
                            r["mentions"].update(LOCAL_RE.findall(tx))
                        elif p.get("type") == "tool_use":
                            if isinstance(p.get("id"), str) and p["id"] in failed:
                                continue
                            inp = p.get("input") or {}
                            name = p.get("name", "")
                            # Structured write tools declare their destination separately
                            # from source references in content/replacement strings.
                            fp = inp.get("file_path")
                            if name == "NotebookEdit":
                                fp = inp.get("notebook_path") or fp
                            if not isinstance(fp, str):
                                fp = None
                            if name == "Write" and fp:
                                r["writes"][norm(fp)] = len(inp.get("content") or "")
                            elif name in ("Edit", "NotebookEdit") and fp:
                                r["edits"].add(norm(fp))
                            blob = json.dumps(inp, ensure_ascii=False)[:20000]
                            # A Read/Grep/Glob argument references input, not a created output.
                            # Shell-like tools can write a runtime-selected path in their command.
                            # A read-only shell command (ls, dir, cat, Get-ChildItem, ...) only lists inputs.
                            if name in ("Bash", "Shell", "PowerShell"):
                                r["outputs"].update(norm(m) for m in shell_output_paths(str(inp.get("command") or "")))
                            elif name in ("Write", "Edit", "NotebookEdit") and fp:
                                # Quote only the destination, preserving paths containing
                                # spaces without searching the input payload for outputs.
                                for m in output_paths(json.dumps(fp, ensure_ascii=False)):
                                    r["outputs"].add(norm(m))
                            r["artifacts"].update(ARTIFACT_RE.findall(blob))
    return r


GENERATED = frozenset({"session_census.json", "archive_wireframe.md", "reentry_cards.md"})


def mention_index(roots: list[Path], skip: Path | None = None) -> dict[str, set[str]]:
    """id8 -> set of files (under _pulse / memory) that name it.

    The census's own outputs (the `skip` folder and the GENERATED file names) are left out, so a
    rerun with --out inside --pulse does not count the previous census as a record of each thread."""
    idx: dict[str, set[str]] = collections.defaultdict(set)
    skip_n = os.path.normcase(os.path.abspath(skip)) if skip else None
    for root in roots:
        if not root.exists():
            continue
        for dp, dns, fns in os.walk(root):
            if skip_n:
                dns[:] = [x for x in dns if os.path.normcase(os.path.abspath(os.path.join(dp, x))) != skip_n]
                if os.path.normcase(os.path.abspath(dp)) == skip_n:
                    continue
            for fn in fns:
                if fn.lower() in GENERATED:
                    continue
                fpth = os.path.join(dp, fn)
                for m in LOCAL_RE.findall(fpth):
                    idx[m].add(fpth)
                if not fn.lower().endswith((".md", ".json", ".txt", ".csv", ".yaml", ".yml")):
                    continue
                try:
                    if os.path.getsize(fpth) > 4_000_000:
                        continue
                    with open(fpth, encoding="utf-8", errors="replace") as fh:
                        data = fh.read()
                except OSError:
                    continue
                for m in set(LOCAL_RE.findall(data)):
                    idx[m].add(fpth)
    return idx


SOLE_EXT = (".md", ".py", ".ps1", ".json", ".yaml", ".yml", ".html", ".csv", ".txt", ".mmd", ".js", ".ts")


def verdict(rec) -> tuple[str, list[str]]:
    """Capture verdict plus risk flags. A thread's outputs count as lost only when they lived
    outside git and outside temp (deliverables in scratch workspaces or user folders)."""
    if rec["task_run"]:
        return "TASK_RUN", []
    flags = []
    gone_deliv = [o for o in rec["outputs"] if not o["exists"] and o["where"] in ("scratch-ws", "user-docs", "other")]
    sole_writes = [w for w in rec["writes"] if not w["exists"] and not w["in_git"]
                   and w["where"] not in ("git-home", "skip", "temp", "scratchpad") and w["chars"] >= 1500
                   and w["path"].lower().endswith(SOLE_EXT)]
    live_scratch = rec["scratch"] and rec["scratch"].get("files", 0)
    if gone_deliv:
        flags.append(f"deliverables-gone:{len(gone_deliv)}")
    if sole_writes:
        flags.append(f"sole-copy-writes:{len(sole_writes)}")
    if rec["pasted"]:
        flags.append(f"pasted:{rec['pasted']}")
    if live_scratch:
        flags.append(f"scratch-files:{rec['scratch']['files']}")
    if rec["artifacts"]:
        flags.append(f"artifacts:{len(rec['artifacts'])}")
    merged = any(p.endswith(":MERGED") for p in rec["prs_app"])
    if rec.get("mined_in"):
        # A mining card (thread-rollup 1c) records outcome, outputs, methods and the wake decision.
        return "CAPTURED", flags + ["mined"]
    rescued = bool(rec["rescue_dirs"])
    recorded = merged or rescued or bool(rec["mapped_in"]) or bool(rec["indexed_in"])
    if not recorded:
        flags.append("no-record")
    if rec["user_turns"] >= 8 and not rec["foldback"]:
        flags.append("no-foldback")
    exposed = bool(gone_deliv or len(sole_writes) >= 3 or (rec["pasted"] and not rescued))
    if exposed and not rescued and not merged:
        return "AT_RISK", flags
    if not recorded and rec["user_turns"] >= 5:
        return "AT_RISK", flags
    if exposed or not recorded:
        return "PARTIAL", flags
    return "CAPTURED", flags


def default_notes() -> str:
    base = os.environ.get("APPDATA")
    return os.path.join(base, "Claude", "side-session-notes") if base else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--sessions-dir", required=True, help="the app's per-session JSON folder")
    ap.add_argument("--projects", default=os.path.join(os.path.expanduser("~"), ".claude", "projects"),
                    help="transcript root (<project>/<cliSessionId>.jsonl)")
    ap.add_argument("--pulse", required=True, help="handover folder searched for rescues, maps and mining cards")
    ap.add_argument("--memory", action="append", default=[], help="memory folder searched for index entries")
    ap.add_argument("--notes", default=default_notes(), help="side-session notes root")
    ap.add_argument("--git-root", action="append", default=[], help="folder holding git clones or worktrees")
    ap.add_argument("--git-home-re", action="append", default=[],
                    help="case-insensitive regex on the backslash path that marks a git home")
    ap.add_argument("--task-title", action="append", default=[], help="title that marks a scheduled-task run")
    ap.add_argument("--out", required=True, help="output folder (local and private)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    task_titles = TASK_TITLES | set(a.task_title)
    git_roots = tuple(norm(g) for g in a.git_root) + tuple(re.compile(x, re.I) for x in a.git_home_re)

    # Build transcript index (<cliSessionId>.jsonl) while detecting duplicate stems across projects.
    # Preserve prior behavior (stem -> single path) but choose deterministically and warn.
    by_stem = collections.defaultdict(list)
    for f in glob.glob(os.path.join(a.projects, "*", "*.jsonl")):
        by_stem[Path(f).stem].append(f)

    jsonl = {}
    for stem, paths in by_stem.items():
        if len(paths) == 1:
            jsonl[stem] = paths[0]
            continue
        # Deterministic choice: newest mtime wins (fallback to lexical ordering if mtime ties).
        chosen = max(paths, key=lambda p: (os.path.getmtime(p), p))
        print(
            "WARNING: duplicate transcript stem {!r}; choosing newest mtime: {}\n"
            "         candidates:\n         {}".format(
                stem, chosen, "\n         ".join(sorted(paths))
            ),
            file=sys.stderr,
        )
        jsonl[stem] = chosen

    rescue_roots = [Path(a.pulse)]
    rescued = mention_index(rescue_roots, skip=Path(a.out))
    indexed = mention_index([Path(m) for m in a.memory], skip=Path(a.out))

    recs = []
    for f in sorted(glob.glob(os.path.join(a.sessions_dir, "local_*.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except ValueError:
            continue
        if not isinstance(d, dict) or not str(d.get("sessionId", "")).startswith("local_"):
            continue
        sid = d["sessionId"]
        id8 = sid[6:14]
        title = (d.get("title") or "").replace("\n", " ")
        task_run = title in task_titles or bool(d.get("scheduledTaskId"))
        fam, num = family(title)
        clis = [c for c in dict.fromkeys([d.get("cliSessionId"), d.get("lastAssistantCliSessionId")]) if c]
        paths = [jsonl[c] for c in clis if c in jsonl]
        tr = scan_transcript(paths) if (paths and not task_run) else None
        cwd = d.get("cwd") or ""
        scratch = None
        if "scratch-workspaces" in cwd:
            n = 0
            if os.path.isdir(cwd):
                for _dp, _dn, fns in os.walk(cwd):
                    n += len(fns)
            scratch = {"path": cwd, "exists": os.path.isdir(cwd), "files": n}
        notes_dir = os.path.join(a.notes, sid) if a.notes else ""
        pts = d.get("postTurnSummary") if isinstance(d.get("postTurnSummary"), dict) else {}
        rec = {
            "id": sid,
            "id8": id8,
            "cli": clis,
            "title": title,
            "family": fam,
            "number": num,
            "archived": bool(d.get("isArchived")),
            "task_run": task_run,
            "created": ts(d.get("createdAt")),
            "last": ts(d.get("lastActivityAt")),
            "cwd": cwd,
            "parent": (d.get("spawnedFrom") or {}).get("sessionId"),
            "root": (d.get("startChain") or {}).get("firstSessionId"),
            "turns": d.get("completedTurns"),
            "model": d.get("model"),
            "effort": d.get("effort"),
            "permission": d.get("permissionMode"),
            "prs_app": [f"{p.get('repo')}#{p.get('prNumber')}:{p.get('state')}"
                        for p in (d.get("prs") or []) if isinstance(p, dict)],
            "branches": sorted({p.get("branch") for p in (d.get("prs") or [])
                                if isinstance(p, dict) and p.get("branch")}),
            "wrap_up": (d.get("turnWrapUp") or {}).get("description") if isinstance(d.get("turnWrapUp"), dict) else None,
            "status": pts.get("status_category"),
            "status_detail": pts.get("status_detail"),
            "needs_action": pts.get("needs_action"),
            "scratch": scratch,
            "notes_dir_exists": bool(notes_dir) and os.path.isdir(notes_dir),
            "rescue_dirs": sorted(p for p in rescued.get(id8, set()) if "\\rescue\\" in p.replace("/", "\\"))[:12],
            "mapped_in": sorted(p for p in rescued.get(id8, set()) if "\\rescue\\" not in p.replace("/", "\\"))[:12],
            "indexed_in": sorted(indexed.get(id8, set()))[:6],
            "mined_in": sorted(p for p in rescued.get(id8, set())
                               if "\\mining\\" in p.replace("/", "\\")
                               and os.path.basename(p).startswith(id8) and p.endswith(".md"))[:3],
            "transcripts": paths,
        }
        if tr:
            rec.update({
                "transcript_bytes": tr["bytes"],
                "user_turns": tr["user_turns"],
                "compactions": tr["compactions"],
                "first_intent": tr["first_intent"],
                "last_user": tr["last_user"],
                "last_outcome": tr["last_outcome"],
                "writes": [{"path": p, "chars": n, "exists": os.path.exists(p), "in_git": in_git(p),
                            "where": where(p, git_roots)} for p, n in sorted(tr["writes"].items())],
                "edits": len(tr["edits"]),
                "outputs": [{"path": p, "exists": os.path.exists(p), "where": w}
                            for p in sorted(tr["outputs"]) if (w := where(p, git_roots)) != "skip"],
                "artifacts": sorted(tr["artifacts"]),
                "prs_text": sorted(tr["prs"])[:40],
                "pasted": tr["pasted"],
                "pasted_bytes": tr["pasted_bytes"],
                "foldback": tr["foldback"],
                "mentions": sorted(tr["mentions"] - {id8})[:40],
            })
        else:
            rec.update({"transcript_bytes": 0, "user_turns": 0, "compactions": 0, "first_intent": "",
                        "last_user": "", "last_outcome": "", "writes": [], "edits": 0, "outputs": [],
                        "artifacts": [], "prs_text": [], "pasted": 0, "pasted_bytes": 0,
                        "foldback": False, "mentions": []})
        rec["verdict"], rec["flags"] = verdict(rec)
        rec["wake"] = (f"unarchive_session {sid}, then SendMessage to:{sid} \"resume: <goal>\""
                       if rec["archived"] else f"SendMessage to:{sid} \"resume: <goal>\"")
        recs.append(rec)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "SESSION_CENSUS.json").write_text(json.dumps(recs, indent=1, ensure_ascii=False), encoding="utf-8")
    write_md(recs, out / "ARCHIVE_WIREFRAME.md")
    write_cards(recs, out / "REENTRY_CARDS.md")
    c = collections.Counter((r["archived"], r["verdict"]) for r in recs)
    for k, v in sorted(c.items(), key=str):
        print(("ARCHIVED" if k[0] else "LIVE"), k[1], v)
    return 0


def write_md(recs, path: Path) -> None:
    by = {r["id"]: r for r in recs}
    real = [r for r in recs if not r["task_run"]]
    visible_parent = {}
    kids = collections.defaultdict(list)
    for r in real:
        # Contract only task ancestors in the view; original parent IDs stay in JSON.
        parent = r["parent"]
        seen = {r["id"]}
        while parent in by and by[parent]["task_run"] and parent not in seen:
            seen.add(parent)
            parent = by[parent]["parent"]
        if parent in seen:
            parent = None  # malformed cycle: retain a visible root, never recurse forever
        visible_parent[r["id"]] = parent if parent in by and not by[parent]["task_run"] else None
        if visible_parent[r["id"]]:
            kids[visible_parent[r["id"]]].append(r["id"])
    tasks = [r for r in recs if r["task_run"]]
    L = ["# Archive wireframe", "",
         f"Generated {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M}Z by `session_census.py` (read-only).",
         f"{len(recs)} sessions: {len(real)} threads ({sum(r['archived'] for r in real)} archived), "
         f"{len(tasks)} scheduled-task runs ({sum(not r['archived'] for r in tasks)} not archived).", "",
         "Verdicts: CAPTURED · PARTIAL · AT_RISK · TASK_RUN. The machine record is `SESSION_CENSUS.json`.", "",
         "## Reserved-number families", "",
         "| Number | State | Verdict | Thread | Id | Last |", "|---|---|---|---|---|---|"]
    fam = sorted([r for r in real if r["number"]], key=lambda r: (r["family"], r["number"], r["last"]))
    for r in fam:
        L.append(f"| {r['number']} | {'ARC' if r['archived'] else 'LIVE'} | {r['verdict']} | "
                 f"{r['title'][:70]} | `{r['id8']}` | {r['last'][:10]} |")
    L += ["", "## Threads by parent (newest first)", ""]

    def line(r, dep):
        fl = " ".join(r["flags"])
        prs = " ".join(r["prs_app"][:4])
        L.append(f"{'  ' * dep}- **{r['verdict']}** {'ARC' if r['archived'] else 'LIVE'} `{r['id8']}` "
                 f"{r['last'][:10]} {r['title'][:90]}" + (f" — {prs}" if prs else "") + (f" — _{fl}_" if fl else ""))
        for k in sorted(kids[r["id"]], key=lambda k: by[k]["last"]):
            if not by[k]["task_run"]:
                line(by[k], dep + 1)

    roots = [r for r in real if visible_parent[r["id"]] is None]
    for r in sorted(roots, key=lambda r: r["last"], reverse=True):
        line(r, 0)
    L += ["", "## At-risk threads (wake or mine first)", ""]
    for r in sorted([r for r in real if r["verdict"] == "AT_RISK"], key=lambda r: -(r["user_turns"] or 0)):
        L.append(f"- `{r['id8']}` {r['title'][:80]} — {r['user_turns']} user turns, flags {' '.join(r['flags'])}. "
                 f"Wake: `{r['wake']}`")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


STOP = set("the and for with from into that this then when what main fix add run new all its are not via per one two "
           "next wave lane threads thread session review check update".split())


def keywords(r) -> list[str]:
    """3-6 distinctive search terms: the reserved number, PR refs, then rare title words."""
    kw = []
    if r["number"]:
        kw.append(r["number"])
    kw += [p.split(":")[0].replace("GBOGEB/", "") for p in r["prs_app"][:2]]
    for w in re.findall(r"[A-Za-z][A-Za-z0-9_.+-]{3,}", r["title"]):
        if w.lower() not in STOP and w not in kw:
            kw.append(w)
        if len(kw) >= 6:
            break
    return kw[:6]


def write_cards(recs, path: Path) -> None:
    """Re-entry card per archived thread: keywords, wake triggers, outcome, re-entry line."""
    rows = [r for r in recs if r["archived"] and not r["task_run"]]
    L = ["# Re-entry cards for archived threads", "",
         f"Generated {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M}Z by `session_census.py` from the app's session files.",
         f"{len(rows)} archived threads, newest first. Search this file for a number (`L5`, `U16`, `W372`), a PR",
         "(`cryoplant-project#2269`), a branch or a keyword. Re-entry: unarchive, then send `resume: <goal>`;",
         "mine the transcript first (`/thread-rollup` 1c) if the card's verdict is AT_RISK or PARTIAL.", "",
         "| Number | Thread | Id | Last | Verdict | Outcome | Keywords | Wake triggers |",
         "|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["last"], reverse=True):
        outcome = (r.get("wrap_up") or r.get("status_detail") or "").replace("|", "/").replace("\n", " ")[:140]
        trig = [p.split(":")[0].replace("GBOGEB/", "") for p in r["prs_app"][:4]] + r.get("branches", [])[:2]
        L.append(f"| {r['number'] or ''} | {r['title'][:70].replace('|', '/')} | `{r['id']}` | {r['last'][:10]} | "
                 f"{r['verdict']} | {outcome} | {', '.join(keywords(r))} | {', '.join(trig)} |")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
