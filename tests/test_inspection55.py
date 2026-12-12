"""Release invariants for the 5.5 analysis, cache, receipt and review surfaces."""

import asyncio
import base64
import json
import shutil
import subprocess
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

import ae2claude_server as native_server
from ae2claude_mcp import history, review, runtime, server
from ae2claude_mcp.inspection import (
    api,
    audio,
    geometry,
    graph,
    host,
    motion,
    pixels,
    scene,
    trace,
)
from ae_bridge import AEBridge
from ae_native_protocol import normalize_request, operation_contracts

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("AE2CLAUDE_HISTORY_ROOT", str(tmp_path / "history"))
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(tmp_path / "previews"))
    monkeypatch.setenv("AE2CLAUDE_KILL_SWITCH_FILE", str(tmp_path / "switch"))
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE", "auto")


@pytest.mark.parametrize(
    "op,data",
    [
        ("pixel_probe", {}),
        ("pixel_probe", dict(depth=10)),
        ("pixel_probe", dict(time=-0.1)),
        ("pixel_probe", dict(effect_index=0, layer_id=2)),
        ("pixel_probe", dict(stage="before")),
        ("pixel_probe", dict(roi=[0, 0, 1, 1], downsample=2)),
        ("pixel_probe", dict(roi=[0, 0, 8192, 8192])),
        ("pixel_probe", dict(roi=[1, 1, 1, 5])),
        ("pixel_probe", dict(depth=True)),
        ("pixel_probe", dict(layer_id=-1)),
        ("render_changes", dict(ranges=[[0, 0]])),
        ("render_changes", dict(ranges=[[0, 0.1]], since="bad")),
        ("render_changes", dict(ranges=[[0, 0.1]], stamp=[0, 0, 0, 0])),
        ("render_changes", dict(ranges=[[0, 0.1]] * 513)),
        ("audio_pcm", dict(duration=False)),
        ("audio_pcm", dict(duration=121)),
        ("audio_pcm", dict(duration=float("nan"))),
        ("audio_pcm", dict(duration=0.1, start=-0.2)),
    ],
)
def test_protocol_rejects_before_dispatch(op, data):
    with pytest.raises(ValueError):
        normalize_request(op, dict(comp_id=1, **data) if data else {})


def test_video_stamps_never_accept_raw_stamp_or_share_comps(monkeypatch):
    def change(comp_id, ranges, stamp):
        assert stamp in ([], [1, 2, 3, 4])
        return dict(ok=True, stamp=[1, 2, 3, 4], changed=[not bool(stamp)])

    monkeypatch.setattr(native_server, "_VIDEO_STAMPS", {})
    monkeypatch.setattr(native_server, "psc", SimpleNamespace(native_render_changes=change))

    def call(cid, token=""):
        return native_server._execute_native(
            dict(
                operation="render_changes", arguments=dict(comp_id=cid, ranges=[[0, 0.04]], since=token)
            )
        )["result"]

    result = call(1)
    assert "stamp" not in result and not result["baselineValid"]
    assert call(1, result["token"])["changed"] == [False]
    assert call(2, result["token"])["changed"] == [True]
    for _ in range(512):
        call(2)
    assert len(native_server._VIDEO_STAMPS) == 512
    assert not call(1, result["token"])["baselineValid"]
    assert all(
        operation_contracts()[op]["risk"] == "read"
        for op in ("pixel_probe", "audio_pcm", "render_changes")
    )


@pytest.mark.parametrize(
    "model,params",
    [
        (trace.Trace, dict(comp_id=True, frame=0, x=0, y=0)),
        (trace.Trace, dict(comp_id=1, frame=-1, x=0, y=0)),
        (pixels.Pixels, dict(comp_id=1, frame=1, stage="after", layer_id=1)),
        (pixels.Pixels, dict(comp_id=1, frame=1, effect_index=0)),
        (pixels.Pixels, dict(comp_id=1, frame=1, roi=[0, 0, 2, 2], downsample=2)),
        (motion.Motion, dict(comp_id=1, start_frame=0, end_frame=512)),
        (motion.Motion, dict(comp_id=1, start_frame=1, end_frame=1)),
        (motion.Motion, dict(comp_id=1, start_frame=0, end_frame=4, since_cache="../cache")),
        (motion.Motion, dict(comp_id=1, start_frame=0, end_frame=4, track_points=[[1, float("inf")]])),
        (audio.Audio, dict(comp_id=1, duration=1, min_bpm=150, max_bpm=140)),
        (scene.MapTime, dict(comp_id=1, layer_path=[2, 2], frames=[0])),
        (scene.MapTime, dict(comp_id=1, layer_path=list(range(1, 11)), frames=list(range(200)))),
        (graph.Graph, dict(item_id=1, layer_id=2)),
        (geometry.Project, dict(comp_id=1, layer_path=[1], frame=1, inverse=True)),
        (history.Restore, dict(receipt_id="a" * 32, indices=[0, 0])),
        (history.Restore, dict(receipt_id="a" * 32, indices=[0], dry_run=False, expected={"state": 1})),
        (history.Watch, dict(comp_id=4, targets=[{"layer": 3, "path": ["x"]}] * 2)),
        (history.Watch, dict(comp_id=4, baseline="a" * 32, targets=[{"layer": 3, "path": ["x"]}])),
        (history.Watch, dict(comp_id=4)),
    ],
)
def test_models_fail_closed(model, params):
    with pytest.raises(ValidationError):
        model.model_validate(params)


def test_catalog_and_mcp(monkeypatch):
    async def verify():
        compact = {t.name for t in await server.mcp.list_tools()}
        assert "ae_trace_pixel" in compact and len(compact) <= 18
        for action, entry in api.catalog().items():
            match = await server.ae_tools(entry["tool"])
            schema = next(t["inputSchema"] for t in match["tools"] if t["name"] == entry["tool"])
            assert set(schema["properties"]) == set(api.catalog(action)[action]["schema"]["properties"])
        for word in ("光流", "局部恢复", "像素溯源", "时间映射", "色彩"):
            assert (await server.ae_tools(word))["tools"]
        result = await server.ae_invoke("ae_color_spaces", {})
        assert "ACEScg" in result.content[0].text
        with pytest.raises(ValidationError):
            await server.ae_invoke(
                "ae_restore_properties",
                {
                    "receipt_id": "a" * 32,
                    "indices": [0],
                    "expected": {"state": {"revision": 1}},
                    "dry_run": "false",
                    "confirm": "1",
                },
            )
        with pytest.raises(ValidationError):
            await server.ae_invoke("ae_color_spaces", {"extra": True})

    monkeypatch.setenv("AE2CLAUDE_TOOL_PROFILE", "compact")
    asyncio.run(verify())
    with pytest.raises(ValueError):
        AEBridge.get_inspection(object(), "restore_properties", {})
    with pytest.raises(ValueError):
        api.run("invalid")
    runtime.set_enabled(False)
    with pytest.raises(runtime.SafetyError):
        api.run("color_spaces")


def test_cli_json_stdin_and_safety():
    def cmd(*args):
        return subprocess.run(
            [sys.executable, "-m", "ae2claude_mcp.cli", "analyze", *args],
            input="{}",
            capture_output=True,
            encoding="utf8",
            timeout=25,
        )

    assert json.loads(cmd("color_spaces", "-").stdout)["ok"]
    assert (
        json.loads(cmd("restore_properties", "--schema").stdout)["restore_properties"]["risk"]
        == "destructive"
    )
    for args in [("edit_history", "--apply"), ("restore_properties", "--options", '{"confirm":true}')]:
        result = cmd(*args)
        assert result.returncode == 4 and not json.loads(result.stdout)["ok"]


def test_host_change_and_bounds(monkeypatch):
    from ae2claude_mcp import frame_review

    state = dict(
        compId=3,
        project="p",
        width=300,
        height=100,
        step=1001 / 24000,
        duration=1001 / 2400,
        revision=4,
    )
    monkeypatch.setattr(frame_review, "composition_state", lambda ae, id: state)
    assert host.state(None, 3, 9) == state
    with pytest.raises(ValueError):
        host.state(None, 3, 10)
    with pytest.raises(RuntimeError, match="project_changed"):
        host.verify(None, dict(state, revision=3))
    with pytest.raises(ValueError):
        host.check_region([1, 1, 6, 6], 5, 7)
    with pytest.raises(RuntimeError, match="lacks"):
        host.native(SimpleNamespace(health={}), "pixel_probe")


def test_graph_literal_references_budget_and_cycle():
    raw = dict(
        revision=1,
        visited=17,
        limits=[],
        nodes=[
            dict(key="item:1", kind="comp", name="outside", id=1),
            dict(key="item:2", kind="comp", name="nested", id=2),
            dict(key="layer:3", kind="layer", id=3, name="input", comp=2, index=1),
            dict(key="layer:4", kind="layer", id=4, name="owner", comp=1, index=1),
            dict(key="layer:5", kind="layer", id=5, name="input", comp=2, index=2),
        ],
        edges=[
            {"from": "layer:4", "to": "item:1", "kind": "composite"},
            {"from": "item:1", "to": "layer:3", "kind": "source"},
        ],
        expressions=[
            dict(
                target="layer:4",
                comp=1,
                path=[0, 1],
                source=(
                    '//comp("outside")\n"layer(1)"; /* footage("missing") */ comp("nested").layer(1); '
                    'comp("nested").layer("input");thisComp.layer(foo);getComp().layer(1);'
                ),
            )
        ],
    )
    r = graph.build(raw, graph.Graph(layer_id=3, direction="both"))
    assert r["distances"]["downstream"]["item:1"] == 2
    assert set(r["compositions"]) == {1, 2}
    assert len(r["coverage"]["unresolved"]) == 3
    assert r["coverage"]["unresolved"][0]["reason"] == "ambiguous"
    assert "layer(foo)" not in json.dumps(r)
    assert (
        "depth_budget"
        in graph.build(raw, graph.Graph(layer_id=3, max_depth=1))["coverage"]["limitations"]
    )
    assert not [x for x in r["edges"] if x["from"] == x["to"]]


def test_projection_inverse_and_behind_camera():
    matrix = np.eye(4)
    matrix[3, :3] = [80, 50, 0]
    h = geometry.plane(matrix, True, 320, 180, zoom=400)
    assert np.allclose(geometry.transform(h, [[0, 0], [80, 40]]), [[80, 50], [160, 90]])
    assert np.allclose(geometry.transform(np.linalg.inv(h), [[160, 90]]), [[80, 40]])
    matrix[3, 2] = -500
    assert geometry.transform(geometry.plane(matrix, True, 320, 180, zoom=400), [[0, 0]]) == [None]
    assert geometry.bounds([None]) is None
    assert geometry.bounds(
        geometry.transform(geometry.plane(matrix, False, 320, 180), [[0, 0], [4, 5]])
    ) == [80, 50, 84, 55]


@pytest.mark.parametrize(
    "depth,dtype,white,encoding",
    [(8, "u1", 255, "rgba-u8"), (16, "<u2", 32768, "rgba-u16le"), (32, "<f4", 1, "rgba-f32le")],
)
def test_native_pixels_preserve_depth(monkeypatch, depth, dtype, white, encoding):
    raw = np.array([white, 0, white, white], dtype=dtype)
    if depth == 32:
        raw[:2] = [-0.25, 1.75]
    blob = zlib.compress(raw.tobytes())
    payload = dict(
        width=1,
        height=1,
        white=white,
        depth=depth,
        encoding=encoding,
        rgbaZlib=base64.b64encode(blob).decode("ascii"),
    )
    monkeypatch.setattr(pixels, "native", lambda *a, **k: payload.copy())
    arr, meta = pixels.fetch(None, 3, 0, depth=depth, roi=[0, 0, 1, 1])
    assert arr.dtype == np.float32 and "rgbaZlib" not in meta
    assert np.allclose(arr[0, 0], raw.astype(float) / white)
    assert pixels.stats(arr)["aboveWhiteRGB"] == int(depth == 32)
    for bad in (blob + blob, blob[:-1], zlib.compress(b"x" * 1024)):
        with pytest.raises(ValueError):
            pixels.unpack(base64.b64encode(bad).decode("ascii"), len(raw.tobytes()))
    with pytest.raises(ValueError):
        pixels.unpack("", 32 * 1024**2 + 1)


def test_hdr_statistics_ocio_and_mask():
    rgba = np.array(
        [[[2, -0.1, 0.2, 0.5], [0, 0, 0, 1]], [[0.2, 0, 0, 0], [np.nan, 0, 0, 1]]], np.float32
    )
    stats = pixels.stats(rgba)
    assert stats["aboveWhiteRGB"] == stats["nonFinite"] == stats["negativeRGB"] == 1
    assert stats["fractionalAlpha"] == stats["nonzeroRGBAtZeroAlpha"] == 1
    assert "NaN" not in json.dumps(stats, allow_nan=False)
    b = rgba.copy()
    b[0, 1, 0] = 0.01
    result, delta = pixels.compare(rgba, b, 0.001)
    assert (
        result["changedPixels"] == 1
        and result["bboxInRegion"] == [1, 0, 2, 1]
        and np.isfinite(delta).all()
    )
    assert not pixels.compare(rgba, b[:1], 0)[0]["comparable"]
    raw = np.array([[[1, 0.3, 0.1, 0.4]]], np.float32)
    converted = pixels.convert(
        raw, pixels.ColorTransform(source="ACEScg", destination="sRGB - Texture")
    )
    assert not np.allclose(raw, converted) and converted[0, 0, 3] == raw[0, 0, 3]
    with pytest.raises(ValueError):
        pixels.config_for("arbitrary/config.ocio")
    with pytest.raises(ValueError):
        pixels.convert(raw, pixels.ColorTransform(source="unknown source", destination="ACEScg"))


def test_cache_integrity_and_quiet_fallback():
    frames = np.zeros((2, 12, 14, 4), np.uint8)
    metadata = {"identity": {"version": 2}}
    key = motion._save_cache(metadata, frames)
    (meta, loaded), reason = motion._load_cache(key, metadata["identity"], frames.shape)
    assert reason == "valid" and meta == metadata and np.array_equal(loaded, frames)
    assert motion._load_cache(key, {}, frames.shape)[0] is None
    file = review.preview_root() / ("motion55-" + key + ".bin")
    file.write_bytes(file.read_bytes()[:-1])
    assert motion._load_cache(key, metadata["identity"], frames.shape) == (None, "hash_mismatch")


def test_motion_color_features_and_seam():
    frames = np.zeros((5, 100, 130, 4), np.uint8)
    for i in range(5):
        frames[i, 20:50, 30 + i * 2 : 58 + i * 2] = 255
    q = motion.Motion(
        comp_id=1,
        start_frame=4,
        end_frame=8,
        roi=[10, 10, 140, 110],
        track_points=[[40, 30], [128, 99]],
    )
    tracks = motion._track(frames, q, (1.0, 1.0))
    assert np.allclose(tracks[0]["positions"][-1], [48, 30], atol=0.2)
    assert tracks[1]["lostAt"] == 5
    pair = motion.pair(frames[0], frames[1], (1.0, 1.0))
    assert np.allclose(pair["flow"], [2, 0], atol=0.5)
    assert pair["openedAlphaRatio"] > 0 and pair["registration"]["inliers"] == 4
    assert pair == json.loads(json.dumps(pair))
    hold = motion.pair(frames[1], frames[1], (1.0, 1.0))
    seam = motion.pair(frames[-1], frames[0], (1.0, 1.0))
    flags = motion.assess([hold, hold, pair], 4, seam)
    assert any(f["reason"] == "hold_or_duplicate" and f["through"] == 6 for f in flags)
    assert any(f["reason"] == "possible_loop_seam" for f in flags)
    frames[0] = [255, 0, 0, 255]
    frames[1] = [0, 130, 0, 255]
    assert motion.pair(frames[0], frames[1], (1.0, 1.0))["changedRatio"] == 1


def test_spectral_pulse_silence_and_endpoints():
    q = audio.Audio(comp_id=1, start=2, duration=10)
    silence = np.zeros(220500, np.float32)
    assert audio.analyze_pcm(silence, 22050, q, 0.04)["bpm"] is None
    assert not audio.analyze_pcm(silence[:0], 22050, q, 0.04)["hasAudio"]
    with pytest.raises(ValueError):
        audio.analyze_pcm(np.array([np.nan]), 22050, q, 0.04)
    t = np.arange(1500) / 22050
    for i in range(20):
        ix = 3308 + 11025 * i
        silence[ix : ix + len(t)] = (
            0.6 * np.exp(-40 * t) * np.sin(t * 2 * np.pi * (120 if i < 10 else 4500))
        )
    r = audio.analyze_pcm(silence, 22050, q, 0.04)
    assert r["bpm"] == pytest.approx(120, abs=0.4) and len(r["beats"]) == 20
    assert [r["onsets"][i]["dominantBand"] for i in [0, -1]] == ["low", "high"]
    assert any(abs(f["time"] - 7) < 0.6 for f in r["phrases"])
    assert all(
        2 <= f["time"] < 12 and abs(f["frame"] * 0.04 - f["time"]) <= 0.020001
        for k in ("bands", "beats", "onsets", "phrases")
        for f in r[k]
    )
    json.dumps(r, allow_nan=False)


def _receipt(project="scene.aep", outcome="applied"):
    before = dict(
        target={"layer": 2, "path": ["ADBE Transform Group", "ADBE Opacity"]},
        layerName="hero",
        source=3,
        signature=[["ADBE Opacity", "Opacity", 1]],
        value=15,
        keys=[],
    )
    after = dict(before, value=60)
    result = dict(
        ok=True,
        state=dict(project=project, revision=20, compId=4),
        outcome=outcome,
        step=0.04,
        compName="C",
        beforeRows=[before],
        afterRows=[after],
    )
    return history.record(
        result, "Test", [{"op": "set"}, {"op": "expression", "source": "private formula"}], [1]
    )


def test_edit_history_private_integrity_and_conflict_checks(monkeypatch):
    result = _receipt()
    key = result["history"]["id"]
    assert result["history"]["reversible"] == [0] and "beforeRows" not in result
    assert history.history(history.History(comp_id=4))["receipts"][0]["untracked"] == [1]
    assert history.history(history.History(comp_id=3))["receipts"] == []
    stored = history.history(history.History(receipt_id=key))
    assert "private formula" not in json.dumps(stored)
    assert stored["entries"][0]["before"]["value"] == 15
    with pytest.raises(ValueError, match="selection"):
        history.restore(
            None,
            history.Restore(
                receipt_id=key,
                indices=[0],
                expected={"receipt": key, "indices": [1], "state": {"revision": 1}},
            ),
        )
    with pytest.raises(ValueError):
        history.restore(None, history.Restore(receipt_id=key, indices=[1]))
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE", "readonly")
    with pytest.raises(runtime.SafetyError):
        history.restore(
            None,
            history.Restore(
                receipt_id=key, indices=[0], expected={"state": 1}, dry_run=False, confirm=True
            ),
        )
    path = history.root() / (key + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="integrity"):
        history.history(history.History(receipt_id=key))
    assert history.history(history.History())["unreadable"] == 1


def test_history_incomplete_work_never_suggests_retry(monkeypatch):
    for args in [dict(project=None), dict(outcome="partial")]:
        rec = _receipt(**args)
        assert rec["history"]["reversible"] == []
        with pytest.raises(ValueError):
            history.restore(None, history.Restore(receipt_id=rec["history"]["id"], indices=[0]))

    def full(*_):
        raise OSError("full")

    monkeypatch.setattr(history, "_store", full)
    failed = _receipt()
    assert failed["ok"] and failed["outcome"] == "applied"
    assert failed["history"]["retrySafe"] is False and failed["history"]["recorded"] is False
    op = dict(op="set", layer=2, path=["x"])
    targets, skipped = history.targets(
        [op, op, dict(op="center_anchor", layer=2), dict(op="expression", layer=3)]
    )
    assert len(targets) == 3 and skipped == [3]


def test_manual_baseline_matches_project_and_detects_tampering(monkeypatch):
    from ae2claude_mcp import authoring

    value = {"v": 1, "file": "test.aep"}

    def read(ae, comp_id, data, script):
        return dict(
            ok=True,
            state=dict(project=value["file"], revision=9, compId=comp_id),
            compName="asset",
            step=0.04,
            rows=[dict(target=data["targets"][0], value=value["v"], keys=[])],
        )

    monkeypatch.setattr(authoring, "_host", read)
    base = history.watch(None, history.Watch(comp_id=9, targets=[dict(layer=3, path=["x"])]))[
        "baseline"
    ]
    assert history.history(history.History())["receipts"] == []
    with pytest.raises(ValueError, match="composition"):
        history.watch(None, history.Watch(comp_id=10, baseline=base))
    q = history.Watch(comp_id=9, baseline=base)
    value["file"] = "another.aep"
    with pytest.raises(ValueError, match="different_project"):
        history.watch(None, q)
    value.update(file="test.aep", v=7)
    report = history.watch(None, q)
    assert report["history"]["reversible"] == [0] and report["outcome"] == "observed"
    p = history.root() / "baselines" / (base + ".json")
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError, match="integrity"):
        history.watch(None, q)


def test_preview_retention_only_removes_generated_files():
    from os import utime

    from ae2claude_mcp.previews import prune_previews

    for name in [
        "review55-notes.html",
        "probe55-test.npy",
        "review55-" + ("a" * 32) + ".json",
        "motion55-" + ("9" * 32) + ".bin",
        "review55-" + ("b" * 32) + ".html",
        "probe55-" + ("d" * 32) + ".npy",
    ]:
        path = review.preview_root() / name
        path.write_bytes(b"file")
        utime(path, (1000000, 1000000))
    assert prune_previews() == 4
    assert sorted(p.name for p in review.preview_root().iterdir()) == [
        "probe55-test.npy",
        "review55-notes.html",
    ]


def test_local_review_no_raw_paths_or_scripts(tmp_path):
    img = pixels.preview(np.ones((14, 16, 4), np.float32))
    row = dict(
        ok=True,
        compId=8,
        point=[2, 3],
        rgba=[1, 0, 0, 1],
        previews=[img],
        candidates=[dict(name="<script>hello</script>", layerId=2, layerPoint=[3, 4], effects=[])],
    )
    result = review.attach("trace_pixel", row)
    packet = json.loads(Path(result["reviewPacket"]).read_text("utf8"))
    assert packet["images"][0]["src"].startswith("data:image/png;base64,")
    assert "previews" not in packet and str(tmp_path) not in json.dumps(packet)
    page = Path(result["reviewPage"]).read_text("utf8")
    assert "default-src 'none'" in page and "<script" not in page and "&lt;script&gt;" in page
    with pytest.raises(ValueError):
        review._thumbnail(tmp_path / "elsewhere.png")
    assert review.attach("invalid", {"ok": True})["ok"]
    assert (
        review.packet("apply_plan", {"state": {"compId": 7}, "history": None, "outcome": "applied"})[
            "compId"
        ]
        == 7
    )


def test_uxp_interface_and_packet(tmp_path):
    engine = shutil.which("bun") or shutil.which("node")
    if not engine:
        pytest.skip("JS runtime required")
    target = review.attach("apply_plan", _receipt())["reviewPacket"]
    output = subprocess.run(
        [engine, str(ROOT / "tests" / "uxp_review55.cjs"), target],
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=30,
    )
    assert output.returncode == 0, output.stderr
    assert json.loads(output.stdout) == {"ok": True, "fixtures": 1, "realHost": False}


def test_packaged_versions():
    import ae_bridge
    from ae2claude_mcp import __version__

    for file in (
        ROOT / ".codex-plugin" / "plugin.json",
        ROOT / "extensions" / "uxp-review" / "manifest.json",
    ):
        assert json.loads(file.read_text("utf8"))["version"] == __version__ == ae_bridge.__version__
    assert operation_contracts()["pixel_probe"]["limits"]["bits"] == [8, 16, 32]
    assert len(api.ACTIONS) >= 12
    assert api.READS == set(api.ACTIONS) - {"restore_properties"}
