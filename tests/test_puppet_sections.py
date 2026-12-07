from types import SimpleNamespace

import numpy as np
import pytest

import ae_bridge


@pytest.mark.parametrize("case,width,height", [(39, 83, 24), (51, 78, 174), (151, 17, 177)])
def test_rust_preserves_tied_silhouette_points(case, width, height, monkeypatch):
    module = pytest.importorskip("ae2claude_mcp._puppet_sections")
    y, x = np.mgrid[:height, :width]
    cx, cy = (width - 1) / 2 + 0.25, (height - 1) / 2 - 0.375
    angle = (case % 12) * np.pi / 12
    u = (x - cx) * np.cos(angle) + (y - cy) * np.sin(angle)
    v = -(x - cx) * np.sin(angle) + (y - cy) * np.cos(angle)
    shape = (np.minimum(width * 0.38 - abs(u), height * 0.17 - abs(v))
             if case == 51 else 3 * (1.4 - abs(v)))
    rgba = np.zeros((height, width, 4), np.uint8)
    rgba[:, :, 3] = np.clip(128 + shape * 48, 0, 255)

    class CompItem:
        def renderFramePixels(self, time):
            return rgba

    bridge = object.__new__(ae_bridge.AEBridge)
    bridge.run_jsx = lambda *args, **kwargs: '{"states":[]}'
    selected = []
    def evaluate(code, **kwargs):
        state = {"app": SimpleNamespace(project=SimpleNamespace(activeItem=CompItem()))}
        exec(code, state)
        selected.append(state["indices"] is not None)
        return state["_result"]
    bridge._run_py = evaluate
    results = []
    for path in (None, module.__file__):
        monkeypatch.setattr(ae_bridge, "_puppet_extension_path", lambda: path)
        results.append(bridge._detect_puppet_pin_targets(
            1, (1, 3, 6, 12, 21)[case % 5], 0, (1, 32, 128, 254)[case % 4],
            (0, 1, 11)[case % 3], (0.25, 0.75, 1.5)[case % 3], "forward",
        ))
    assert selected == [False, True]
    assert results[0] == results[1]
