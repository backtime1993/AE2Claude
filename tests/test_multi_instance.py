"""Offline regression coverage for two simultaneous editor processes."""
import errno
import http.client
import json
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import ae2claude_server as host
from ae_bridge import AEBridge, SECOND_BETA_PORT, JSXExecutionError, pin_port_for_bridge
from ae2claude_mcp import agent_runtime as runtime, server


def test_primary_has_an_exclusive_listener_and_only_beta_can_fall_back():
    with host._bind_editor(0) as primary:
        port = primary.server_port
        with pytest.raises(OSError):
            host._bind_editor(port)
        with host._bind_editor(port, 0) as second:
            assert second.server_port != port
    with patch.object(host, "_AEHTTPServer", side_effect=OSError(errno.EINVAL, "other")) as create:
        with pytest.raises(OSError):
            host._bind_editor(port, 0)
        assert create.call_count == 1


@pytest.fixture
def secondary(monkeypatch):
    with host._bind_editor(0) as http:
        port = http.server_port
        for key in ("SECOND_BETA_PORT", "_AE_PORT"):
            monkeypatch.setattr(host, key, port)
        monkeypatch.setattr(host, "_BETA", True)
        monkeypatch.setattr("ae_bridge.SECOND_BETA_PORT", port)
        thread = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield port
        finally:
            http.shutdown()
            thread.join(2)


def test_secondary_requires_session_and_rejects_stale_clients(secondary):
    client = AEBridge(secondary, expected_session=host._HOST_SESSION)
    assert client.health["pid"] and client.health["hostSlot"] == "beta-2"
    with patch.object(host, "_execute_code", return_value={"ok": True, "result": "1"}) as execute:
        assert client._run_py("1") == "1"
        conn = http.client.HTTPConnection("127.0.0.1", secondary, timeout=2)
        conn.request("POST", "/exec", b"1")
        assert json.loads(conn.getresponse().read())["outcome"] == "not_started"
        conn.close()
        with patch.object(host, "_HOST_SESSION", "c" * 32), patch.object(host, "_execute_jsx") as jsx, \
                patch.object(host, "_execute_native") as native:
            with pytest.raises(JSXExecutionError) as err:
                client.run_jsx("irrelevant")
            assert err.value.payload["outcome"] == "not_started"
            assert client.get_native_snapshot()["kind"] == "instance_changed"
            with pytest.raises(RuntimeError, match="session"):
                client._run_py("1")
            with pytest.raises(ConnectionError, match="changed"):
                client.reconnect()
            jsx.assert_not_called()
            native.assert_not_called()
        execute.assert_called_once()


def test_target_scope_and_project_recheck(monkeypatch):
    monkeypatch.setenv("AE2CLAUDE_PORT", "18889")
    target = {"port": SECOND_BETA_PORT, "sessionId": "a"*32, "file": "B.aep"}
    op = {"method": "comp_info"}
    with patch.object(runtime, "AEBridge") as factory, patch.object(runtime, "bridge") as default:
        client = factory.return_value.__enter__.return_value
        client.get_overview.side_effect = [{"project": {"file": f}} for f in ["B.aep", "A.aep"]]
        client.comp_info.return_value = {"ok": True}
        result = server.ae_instance_batch(target, [op, op])
        assert not result["ok"] and result["stopReason"] == "project_changed"
        assert result["results"][-1]["outcome"] == "not_started"
        client.comp_info.assert_called_once()
        factory.assert_called_once_with(port=SECOND_BETA_PORT, expected_session="a"*32)
        for bad in [None, {}, dict(target, port=18925), dict(target, sessionId="")]:
            with pytest.raises(ValueError):
                server.ae_instance_batch(bad, [op])
        assert server.ae_instance_batch(target, [op], dry_run=True)["ok"]
        monkeypatch.setenv("AE2CLAUDE_PORT", "18925")
        assert runtime.instance_ports() == (18925,)
        with pytest.raises(ValueError):
            server.ae_instance_batch(target, [op])
        default.assert_not_called()
        assert factory.call_count == 1


def test_ambiguous_desktop_helpers_are_not_sent_to_the_first_editor():
    with pytest.raises(RuntimeError):
        pin_port_for_bridge(SECOND_BETA_PORT)
    with patch("ae_bridge.subprocess.run", return_value=SimpleNamespace(stdout="4321\n9876\n")):
        assert AEBridge._find_ae_pid() == 0
