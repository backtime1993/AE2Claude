"""Panel commands must be discoverable on a clean installation without a live AE host."""

import asyncio
import json

import pytest

from ae2claude_mcp import mobar, server
from ae2claude_mcp.cli import build_parser, dispatch


def test_all_panel_commands_resolve_offline():
    data = mobar.manifest()
    ids = [row["panel_id"] for row in data["commands"] + data["manual"]]
    assert len(set(ids)) == len(ids)
    assert len(data["commands"]) == 54
    parser = build_parser()
    schemas = {
        tool.name: tool.inputSchema
        for tool in asyncio.run(server.FastMCP.list_tools(server.mcp))
    }
    for cmd in data["commands"]:
        name = mobar.tool_name(cmd)
        help_item = dispatch(parser.parse_args(["help", "mobar", cmd["id"]]))
        assert help_item["example"]["name"] == name
        assert help_item["parameters"]["mode"] == cmd["modes"]
        assert set(help_item["parameters"]) == set(schemas[name]["properties"])
        assert mobar.help_for(str(cmd["panel_id"]))["command"] == cmd["id"]
        if "local_sha256" not in cmd:
            assert mobar._source(cmd).strip()
    assert "ae_mobar_select" in schemas
    assert any(
        row["name"] == "ae_mobar_white_flash"
        for row in asyncio.run(server.ae_tools("闪白"))["tools"]
    )


def test_only_reviewed_local_commands_can_be_loaded(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    item = next(row for row in mobar.manifest()["commands"] if row["id"] == "elastic")
    with pytest.raises(ValueError, match="missing"):
        mobar._source(item)
    folder = tmp_path / "MoBar"
    folder.mkdir()
    entry = {"type": "scriptlet", "id": item["panel_id"], "command": "unreviewed()"}
    (folder / "settings-v2.json").write_text(
        json.dumps({"userPanels": [{"name": "User Panel - 2", "items": [entry]}]})
    )
    with pytest.raises(ValueError, match="changed_review_required"):
        mobar._source(item)


def test_guards_reject_before_host_contact(monkeypatch):
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE", "readonly")
    monkeypatch.setattr(mobar, "bridge", lambda: pytest.fail("unexpected AE dispatch"))
    with pytest.raises(PermissionError):
        mobar.execute("align-keys", confirm=True)
    with pytest.raises(ValueError):
        mobar.execute("shift-keys", frames=0.5)
    with pytest.raises(ValueError):
        mobar.execute("create-camera", expected_layer_ids=[1, 1])
    with pytest.raises(ValueError):
        mobar.select(1, [2], [{"layer_id": 3, "path": ["ADBE Transform Group"]}])
    with pytest.raises(ValueError):
        mobar.select(1, [2], [{"layer_id": 2, "path": [1], "keys": [0]}])
    with pytest.raises(PermissionError):
        mobar.select(1, [2])


def test_incomplete_png_preserves_receipt(monkeypatch):
    from ae2claude_mcp import previews

    monkeypatch.setattr(
        mobar, "_run", lambda code: {"ok": True, "detail": {"path": "test.png"}}
    )

    def timeout(path):
        raise TimeoutError("incomplete file")

    monkeypatch.setattr(previews, "_wait_for_complete_file", timeout)
    receipt = mobar.execute("export-png", confirm=True)
    assert not receipt["ok"] and receipt["outcome"] == "inspect"
    assert receipt["detail"]["path"] == "test.png"


def test_launcher_help_without_site_packages():
    import os
    import subprocess
    import sys
    from pathlib import Path

    launcher = Path(__file__).resolve().parents[1] / "ae2claude"
    result = subprocess.run(
        [sys.executable, "-S", str(launcher), "help", "mobar", "white-flash"],
        capture_output=True, check=True, env=dict(os.environ, PYTHONIOENCODING="cp1252"),
    )
    help_item = json.loads(result.stdout.decode("utf-8"))
    assert help_item["name"] == "闪白转场"
    assert help_item["example"]["name"] == "ae_mobar_white_flash"


def test_builtin_cosine_without_a_local_panel(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    sent = []
    monkeypatch.setattr(mobar, "_run", lambda code: sent.append(code) or {"ok": True})
    for mode in ("default", "native"):
        assert mobar.execute("cosine-sway", mode, dry_run=True)["ok"]
        assert 'AE2Claude Cosine position' in sent[-1]
        assert 'AE2Claude Cosine rotation' in sent[-1]
    with pytest.raises(ValueError, match="local_mobar_preset_missing"):
        mobar.execute("cosine-sway", "original", dry_run=True)
    assert len(sent) == 2
