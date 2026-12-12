"""Unbounded raw samples vs the normal-over image observable on an opaque backing."""

import json

import numpy as np
import pytest

from ae2claude_mcp.inspection.pixels import compare, visible_delta


def test_hidden_rgb_and_translucent_rim():
    a = np.array([[[0, 0, 0, 0], [1, 1, 1, 0.5], [0, 0, 0, 0]]], np.float32)
    b = np.array([[[1, 0, 1, 0], [0, 0, 0, 0.5], [0, 0, 0, 0.75]]], np.float32)
    summary, heat = compare(a, b, 0.01)
    assert summary["changedPixels"] == 3
    assert summary["fullyTransparentChanges"] == 1
    assert summary["bboxInRegion"] == [0, 0, 3, 1]
    assert summary["visible"]["bboxInRegion"] == [1, 0, 3, 1]
    assert summary["visible"]["changedPixels"] == 2
    assert summary["visible"]["maxAbs"] == 0.75
    np.testing.assert_array_equal(heat, [[0, 0.5, 0.75]])
    np.testing.assert_array_equal(a[0, 1], [1, 1, 1, 0.5])


def test_visible_hdr_and_invisible_nonfinite():
    a = np.array([[[3, 0, -1, 0.75], [np.inf, 0, 0, 0.5]]], np.float32)
    b = np.array([[[1, 0, -1, 0.75], [np.nan, 0, 0, 0.5]]], np.float32)
    summary, heat = compare(a, b, 1.5)
    assert summary["nonFinite"] == 1 and summary["meanAbs"] == 0.5
    assert summary["changedPixels"] == 1 and summary["visible"]["changedPixels"] == 0
    assert summary["visible"]["bboxInRegion"] is None
    np.testing.assert_array_equal(heat, [[1.5, 0]])
    assert compare(a[:, 1:], b[:, 1:], 0)[0]["meanAbs"] is None
    json.dumps(summary, allow_nan=False)


def test_tiled_difference_matches_full_composite():
    rng = np.random.default_rng(55)
    a, b = rng.uniform(-1, 2, size=(2, 317, 425, 4)).astype(np.float32)
    a[..., 3] = np.clip(a[..., 3], 0, 1)
    b[..., 3] = np.clip(b[..., 3], 0, 1)
    summary, heat = compare(a, b, 0.04)
    aa, bb = a.astype(float), b.astype(float)

    def over(im, bg):
        return im[..., :3] * im[..., 3:] + (1 - im[..., 3:]) * bg

    d = np.maximum.reduce([np.abs(over(aa, n) - over(bb, n)) for n in (0, 0.2, 0.6, 1)])
    np.testing.assert_allclose(heat, d.max(axis=-1), atol=1e-12)
    assert summary["meanAbs"] == pytest.approx(np.abs(aa - bb).mean())
    assert summary["visible"]["changedPixels"] == int((d.max(axis=-1) > 0.04).sum())
    assert float(visible_delta(a[-1, -1], b[-1, -1])) == heat[-1, -1]
