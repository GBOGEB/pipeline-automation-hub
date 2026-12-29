"""Office files are pipeline inputs, not source: none may be committed. The pipeline runs on generated samples."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFFICE = (".doc", ".docx", ".docm", ".ppt", ".pptx", ".pptm", ".xls", ".xlsx", ".xlsm")
sys.path.insert(0, str(ROOT / "mission-control" / "pipeline_runtime"))
import sample_inputs  # noqa: E402


def office(paths):
    return [p for p in paths if p.lower().endswith(OFFICE)]


def run(folder, out):
    return subprocess.run([sys.executable, str(ROOT / "scripts/run_processing.py"), "--input-dir", str(folder), "--output-dir", str(out)],
                          capture_output=True, text=True, cwd=ROOT)


def test_no_office_file_is_tracked():
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
    assert len(tracked) > 1000
    assert office(tracked) == []
    assert office(["a/Deck.PPTX", "b.md"]) == ["a/Deck.PPTX"]


def test_samples_cover_every_category_and_are_reproducible(tmp_path):
    a, b = sample_inputs.write(tmp_path / "a"), sample_inputs.write(tmp_path / "b")
    assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b]
    r = run(tmp_path / "a", tmp_path / "out")
    assert r.returncode == 0, r.stderr
    s = json.loads((tmp_path / "out/processing_summary.json").read_text(encoding="utf-8"))
    assert {f["filename"]: f["metadata"]["category"] for f in s["files_processed"]} == sample_inputs.SAMPLES
    assert len({f["metadata"]["file_hash"] for f in s["files_processed"]}) == len(sample_inputs.SAMPLES)


def test_empty_input_folder_is_a_failure(tmp_path):
    (tmp_path / "in").mkdir()
    r = run(tmp_path / "in", tmp_path / "out")
    assert r.returncode != 0
    assert "No .pptx files" in r.stderr
