"""Opt-in HDR, nested edge and sparse-transfer acceptance. Dedicated clean AE only."""

import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from ae2claude_mcp import __version__
from ae2claude_mcp.inspection.host import jsx
from ae_bridge import AEBridge

pytestmark = pytest.mark.skipif(
    os.getenv("AE2CLAUDE_55_PRECISION_LIVE") != "1", reason="dedicated blank high-precision host only"
)

_SETUP = r"""
if(p.file||p.numItems||p.dirty||new File(q.file).exists)throw Error('need dedicated blank project');
var depth=p.bitsPerChannel;
p.bitsPerChannel=32;
var c=p.items.addComp("AE2Claude 55 HDR",320,180,1,2,25);
var a=c.layers.addSolid([.5,.25,.125],"HDR test",160,90,1);
var fx=a.property("ADBE Effect Parade");
fx.addProperty("ADBE Exposure2").property("ADBE Exposure2-0003").setValue(4);
fx.addProperty("ADBE Invert");
fx.addProperty("ADBE Exposure2").property("ADBE Exposure2-0003").setValue(-1);
var nc=p.items.addComp("AE2Claude 55 parent",480,270,1,3,25);
var layer=nc.layers.add(c);
layer.startTime=.4;layer.stretch=150;
var child=layer.id;
// A transparent card and deliberately mismatched one-pixel rim. Do not use any external file or font.
var plate=p.items.addComp("Plate",320,180,1,2,25);
function shape(name,color,vertices,opacity){
    var s=plate.layers.addSolid(color,name,320,180,1);
    var m=s.property("ADBE Mask Parade").addProperty("ADBE Mask Atom");
    var outline=new Shape();outline.vertices=vertices;outline.closed=true;
    m.property("ADBE Mask Shape").setValue(outline);
    s.opacity.setValue(opacity);
    return s;
}
shape("White rim",[1,1,1],[[60,58],[78,40],[260,40],[260,122],[242,140],[60,140]],50);
shape("Plate",[.04,.12,.23],[[61,59],[79,41],[259,41],[259,121],[241,139],[61,139]],100);
shape("Mark 1",[.25,.89,.79],[[86,108],[109,68],[124,68],[101,108]],100);
shape("Mark 2",[.41,.55,.98],[[109,108],[132,68],[147,68],[124,108]],100);
shape("Mark 3",[.8,.89,.97],[[132,108],[155,68],[170,68],[147,108]],100);
shape("Bar 1",[.8,.89,.97],[[184,76],[233,76],[233,81],[184,81]],100);
shape("Bar 2",[.27,.43,.65],[[184,88],[218,88],[218,92],[184,92]],100);
shape("Bar 3",[.27,.43,.65],[[184,98],[207,98],[207,102],[184,102]],100);
var rim=p.items.addComp("Edge review",320,180,1,2,25);
rim.layers.addSolid([.2,.27,.31],"background",320,180,1);
var card=rim.layers.add(plate);
card.property("ADBE Effect Parade").addProperty("ADBE Invert");
var m=p.items.addComp("Sparse motion",320,180,1,2,25);
m.layers.add(plate);
var l=m.layers.addSolid([.2,.8,.6],"short overlay",120,50,1);
l.inPoint=.4;l.outPoint=.6;
for(var j=8;j<=16;j+=2)l.opacity.setValueAtTime(j/25,j===12?50:10);
p.save(new File(q.file));
return JSON.stringify({ok:!p.dirty,depth:depth,c:c.id,a:a.id,outer:nc.id,child:child,
    rim:rim.id,card:card.id,plate:plate.id,motion:m.id,overlay:l.id,items:p.numItems,revision:p.revision});
"""

_GUARD = r"""
if(!p.file||p.file.fsName!==q.file||p.numItems!==q.items||p.revision!==q.revision||
   p.itemByID(q.c).name!=="AE2Claude 55 HDR"||p.layerByID(q.overlay).name!=="short overlay"||
   p.bitsPerChannel!==32)throw Error("unexpected fixture state");
"""


def test_precision_55(monkeypatch):
    ae = AEBridge(port=int(os.environ["AE2CLAUDE_PORT"]), timeout=120)
    version = str(ae.run_jsx("app.version"))
    assert version.startswith(os.environ["AE2CLAUDE_EXPECTED_AE_MAJOR"] + ".")
    assert ae.health["bridge_version"] == __version__
    remote = ae.health["features"].get("frameDigest") == "sha256-size-rgba/1"
    assert remote, "reload the matching 5.5 frame transport before this acceptance run"
    folder = Path(tempfile.mkdtemp(prefix="precision55-", dir=os.getenv("AE2CLAUDE_55_TEST_DIR")))
    print("Dedicated precision folder", folder, flush=True)
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(folder / "preview"))
    file = folder / "synthetic.aep"
    d = jsx(ae, _SETUP, file=str(file))
    d["file"] = str(file)
    (folder / "fixture.json").write_text(json.dumps(d), encoding="utf8")
    result = {
        "ae": version,
        "bridge": __version__,
        "sha256": ae.health["plugin_artifact"]["sha256"],
        "remote": remote,
    }

    def read(action, **kwargs):
        r = ae.get_inspection(action, kwargs)
        assert r["ok"] and Path(r["reviewPacket"]).is_file()
        return r

    stages = []
    for i in range(3):
        probe = read(
            "probe_pixels",
            comp_id=d["c"],
            layer_id=d["a"],
            frame=10,
            stage="compare",
            effect_index=i,
            depth=32,
            roi=[1, 1, 17, 17],
            save_samples=True,
            transform={"source": "ACEScg", "destination": "ACES2065-1"},
        )
        assert probe["projectColor"]["bitsPerChannel"] == 32
        rows = probe["stages"]
        for row in rows:
            raw = np.load(row["samples"]["path"], allow_pickle=False)
            assert raw.shape == (16, 16, 4) and raw.dtype == np.float32
            np.testing.assert_allclose(raw[0, 0], row["stats"]["meanRGBA"], atol=0.0001)
            assert row["convertedStats"]["meanRGBA"][3] == 1
        if stages:
            np.testing.assert_allclose(stages[-1][1], rows[0]["stats"]["meanRGBA"], atol=0.0001)
        stages.append([r["stats"]["meanRGBA"] for r in rows])
        if i == 1:
            assert rows[0]["stats"]["aboveWhiteRGB"] == 256 and rows[1]["stats"]["negativeRGB"] == 256
            assert rows[0]["stats"]["meanRGBA"][0] > 1 and rows[1]["stats"]["meanRGBA"][0] < 0
    nested = read("trace_pixel", comp_id=d["outer"], frame=25, x=240, y=135)
    assert nested["candidates"][0]["sourceFrame"] == 10
    target = nested["candidates"][1]
    assert target["layerPath"] == [d["child"], d["a"]]
    assert [e["matchName"] for e in target["effects"]] == [
        "ADBE Exposure2",
        "ADBE Invert",
        "ADBE Exposure2",
    ]
    np.testing.assert_allclose(nested["rgba"], stages[-1][1], atol=0.0001)
    result["precision"] = {
        "inputRed": stages[1][0][0],
        "invertedRed": stages[1][1][0],
        "stages": 3,
        "sourceFrame": 10,
        "convertedAlpha": 1,
    }
    print("precision", result["precision"], flush=True)

    plate = read(
        "probe_pixels", comp_id=d["rim"], layer_id=d["card"], frame=0, stage="compare", effect_index=0
    )
    edge = [r["stats"]["edgeCandidates"] for r in plate["stages"]]
    hint = read("trace_pixel", comp_id=d["rim"], frame=0, x=160, y=40, radius=30)
    source = hint["candidates"][0]
    assert source["layerId"] == d["card"] and source["sourceId"] == d["plate"]
    e = source["effects"][0]
    print("edge evidence", edge, e, flush=True)
    assert edge[0]["white"] > 250 and edge[1]["black"] > 250
    assert (e["edgeBefore"], e["edgeAfter"]) == ("white", "black")
    assert e["visibleMaxDelta"] == pytest.approx(0.5, abs=0.01)
    raw = plate["difference"]
    assert raw["fullyTransparentChanges"] > 0
    visible = raw["visible"]
    assert 0 < visible["changedPixels"] < raw["changedPixels"]
    assert visible["bboxInRegion"][0] > 0 and visible["bboxInRegion"][2] < 320
    with Image.open(plate["previews"][-1]) as heat:
        assert heat.getpixel((0, 0)) == (0, 0, 0)
        assert 115 <= heat.getpixel((160, 40))[0] <= 140
    result["difference"] = {
        "raw": raw["changedPixels"],
        "visible": visible["changedPixels"],
        "hidden": raw["fullyTransparentChanges"],
        "bounds": visible["bboxInRegion"],
    }
    print("difference", result["difference"], flush=True)
    assert source["edgeHint"] == "black" and any(len(x["layerPath"]) == 2 for x in hint["candidates"])
    result["edges"] = {
        "white": edge[0]["white"],
        "black": edge[1]["black"],
        "point": [160, 40],
        "before": e["edgeBefore"],
        "after": e["edgeAfter"],
    }
    # Keep only the synthetic report. This checks the same packet used by both in-host viewers.
    (folder / "sample.json").write_bytes(Path(plate["reviewPacket"]).read_bytes())
    (folder / "sample.html").write_bytes(Path(plate["reviewPage"]).read_bytes())
    opts = dict(
        comp_id=d["motion"],
        start_frame=0,
        end_frame=24,
        max_side=240,
        loop=True,
        track_points=[[78, 40]],
    )
    original = read("analyze_motion", **opts)
    edit = jsx(
        ae,
        _GUARD
        + r"""
    var v=p.layerByID(q.overlay).opacity;
    if(v.numKeys!==5||Math.abs(v.keyTime(3)-12/25)>1e-6)throw Error("unexpected key time");
    v.setValueAtKey(3,96);
    for(var k=1;k<=v.numKeys;k++){
        if(Math.abs(v.keyTime(k)*25-(6+2*k))>1e-6 || v.keyValue(k)!==(k===3?96:10))
            throw Error("key verification failed");
    }
    return JSON.stringify({ok:true,revision:p.revision});
    """,
        **d,
    )
    d.update(revision=edit["revision"])
    (folder / "fixture.json").write_text(json.dumps(d), encoding="utf8")
    part = read("analyze_motion", **opts, since_cache=original["cache"]["id"])
    all_frames = read("analyze_motion", **opts, use_cache=False)
    for k in ("pairs", "tracks", "findings", "loopPair", "firstAlphaContours", "lastAlphaContours"):
        assert part[k] == all_frames[k], k
    cache = part["cache"]
    print("incremental", cache, flush=True)
    assert cache["changedRanges"] == [[11, 13]] and cache["reusedPairs"] == 20
    if remote:
        assert cache["reusedFrames"] == 22 and cache["capturedFrames"] == [11, 12, 13]
        assert cache["timestampHits"] + cache["digestHits"] == 22
    hot = read("analyze_motion", **opts, since_cache=cache["id"])
    assert hot["cache"]["timestampHits"] == 25 and hot["cache"]["changedRanges"] == []
    result["incremental"] = {k: v for k, v in cache.items() if k not in ("id", "baseline")}
    result["incremental"]["fullRecomputeEqual"] = True
    result["incremental"]["hotFrames"] = hot["cache"]["timestampHits"]
    cleaned = jsx(
        ae,
        _GUARD
        + r"""
    p.bitsPerChannel=q.depth;
    var closed=p.close(CloseOptions.DO_NOT_SAVE_CHANGES),a=app.project;
    return JSON.stringify({ok:closed&&!a.file&&!a.dirty&&!a.numItems,depth:a.bitsPerChannel});
    """,
        **d,
    )
    assert cleaned["depth"] == d["depth"]
    result["cleaned"] = True
    (folder / "precision.json").write_text(json.dumps(result, indent=2), encoding="utf8")
