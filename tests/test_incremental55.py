"""Validate the two independent motion cache checks and edge evidence."""

import json
import zlib
from types import SimpleNamespace

import numpy as np
import pytest

import ae2claude_server as bridge
from ae2claude_mcp.inspection import motion, pixels, trace
from ae_native_protocol import frame_digest, normalize_request


@pytest.mark.parametrize(
    "bad", [[], "a" * 64, [0], [None], ["a" * 63], ["A" * 64], ["g" * 64], ["a" * 64] * 2]
)
def test_frame_identity_shape(bad):
    with pytest.raises(ValueError):
        normalize_request("render_frames", {"times": [0], "known_hashes": bad})
    raw = bytes(64)
    assert frame_digest(4, 4, raw) != frame_digest(2, 8, raw)
    with pytest.raises(ValueError):
        frame_digest(2, 7, raw)


def test_digest_transport_and_neighbor_invalidation(monkeypatch, tmp_path):
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(tmp_path))
    meta = dict(project="Synthetic", compId=8, width=48, height=32, step=0.04, duration=2, revision=0)
    monkeypatch.setattr(motion, "state", lambda *args: meta.copy())
    monkeypatch.setattr(motion, "verify", lambda ae, s: None)
    expected = np.zeros((50, 32, 48, 4), np.uint8)
    expected[:, 5:26, 4:20, :] = 255
    requests, transfer, compressed = [], [], []
    encode = zlib.compress

    # Count the bytes that actually reach the server compressor.
    def compress(data, level):
        if isinstance(data, bytes) and len(data) == 48 * 32 * 4:
            compressed.append(len(data))
        return encode(data, level)

    monkeypatch.setattr(zlib, "compress", compress)

    def frames(comp_id, times, display, downsample, layer_id, roi):
        assert comp_id == 8 and not display and layer_id == 0 and not roi
        ids = [round(t / 0.04) for t in times]
        requests.extend(ids)
        return dict(
            ok=True,
            compId=8,
            frames=[
                dict(time=t, width=48, height=32, rgba=expected[i].tobytes())
                for t, i in zip(times, ids)
            ],
        )

    dirty = set(range(50))

    def changes(comp_id, ranges, stamp):
        return dict(ok=True, stamp=[1, 2, 3, 4], changed=[round(t / 0.04) in dirty for t, _ in ranges])

    monkeypatch.setattr(
        bridge, "psc", SimpleNamespace(native_render_frames=frames, native_render_changes=changes)
    )
    monkeypatch.setattr(bridge, "_VIDEO_STAMPS", {})

    def issue(op, params):
        req = normalize_request(op, params)
        result = bridge._execute_native(dict(operation=op, arguments=req))
        assert result["ok"], result
        if op == "render_frames":
            transfer.extend(
                round(row["time"] / 0.04) for row in result["result"]["frames"] if "rgbaZlib" in row
            )
        return result["result"]

    health = {
        "sessionId": "synthetic",
        "features": {
            "nativeOperations": ["render_changes", "render_frames"],
            "frameDigest": "sha256-size-rgba/1",
        },
    }
    ae = SimpleNamespace(health=health, _native_request=issue)

    def read(last=None, use=True):
        requests.clear()
        transfer.clear()
        compressed.clear()
        return motion.analyze(
            ae,
            motion.Motion(
                comp_id=8,
                start_frame=3,
                end_frame=27,
                loop=True,
                use_cache=use,
                since_cache=last["cache"]["id"] if last else None,
            ),
        )

    first = read()
    assert len(transfer) == 25 and len(compressed) == 25 and first["cache"]["changedRanges"] is None
    expected[14:17, 5:20, 8:12, :] = 0
    part = read(first)
    assert len(requests) == 25 and transfer == [14, 15, 16] and len(compressed) == 3
    assert part["cache"]["reusedPairs"] == 20 and part["cache"]["digestHits"] == 22
    assert part["cache"]["changedRanges"] == [[14, 16]]
    fresh = read(use=False)
    for k in ("pairs", "findings", "loopPair", "firstAlphaContours", "lastAlphaContours"):
        assert part[k] == fresh[k]
    dirty.clear()
    hot = read(part)
    assert not requests and not transfer and not compressed
    assert hot["cache"]["timestampHits"] == 25 and hot["cache"]["changedRanges"] == []
    dirty.update([3, 5, 6, 27])
    expected[[3, 6, 27], 1:2, 1:2, :] = 255
    edges = read(hot)
    assert requests == [3, 5, 6, 27] and transfer == [3, 6, 27]
    assert edges["cache"]["changedRanges"] == [[3, 3], [6, 6], [27, 27]]
    assert edges["cache"]["reusedPairs"] == 20 and edges["cache"]["timestampHits"] == 21
    assert edges["loopPair"] == read(use=False)["loopPair"]
    # A server without the optional digest transport still reuses matching pairs locally.
    del health["features"]["frameDigest"]
    fallback = read(edges)
    assert transfer == [3, 5, 6, 27] and fallback["cache"]["reusedPairs"] == 24
    assert fallback["cache"]["changedRanges"] == [] and fallback["cache"]["digestHits"] == 0
    assert json.dumps(fallback, allow_nan=False)


def test_wrong_digest_never_reuses_a_frame(monkeypatch):
    monkeypatch.setattr(
        motion,
        "native",
        lambda *a, **kw: {
            "compId": 1,
            "frames": [{"time": 0, "width": 8, "height": 8, "unchangedSha256": "a" * 64}],
        },
    )
    ae = SimpleNamespace(health={"features": {"frameDigest": "sha256-size-rgba/1"}})
    for reuse in (True, False):
        with pytest.raises(ValueError, match="confirmation"):
            motion._frames(
                ae,
                {"compId": 1, "width": 8, "height": 8, "step": 0.04},
                [0],
                0,
                None,
                1,
                np.zeros((1, 8, 8, 4), np.uint8),
                ["b" * 64],
                reuse,
            )


def test_partial_alpha_edge_needs_opaque_contrast(monkeypatch):
    a = np.zeros((6, 9, 4), np.float32)
    a[2:4, 2:4] = [0.2, 0.15, 0.3, 1]
    a[2:4, 6:8] = [1, 1, 1, 1]
    a[1, 2] = [1, 1, 1, 0.5]
    a[1, 3] = [0.99, 0.99, 0.99, 0]
    a[1, 6] = [0, 0, 0, 0.5]
    a[1, 7] = [1, 1, 1, 0.5]
    a[2, 1] = [1, 0.6, 0.5, 0.4]
    a[0, 0] = [1, 1, 1, 0.5]
    a[5, 8] = [float("nan"), 1, 1, 0.5]
    info = pixels.stats(a)
    assert info["nonFinite"] == 1
    e = info["edgeCandidates"]
    assert (e["white"], e["black"]) == (1, 1)
    assert e["examplesXY"] == {"white": [[2, 1]], "black": [[6, 1]]}

    def sample(*args, roi, **kw):
        x, y, r, b = roi
        return a[y:b, x:r].copy(), {}

    monkeypatch.setattr(trace, "fetch", sample)
    for x, y, hint in [(2, 1, "white"), (6, 1, "black"), (0, 0, None), (7, 1, None)]:
        value, meta = trace._point(None, 1, 0, x, y, 9, 6)
        assert np.allclose(value, a[y, x]) and meta["edgeHint"] == hint


def test_host_timeout_never_repeated_for_edge(monkeypatch):
    calls = []

    def reject(*a, **kw):
        calls.append(kw["roi"])
        raise RuntimeError("timeout")

    monkeypatch.setattr(trace, "fetch", reject)
    with pytest.raises(RuntimeError, match="timeout"):
        trace._point(None, 1, 0, 20, 20, 100, 100)
    assert calls == [[19, 19, 22, 22]]
