import asyncio
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from pydantic import TypeAdapter, ValidationError
from ae_native_protocol import normalize_request
from ae2claude_mcp import authoring, server
from ae2claude_mcp.previews import _rust_encoder


class VersionFiveTests(TestCase):
    def test_cached_native_artifacts_survive_file_edits_and_changed_pixels(self):
        import base64
        import tempfile
        import zlib
        from pathlib import Path
        from ae2claude_mcp.previews import _native_thumbnail

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "first.png"
            def record(pixel):
                return {"width": 1, "height": 1, "receiptId": "same",
                        "rgbaZlib": base64.b64encode(zlib.compress(bytes(pixel)))}
            tiles = []
            first, _ = _native_thumbnail(record([9, 40, 57, 60]), 431, path, None)
            path.write_bytes(b"modified after capture")
            second, hit = _native_thumbnail(record([9, 40, 57, 60]), 431, path, tiles)
            self.assertTrue(hit)
            self.assertEqual(path.read_bytes(), first.png)
            self.assertEqual(second, first)
            self.assertEqual(tiles[0].getpixel((0, 0)), (9, 40, 57, 60))
            third, _ = _native_thumbnail(record([10, 40, 57, 60]), 431, path, None)
            self.assertNotEqual(third.digest, first.digest)

    def test_plan_rejects_forward_layer_refs_before_dispatch(self):
        ae=Mock()
        with self.assertRaises(ValueError):
            authoring.apply(ae,1,[{"op":"set","layer":"@future","path":["x"],"value":4}])
        ae.run_jsx.assert_not_called()

    def test_curve_units_and_frame_order(self):
        base={"op":"curve","layer":1,"path":["ADBE Opacity"]}
        for keys in ([{"frame":3,"value":0},{"frame":2,"value":4}],
                     [{"frame":3,"value":2,"in_ease":[[1,101]],"out_ease":[[0,10]]}]):
            with self.assertRaises(ValidationError):
                TypeAdapter(authoring.Actions).validate_python([dict(base,keys=keys)])

    def test_native_roi_and_portable_normalization(self):
        refs={"layer":{"id":11}, "operations":[{"action":"get","path":["ADBE Opacity"]}]}
        once=normalize_request("property_batch",refs)
        self.assertEqual(once,normalize_request("property_batch",once))
        with self.assertRaises(ValueError):
            normalize_request("render_frames",{"roi":[12,0,3,1]})
        with self.assertRaises(ValueError):
            normalize_request("render_frames",{"times":[0]*17})

    def test_compact_catalog_retains_full_operation_discovery(self):
        with patch.dict("os.environ",{"AE2CLAUDE_TOOL_PROFILE":"compact"}):
            names=[t.name for t in asyncio.run(server.mcp.list_tools())]
            self.assertIn("ae_apply_plan",names)
            self.assertLessEqual(len(names),18)
            schema=asyncio.run(server.ae_tools("ae_apply_plan"))["tools"][0]["inputSchema"]
            self.assertIn("$defs",schema)
            self.assertIn("Curve",schema["$defs"])

    def test_rust_metric_matches_alpha_compositing(self):
        import numpy as np
        from PIL import Image
        rust=_rust_encoder()
        if not hasattr(rust,"pixel_diff"):self.skipTest("optional Rust extension not installed")
        rng=np.random.default_rng(19)
        a,b=[rng.integers(0,256,(25,32,4),dtype=np.uint8) for _ in range(2)]
        black=Image.new("RGBA",(32,25),(0,0,0,255))
        def over(x):
            rgb=np.asarray(Image.alpha_composite(black,Image.fromarray(x)).convert("RGB"))
            return np.dstack([rgb,x[:,:,3]]).astype("int16")
        diff=np.abs(over(a)-over(b))
        heat,n,s,peak,box=rust.pixel_diff(a.tobytes(),b.tobytes(),32,24)
        self.assertEqual(heat,diff.max(axis=2).astype("uint8").tobytes())
        self.assertEqual((n,s,peak),(int((diff.max(axis=2)>24).sum()),int(diff.sum()),int(diff.max())))
