"""Dry-run tests for ResourceWatch.ps1: band selection and the junction skip (#1166)."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent / "ResourceWatch"
PS = shutil.which("powershell.exe") or shutil.which("pwsh")
REQUIRE_NATIVE = os.environ.get("RESOURCEWATCH_REQUIRE_NATIVE") == "1"
if REQUIRE_NATIVE and PS is None:
    raise RuntimeError("RESOURCEWATCH_NATIVE_POWERSHELL_UNAVAILABLE")
pytestmark = pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")


def run(body: str) -> str:
    script = f". '{HERE / 'ResourceWatch.ps1'}' -LoadOnly\n{body}"
    out = subprocess.run(
        [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.parametrize(
    "free, band",
    [(50, "ok"), (30, "30 GB"), (25, "30 GB"), (12, "15 GB"), (4, "5 GB"), (0.5, "1 GB")],
)
def test_band_selection(free, band):
    got = run(f"$b = Get-DiskBand {free}; if ($b) {{ $b.name }} else {{ 'ok' }}")
    assert got == band


def test_deeper_cleanup_replaces_milder():
    got = run("(Get-CleanupsFor (Get-DiskBand 4)) -join ','").split(",")
    assert "temp1" in got and "temp7" not in got and "temp2" not in got
    assert "oneDriveUnpin30" in got and "oneDriveUnpin90" not in got


def test_junction_skipped():
    # Keep the PowerShell child outside pytest's owner-only temporary folder.
    scratch = Path(tempfile.gettempdir()) / f"rw-junction-{uuid.uuid4().hex}"
    os.makedirs(scratch)
    target = scratch / "target"
    work = scratch / "work"
    link = work / "link"
    try:
        target.mkdir()
        (target / "keep.txt").write_text("keep")
        (work / "old").mkdir(parents=True)
        (work / "old" / "a.txt").write_text("x")
        made = subprocess.run(
            [PS, "-NoProfile", "-Command",
             f"New-Item -ItemType Junction -Path '{link}' -Target '{target}' -ErrorAction Stop | Out-Null"],
            capture_output=True, text=True, timeout=30,
        )
        if made.returncode != 0 or not link.exists():
            if REQUIRE_NATIVE:
                pytest.fail(f"native junction creation failed: {made.stderr}")
            pytest.skip("cannot create a junction here")
        run(f"[void](Remove-OlderThan '{work}' -1)")
        assert (target / "keep.txt").read_text() == "keep", "deleted through a junction"
        assert link.exists(), "junction itself must be left alone"
        assert not (work / "old").exists()
    finally:
        # Remove the junction itself without walking through it before scratch cleanup.
        if link.exists():
            link.rmdir()
        shutil.rmtree(scratch)

def _merge(_tmp_path, disk: str, body: str) -> str:
    # Not tmp_path: Python 3.12+ makes owner-only temp folders that Windows PowerShell cannot read.
    tmp_path = Path(tempfile.gettempdir()) / f"rw-test-{uuid.uuid4().hex[:12]}"
    tmp_path.mkdir()
    sp = tmp_path / "state.json"
    sp.write_text(disk, encoding="utf-8")
    try:
        return _run_merge(sp, tmp_path, body)
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def _run_merge(sp, tmp_path, body: str) -> str:
    return run(f"$DryRun = $false; $StatePath = '{sp}'; $LogPath = '{tmp_path / 'log.txt'}'\n{body}\n"
               f"(Get-Content '{sp}' -Raw | ConvertFrom-Json | ConvertTo-Json -Depth 6 -Compress)")


def test_check_save_keeps_newer_unpin_figures(tmp_path):
    # Unpin finished (newer lastUnpin on disk) while this Check held a stale copy.
    disk = '{"oneDrive":{"lastUnpin":"2026-11-27T10:00:00Z","waitingBytes":5,"cloudBytes":7}}'
    got = _merge(tmp_path, disk, "$s = Read-State; $s.oneDrive = @{ lastUnpin = '2026-11-27T09:00:00Z'; waitingBytes = 1; cloudBytes = 1 }; "
                                 "$s.freeHistory = @(42); Save-StateMerged $s")
    assert '"waitingBytes":5' in got and '"cloudBytes":7' in got and "42" in got


def test_unpin_save_writes_only_its_keys(tmp_path):
    disk = '{"oneDrive":{"restartedAt":"x"},"freeHistory":[99]}'
    got = _merge(tmp_path, disk, "$s = @{ oneDrive = @{ lastUnpin = '2026-11-27T10:00:00Z'; waitingBytes = 3 }; freeHistory = @() }; "
                                 "Save-StateMerged $s -UnpinOwner")
    assert '"waitingBytes":3' in got and "99" in got and '"restartedAt":"x"' in got



def test_unpin_dry_run_never_touches_lock_or_state():
    scratch = Path(tempfile.gettempdir()) / f"rw-dry-{uuid.uuid4().hex}"
    scratch.mkdir()
    root = scratch / "onedrive"
    root.mkdir()
    f = root / "old.txt"
    f.write_text("keep")
    lock = scratch / "unpin.lock"
    lock.write_text("sentinel")
    try:
        got = run(f"$ErrorActionPreference = 'Stop'; $DryRun = $true; $Here = '{scratch}'; "
                  f"$LogPath = '{scratch / 'watch.log'}'; $env:OneDriveCommercial = '{root}'; "
                  f"$f = Get-Item -LiteralPath '{f}'; $f.LastWriteTime = (Get-Date).AddDays(-365); "
                  "$before = $f.Attributes; $s = @{ oneDrive = @{} }; Invoke-Unpin 1 $s; "
                  f"$after = (Get-Item -LiteralPath '{f}').Attributes; "
                  "if ($before -ne $after -or $s.oneDrive.Count -ne 0) { throw 'dry run mutated' }; 'safe'")
        assert got == "safe"
        assert lock.read_text() == "sentinel"
        assert not (scratch / "watch.log").exists()
        assert f.read_text() == "keep"
    finally:
        shutil.rmtree(scratch)


def test_unpin_directory_link_rejected_and_cloud_tag_distinguished():
    scratch = Path(tempfile.gettempdir()) / f"rw-unpin-link-{uuid.uuid4().hex}"
    scratch.mkdir()
    target = scratch / "target"
    root = scratch / "onedrive"
    link = root / "link"
    try:
        target.mkdir()
        root.mkdir()
        (target / "keep.txt").write_text("keep")
        made = subprocess.run([PS, "-NoProfile", "-Command",
            f"New-Item -ItemType Junction -Path '{link}' -Target '{target}' -ErrorAction Stop | Out-Null"],
            capture_output=True, text=True, timeout=30)
        if made.returncode != 0 or not link.exists():
            if REQUIRE_NATIVE:
                pytest.fail(f"native junction creation failed: {made.stderr}")
            pytest.skip("cannot create junction here")
        got = run(f"$ErrorActionPreference = 'Stop'; "
                  f"if (-not (Test-UnpinEntrySafe (Get-Item -LiteralPath '{root}'))) {{ throw 'ordinary dir rejected' }}; "
                  f"if (Test-UnpinEntrySafe (Get-Item -LiteralPath '{link}')) {{ throw 'junction accepted' }}; "
                  "$parse = [Globalization.NumberStyles]::HexNumber; "
                  "foreach ($tag in '9000001A','9000101A','9000F01A') { "
                  "if (-not [RWNative]::IsCloudTag([uint32]::Parse($tag,$parse))) { throw 'cloud rejected' } }; "
                  "foreach ($tag in 'A0000003','A000000C','80000000') { "
                  "if ([RWNative]::IsCloudTag([uint32]::Parse($tag,$parse))) { throw 'non-cloud accepted' } }; 'safe'")
        assert got == "safe"
        assert (target / "keep.txt").read_text() == "keep"
    finally:
        if link.exists():
            link.rmdir()
        shutil.rmtree(scratch)


def test_onedrive_cached_measurement_unknown_zero_and_timestamp():
    got = run("$ErrorActionPreference = 'Stop'; "
              "Format-OneDriveCachedBytes @{} 'waitingBytes'; "
              "Format-OneDriveCachedBytes @{ waitingBytes=0; lastUnpin='2026-12-01T10:00:00Z' } 'waitingBytes'; "
              "Format-OneDriveCachedBytes @{ cloudBytes=1GB; lastUnpin='2026-12-01T10:00:00Z' } 'cloudBytes'").splitlines()
    assert got[0] == "not measured yet"
    assert "cached at 2026-12-01" in got[1] and "0" in got[1]
    assert "cached at 2026-12-01" in got[2] and "1" in got[2]

def test_installed_launcher_preserves_unicode_path_and_executes_stub():
    # The helper writes only a launcher in a disposable directory. This does
    # not install a task, alter registry keys or run ResourceWatch itself.
    result = run(r"""
$ErrorActionPreference = 'Stop'
$root = Join-Path ([IO.Path]::GetTempPath()) ("rw-" + [Guid]::NewGuid().ToString("N") + [char]0xE9)
New-Item -ItemType Directory -Path $root | Out-Null
try {
    $stub = Join-Path $root 'ResourceWatch.ps1'
    $vbs = Join-Path $root 'run-hidden.vbs'
    $sentinel = Join-Path $root 'launched.txt'
    @'
param([string]$Mode)
if ($Mode -eq 'Check') {
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'launched.txt'), 'OK')
}
'@ | Set-Content -LiteralPath $stub -Encoding ASCII
    Write-WatchLauncher -LauncherPath $vbs -ScriptPath $stub -PowerShellPath $PsExe
    $bytes = [IO.File]::ReadAllBytes($vbs)
    if ($bytes[0] -ne 255 -or $bytes[1] -ne 254) { throw 'missing UTF16LE BOM' }
    if (-not ([IO.File]::ReadAllText($vbs).Contains($stub))) { throw 'Unicode path lost' }
    & (Join-Path $env:SystemRoot 'System32\cscript.exe') //NoLogo $vbs
    if ($LASTEXITCODE -ne 0) { throw 'WSH launcher failed' }
    for ($i = 0; $i -lt 100 -and -not (Test-Path -LiteralPath $sentinel); $i++) {
        Start-Sleep -Milliseconds 100
    }
    if (-not (Test-Path -LiteralPath $sentinel)) { throw 'stub did not execute' }
    if ([IO.File]::ReadAllText($sentinel) -ne 'OK') { throw 'stub result invalid' }
    'UNICODE_LAUNCHER_OK'
} finally {
    Remove-Item -LiteralPath $root -Recurse -Force
}
""")
    assert result.splitlines()[-1] == "UNICODE_LAUNCHER_OK"

