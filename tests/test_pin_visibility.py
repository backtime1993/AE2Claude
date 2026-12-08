from unittest.mock import Mock, patch

import pytest
from PIL import Image

from pin_cmd import PinPlacer


@pytest.fixture
def pin_viewer(monkeypatch):
    user32 = Mock()
    user32.GetSystemMetrics.return_value = 0
    monkeypatch.setattr("ctypes.windll", Mock(user32=user32), raising=False)
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.delenv("AE2CLAUDE_PIN_DIAGNOSTICS_DIR", raising=False)
    placer = PinPlacer()
    placer.comp_id = 12
    placer.layer_index = 1
    placer.ae_window_rect = lambda: {"center_x": 20, "center_y": 20}
    placer.find_viewer_rect = lambda _: {"left": 0, "top": 0, "right": 40, "bottom": 40}
    placer.jsx = Mock(side_effect=[[{"id": 48, "e": False, "so": False}], True, True, True])
    return placer


@pytest.mark.parametrize("save_diagnostics", [False, True])
def test_disk_output_is_opt_in(pin_viewer, monkeypatch, tmp_path, save_diagnostics):
    visible = Image.new("RGB", (40, 40))
    visible.paste("white", (5, 10, 15, 20))
    hidden = Image.new("RGB", (40, 40))
    if save_diagnostics:
        monkeypatch.setenv("AE2CLAUDE_PIN_DIAGNOSTICS_DIR", str(tmp_path / "debug"))
    with patch("PIL.ImageGrab.grab", side_effect=[visible, hidden]):
        result = pin_viewer.find_layer_on_screen_via_diff(pad=0)
    assert result["pixel_count"] == 100
    assert result["center"] == (9, 14)
    assert len(list(tmp_path.rglob("*.png"))) == (2 if save_diagnostics else 0)
    assert '"id": 48' in pin_viewer.jsx.call_args.args[0]


def test_capture_failure_still_restores_switches(pin_viewer):
    with patch("PIL.ImageGrab.grab", side_effect=OSError("capture failed")):
        with pytest.raises(OSError, match="capture failed"):
            pin_viewer.find_layer_on_screen_via_diff(pad=0)
    assert pin_viewer.jsx.call_count == 3
    assert '"id": 48' in pin_viewer.jsx.call_args.args[0]
