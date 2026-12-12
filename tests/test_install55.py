"""The review panel belongs to the AE2Claude transaction, with one exact external filename."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.name != "nt" or not shutil.which("pwsh"), reason="Windows PowerShell 7"
)
ROOT = Path(__file__).resolve().parents[1]


def quote(path):
    return "'" + str(path).replace("'", "''") + "'"


@pytest.mark.parametrize("scenario", ["success", "failure", "different", "unapproved"])
def test_review_transaction(tmp_path, scenario):
    support = tmp_path / "Adobe/Adobe After Effects 2025/Support Files"
    plugins = support / "Plug-ins"
    scripts = support / "Scripts/ScriptUI Panels"
    plugins.mkdir(parents=True)
    scripts.mkdir(parents=True)
    original = scripts / ("Different.jsx" if scenario == "different" else "AE2Claude Review.jsx")
    original.write_text("old", encoding="utf8")
    first = plugins / "ae2claude_server.py"
    first.write_text("old python", encoding="utf8")
    source = tmp_path / "update"
    source.write_text("new", encoding="utf8")
    backup = tmp_path / "backup"
    tail = plugins / "test-only"
    prelude = ""
    if scenario == "failure":
        prelude = r"""
function Install-StagedFile {
    param($Stage, $Destination)
    if ($Destination -eq $tail) { throw 'Synthetic last-file failure' }
    [IO.File]::Replace($Stage, $Destination, [System.Management.Automation.Language.NullString]::Value)
}
"""
    option = "" if scenario == "unapproved" else "-IncludeReviewPanel"
    ps = f"""
$ErrorActionPreference='Stop'
. {quote(ROOT / "tools/installation-transaction.ps1")}
$src={quote(source)}
$tail={quote(tail)}
{prelude}
$entries=@({quote(first)},{quote(original)},$tail) | ForEach-Object {{
    [pscustomobject]@{{source=$src;destination=$_}}
}}
try {{
    Invoke-DeploymentTransaction -Entries $entries -PluginDirectory {quote(plugins)} -BackupPath {quote(backup)} {option}
    "done"
}}catch{{ $_.Exception.Message }}
"""
    r = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=30,
        check=True,
    )
    assert not list(support.rglob(".ae2claude-*.tmp"))
    if scenario == "success":
        assert r.stdout.strip() == "done"
        assert first.read_text() == original.read_text() == tail.read_text() == "new"
        assert (backup / "Scripts/ScriptUI Panels/AE2Claude Review.jsx").read_text() == "old"
        assert json.loads((backup / "transaction.json").read_text("utf-8-sig"))["state"] == "committed"
    else:
        assert original.read_text() == "old" and first.read_text() == "old python" and not tail.exists()
        if scenario == "failure":
            assert "Synthetic last-file failure" in r.stdout
            assert (
                json.loads((backup / "transaction.json").read_text("utf-8-sig"))["state"]
                == "rolled-back"
            )
        else:
            assert "escapes plugin directory" in r.stdout
