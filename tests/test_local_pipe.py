"""No AE instance is touched. Compile tests/pipe_host.cpp with LocalPipe.cpp first."""
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from ae_bridge import AEBridge, JSXExecutionError
from ae2claude_mcp import local_pipe as pipe
from ae_native_protocol import normalize_request

HOST = Path(__file__).resolve().parents[1] / "build/pipe56/pipe_host.exe"
fixture_test = pytest.mark.skipif(os.name != "nt" or not HOST.exists(), reason="build Windows fixture first")


@contextmanager
def peer(port=None):
    args = [str(HOST)] + ([] if port is None else [str(port)])
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            assert int(proc.stdout.readline()) == proc.pid
            yield proc.pid
        finally:
            proc.stdin.close()
            assert proc.wait(timeout=4) == 0


@fixture_test
def test_default_hybrid_with_dynamic_http_and_legacy_fallback(monkeypatch):
    import threading
    import ae2claude_server as legacy
    monkeypatch.setenv("AE2CLAUDE_TRANSPORT","auto")
    with legacy._bind_editor(0) as http, peer(http.server_port) as pid:
        exe = pipe._process
        def fixture(p):
            assert p==pid and Path(exe(p)).samefile(HOST)
            return "AfterFX.exe"
        monkeypatch.setattr(pipe,"_process",fixture)
        sid = pipe.hello(pid)["sessionId"]
        monkeypatch.setattr(legacy,"_HOST_SESSION",sid)
        monkeypatch.setattr(legacy,"_DYNAMIC_PORT",True)
        health = dict(legacy._health_payload(), pid=pid,port=http.server_port,
                      transports={"http":True,"pipe":True})
        monkeypatch.setattr(legacy,"_health_payload",lambda:health)
        thread = threading.Thread(target=http.serve_forever,args=(.01,),daemon=True)
        thread.start()
        try:
            with patch.object(legacy,"_execute_code",return_value={"ok":True,"result":"python"}) as py, \
                    patch.object(legacy,"_execute_jsx",return_value={"ok":True,"result":"legacy"}) as jsx:
                for options in [dict(pid=pid,expected_session=sid),dict(port=http.server_port)]:
                    with AEBridge(**options) as client:
                        assert client.health["transport"]=="pipe" and client.run_jsx("42")=="42"
                        assert client._run_py("1")=="python"
                assert py.call_count==2
                jsx.assert_not_called()
                monkeypatch.setenv("AE2CLAUDE_TRANSPORT","http")
                with AEBridge(port=http.server_port) as client:
                    assert client.run_jsx("42")=="legacy"
                monkeypatch.setenv("AE2CLAUDE_TRANSPORT","auto")
                health["transports"]["pipe"]=False
                with AEBridge(port=http.server_port) as client:
                    assert client.run_jsx("42")=="legacy"
                assert jsx.call_count==2
        finally:
            http.shutdown()
            thread.join(2)


@fixture_test
def test_pipe_cross_process_frames_disconnect_and_session_guard():
    with peer() as pid, peer() as other:
        with pytest.raises(ConnectionError, match="After Effects"):
            pipe.hello(pid)
        original = pipe._process
        def app(p):
            if p not in (pid, other):
                raise OSError("isolated test")
            assert Path(original(p)).samefile(HOST)
            return "AfterFX.exe"
        with patch.object(pipe, "_process", side_effect=app):
            assert {r["pid"] for r in pipe.discover()} == {pid, other}
            sid = pipe.hello(pid)["sessionId"]
            assert pipe.exchange(other, sid, 1, b"1")["kind"] == "instance_changed"
            with AEBridge(pid=pid, expected_session=sid) as ae:
                assert ae.run_jsx("6*7") == "42"
                for depth in (8,16,32):
                    probe=ae._native_request("pixel_probe", {"comp_id":1,"layer_id":3,"effect_index":0,
                        "stage":"before","depth":depth, "roi":[0,0,2,1]})
                    assert probe["rgba"]==bytes([depth])*depth
                frames = ae._native_request("render_frames", {"comp_id":1, "times":[i/4 for i in range(16)]})
                for i, f in enumerate(frames["frames"]):
                    assert f["rgba"] == bytes([i])*(960*540*4-1) + b"\xff"
                with pytest.raises(TimeoutError):
                    pipe.exchange(pid, sid, 1, b"sleep", timeout_ms=35)
                assert pipe.hello(pid)["busy"]
                assert pipe.exchange(pid, sid, 1, b"1")["kind"] == "busy"
                time.sleep(.32)
                assert ae.run_jsx("6*7") == "42"


@fixture_test
@pytest.mark.skipif(os.environ.get("AE2CLAUDE_BENCH_PIPE")!="1",reason="optional microbenchmark")
def test_benchmark_transport_only():
    import mmap
    from statistics import median
    from time import perf_counter

    n = 960*540*4
    with peer() as pid:
        original = pipe._process
        def fixture(p):
            assert p==pid and Path(original(p)).samefile(HOST)
            return "AfterFX.exe"
        with patch.object(pipe,"_process",side_effect=fixture):
            sid = pipe.hello(pid)["sessionId"]
            def mapped():
                assert pipe.exchange(pid,sid,1,b"mapped")["ok"]
            mapped()
            args = normalize_request("render_frames",dict(comp_id=1,times=[i/4 for i in range(16)]))
            normal, shared = [], []
            with mmap.mmap(-1,16*n,tagname="Local\\AE2Claude.test."+sid,access=mmap.ACCESS_READ) as region:
                for i in range(13):
                    start = perf_counter()
                    data = pipe.frames(pid,sid,args,5000)
                    normal.append(1000*(perf_counter()-start))
                    start = perf_counter()
                    mapped()
                    copied = [region[j*n:(j+1)*n] for j in range(16)]
                    shared.append(1000*(perf_counter()-start))
                    assert copied == [f["rgba"] for f in data["frames"]]
                    del copied,data
            print(f"16x960x540 synthetic, 12 warm runs: pipe {median(normal[1:]):.2f} ms, "
                  f"mapped {median(shared[1:]):.2f} ms")

def test_lost_pipe_reply_does_not_resend_over_http():
    client = AEBridge.__new__(AEBridge)
    client.health = {}
    client._base_url = "http://127.0.0.1:1"
    client._pipe = (100, "a"*32)
    with patch.object(pipe, "exchange", side_effect=TimeoutError) as send, patch("ae_bridge._local_urlopen") as old:
        with pytest.raises(JSXExecutionError) as error:
            client.run_jsx("example")
        assert error.value.payload["outcome"] == "unknown"
        send.assert_called_once()
        old.assert_not_called()


def test_pipe_rejects_wrong_frames():
    args = normalize_request("render_frames", {"comp_id":2, "times":[0]})
    with patch.object(pipe,"exchange",return_value={"ok":True,"compId":1,"frames":[{"time":0}]}):
        with pytest.raises(ValueError,match="wrong frame batch"):
            pipe.frames(123, "a"*32, args, 1000)
