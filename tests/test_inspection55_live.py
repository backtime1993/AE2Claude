"""Opt-in 5.5 black-box acceptance. Requires a dedicated, clean blank host.

Creates a private synthetic AEP and WAV. No renders, user assets or GUI input.
If the host switches projects or an operation fails, leave the session intact.
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
import pytest

from ae2claude_mcp import __version__, authoring, server
from ae2claude_mcp.inspection.api import run
from ae2claude_mcp.inspection.host import jsx, state
from ae_bridge import AEBridge

pytestmark = pytest.mark.skipif(
    os.environ.get("AE2CLAUDE_55_LIVE") != "1", reason="dedicated empty 5.5 host only"
)

_SETUP = r"""
if(p.numItems || p.file || p.dirty || new File(q.file).exists)throw Error("dedicated_empty_project_required");
var c=p.items.addComp("AE2Claude 55 test",320,180,1,2,25);
var base=c.layers.addSolid([0.25,0.5,0.75],"background",320,180,1);
var red=c.layers.addSolid([1,0,0],"red layer",80,60,1);
red.position.setValue([120,80]);
red.property("ADBE Effect Parade").addProperty("ADBE Invert");
var green=c.layers.addSolid([0,1,0],"green 3D",20,20,1);
green.threeDLayer=true;green.position.setValue([160,100,30]);
var cam=c.layers.addCamera("camera",[160,90]);cam.position.setValue([160,90,-400]);
cam.property("ADBE Camera Options Group").property("ADBE Camera Zoom").setValue(400);
var outer=p.items.addComp("nested",320,180,1,4,25);
var child=outer.layers.add(c);child.startTime=.4;child.stretch=150;
var reverse=outer.layers.add(c);reverse.stretch=-100;reverse.startTime=2;
var remapped=outer.layers.add(c);remapped.timeRemapEnabled=true;
remapped.property("ADBE Time Remapping").expression="0.8 + time * 0.25";
var probe=c.layers.addNull();probe.name="sample";probe.enabled=false;
var control=probe.property("ADBE Effect Parade").addProperty("ADBE Point Control").property(1);
control.expression='var a=comp("nested").layer(2); [a.sourceTime(0),a.sourceTime(.4)]';
var reversed=control.valueAtTime(0,false);
if(control.expressionError)throw Error(control.expressionError);
control.expression='thisComp.layer("green 3D").toComp([0,0,0]).slice(0,2)';
probe.opacity.expression='thisComp.layer("red layer").opacity';
var projected=control.valueAtTime(0,false);
if(control.expressionError)throw Error(control.expressionError);
var motion=p.items.addComp("motion",160,100,1,1,25);
var tile=motion.layers.addSolid([1,1,1],"white tile",34,32,1);
tile.position.setValueAtTime(0,[47,46]);tile.position.setValueAtTime(12/25,[71,46]);
var sound=p.items.addComp("metronome",160,100,1,10,25);
var wav=p.importFile(new ImportOptions(new File(q.wav)));
sound.layers.add(wav);
p.renderQueue.items.add(outer);
c.openInViewer();
c.time=.12;
p.save(new File(q.file));
return JSON.stringify({ok:true,comp:c.id,red:red.id,green:green.id,bg:base.id,cam:cam.id,
    outer:outer.id,child:child.id,rev:reverse.id,remap:remapped.id,pt:projected,sourceTimes:reversed,
    probe:probe.id,motion:motion.id,tile:tile.id,sound:sound.id,revision:p.revision,items:p.numItems});
"""


def _wav(file):
    rate = 22050
    wave_data = np.zeros(rate * 10, np.float32)
    t = np.arange(1600) / rate
    for i in range(20):
        start = round((0.15 + 0.5 * i) * rate)
        wave_data[start : start + len(t)] = (
            0.8 * np.sin(2 * np.pi * (110 if i < 10 else 3800) * t) * np.exp(-t * 45)
        )
    with wave.open(str(file), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(np.rint(wave_data * 32767).astype("<i2").tobytes())


def _check_packet(result):
    assert result.get("ok"), str(result)[:256]
    assert "reviewWarning" not in result, result.get("reviewWarning")
    packet = json.loads(Path(result["reviewPacket"]).read_text("utf8"))
    assert packet["status"] == "pending"
    assert packet["rows"] and all(
        img["src"].startswith("data:image/png;base64,") for img in packet["images"]
    )
    page = Path(result["reviewPage"]).read_text("utf8")
    assert "<script" not in page and packet["title"] in page
    return result


def _edit(ae, comp, ops):
    plan = authoring.apply(ae, comp, ops)
    assert plan["ok"], plan
    result = authoring.apply(ae, comp, ops, False, plan["state"])
    return _check_packet(result)


def _clean(ae, file, ids, revision):
    return jsx(
        ae,
        r"""
    if(!p.file||p.file.fsName!==q.file||p.numItems!==q.items||p.revision!==q.revision||
       p.itemByID(q.id).name!=="AE2Claude 55 test"||p.layerByID(q.red).name!=="red layer")
       throw Error("project_changed_during_acceptance");
    var ok=p.close(CloseOptions.DO_NOT_SAVE_CHANGES);
    return JSON.stringify({ok:!!ok});
    """,
        file=str(file),
        id=ids["comp"],
        red=ids["red"],
        items=ids["items"],
        revision=revision,
    )


def _stage(name, data, report, folder):
    report[name] = data
    print(name, json.dumps(data, ensure_ascii=True)[:400], flush=True)
    (folder / "acceptance.json").write_text(json.dumps(report, indent=2), encoding="utf8")


def test_isolated_inspection(monkeypatch):
    port = int(os.environ["AE2CLAUDE_PORT"])
    ae = AEBridge(port=port, timeout=120)
    version = str(ae.run_jsx("app.version"))
    assert version.startswith(os.environ["AE2CLAUDE_EXPECTED_AE_MAJOR"] + ".")
    assert ae.health["bridge_version"] == __version__
    assert ae.health["native"]["automationRevision"] == "native-automation-5.5"
    assert {"pixel_probe", "audio_pcm", "render_changes"} <= set(
        ae.health["features"]["nativeOperations"]
    )
    folder = Path(tempfile.mkdtemp(prefix="inspection55-", dir=os.getenv("AE2CLAUDE_55_TEST_DIR")))
    print("Dedicated acceptance folder", folder, flush=True)
    for name in ("HISTORY", "PREVIEW"):
        monkeypatch.setenv("AE2CLAUDE_" + name + "_ROOT", str(folder / name.lower()))
    report = {}
    file = folder / "isolated.aep"
    _wav(folder / "pulse.wav")
    ids = jsx(ae, _SETUP, file=str(file), wav=str(folder / "pulse.wav"))
    (folder / "fixture.json").write_text(json.dumps(ids), encoding="utf8")
    _stage(
        "host",
        {
            "ae": version,
            "bridge": ae.health["bridge_version"],
            "sha256": ae.health["plugin_artifact"]["sha256"],
        },
        report,
        folder,
    )
    c, red, green, outer = ids["comp"], ids["red"], ids["green"], ids["outer"]
    initial = state(ae, c)

    def read(action, **options):
        return _check_packet(ae.get_inspection(action, options))

    impact = read("dependency_graph", layer_id=green)
    assert c in impact["compositions"] and outer in impact["compositions"]
    assert any(
        x["kind"] == "expression" and x["to"] == "layer:" + str(ids["probe"]) for x in impact["edges"]
    )
    assert impact["renderQueue"] == [1]
    parents = read("dependency_graph", layer_id=ids["probe"], direction="upstream")
    assert any(
        x["kind"] == "camera" and x["from"] == "layer:" + str(ids["cam"]) for x in parents["edges"]
    )
    assert any(
        x["kind"] == "expression"
        and x["from"] == "layer:" + str(red)
        and x["path"][0] == "ADBE Transform Group"
        for x in parents["edges"]
    )
    _stage(
        "dependencies",
        {"comps": len(impact["compositions"]), "links": len(impact["edges"])},
        report,
        folder,
    )
    rev = read("map_time", comp_id=outer, layer_path=[ids["rev"]], frames=[0, 10, 49])
    assert [f["chain"][0]["sourceFrame"] for f in rev["frames"]] == [49, 39, 0]
    assert np.allclose(
        [f["chain"][0]["sourceTime"] for f in rev["frames"][:2]], ids["sourceTimes"], atol=1e-6
    )
    stretch = read("map_time", comp_id=outer, layer_path=[ids["child"], red], frames=[25])
    assert stretch["frames"][0]["chain"][0]["sourceFrame"] == 10
    remap = read("map_time", comp_id=outer, layer_path=[ids["remap"]], frames=[20])["frames"][0][
        "chain"
    ][0]
    assert remap["method"] == "remap-expression" and remap["sourceFrame"] == 25
    _stage("mapping", {"reverseFrames": [49, 39, 0], "stretched": 10, "remapped": 25}, report, folder)
    result = read("project_points", comp_id=c, frame=0, layer_path=[green], points=[[0, 0]])
    assert np.allclose(result["points"][0], ids["pt"], atol=1e-4)
    back = read(
        "project_points", comp_id=c, frame=0, layer_path=[green], points=result["points"], inverse=True
    )
    assert np.allclose(back["points"][0], [0, 0], atol=1e-5)
    nested = read(
        "project_points", comp_id=outer, frame=25, layer_path=[ids["child"], red], points=[[0, 0]]
    )
    assert np.allclose(nested["points"][0], [80, 50], atol=1e-4)
    _stage(
        "camera",
        {"measured": ids["pt"], "projected": result["points"][0], "nested": nested["points"][0]},
        report,
        folder,
    )
    for depth in [8, 16, 32]:
        probe = read(
            "probe_pixels",
            comp_id=c,
            frame=0,
            layer_id=red,
            effect_index=0,
            depth=depth,
            stage="compare",
            roi=[2, 3, 22, 23],
            save_samples=True,
            transform={"source": "ACEScg", "destination": "sRGB - Texture"},
        )
        assert probe["difference"]["changedPixels"] == 400
        assert probe["convertedDifference"]["changedPixels"] == 400
        assert len(probe["previews"]) == 3 and probe["stages"][0]["effectMatchName"] == "ADBE Invert"
        for row, expected in zip(probe["stages"], [[1, 0, 0, 1], [0, 1, 1, 1]]):
            assert np.allclose(row["stats"]["meanRGBA"], expected, atol=0.002)
            assert np.allclose(
                np.load(row["samples"]["path"], allow_pickle=False), expected, atol=0.002
            )
            assert "convertedStats" in row
        _stage(
            f"effect{depth}",
            {"changed": 400, "rgb": [s["stats"]["meanRGBA"] for s in probe["stages"]]},
            report,
            folder,
        )
    for box, rgb in [
        ([55, 30, 160, 120], None),
        ([103, 61, 105, 63], [0, 1, 1]),
        ([9, 9, 11, 11], [0.25, 0.5, 0.75]),
        ([0, 0, 160, 120], None),
        ([120, 70, 121, 71], [0, 1, 1]),
    ]:
        item = read("probe_pixels", comp_id=c, frame=3, roi=box)["stages"][0]
        if rgb:
            assert np.allclose(item["stats"]["meanRGBA"][:3], rgb, atol=0.01)
    traced = read("trace_pixel", comp_id=c, frame=3, x=109, y=70)
    candidate = next(x for x in traced["candidates"] if x["layerId"] == red)
    assert candidate["effects"][0]["maxDelta"] > 0.99 and np.allclose(traced["rgba"], [0, 1, 1, 1])
    _stage(
        "trace",
        {
            "regions": 5,
            "effect": candidate["effects"][0]["matchName"],
            "delta": candidate["effects"][0]["maxDelta"],
        },
        report,
        folder,
    )
    audio = read("analyze_audio", comp_id=ids["sound"], duration=10)
    assert abs(audio["bpm"] - 120) < 2 and 19 <= len(audio["onsets"]) <= 21
    assert {"low", "high"} <= {x["dominantBand"] for x in audio["onsets"]}
    assert any(abs(x["time"] - 5) < 0.6 for x in audio["phrases"])
    _stage(
        "audio",
        {
            "bpm": audio["bpm"],
            "onsets": len(audio["onsets"]),
            "beats": len(audio["beats"]),
            "phrases": len(audio["phrases"]),
        },
        report,
        folder,
    )
    motion_id = ids["motion"]
    opts = dict(comp_id=motion_id, start_frame=0, end_frame=12, track_points=[[30, 30]], loop=True)
    changes = read("video_changes", comp_id=motion_id, ranges=[[0, 12]])
    hot = read("video_changes", comp_id=motion_id, ranges=[[0, 12]], since=changes["token"])
    assert hot["baselineValid"] and hot["changed"] == [False]
    cold = read("analyze_motion", **opts)
    track = cold["tracks"][0]
    assert not track["lostAt"] and np.allclose(track["positions"][-1], [54, 30], atol=0.5), track
    assert len(cold["pairs"]) == 12 and cold["loopPair"] and cold["firstAlphaContours"]["count"] == 1
    assert all(p["registration"].get("inliers", 0) >= 3 for p in cold["pairs"])
    assert np.allclose([p["registration"]["matrix"][0][2] for p in cold["pairs"]], 2, atol=0.2)
    assert np.allclose([p["flow"][0] for p in cold["pairs"]], 2, atol=0.4)
    hot = read("analyze_motion", **opts, since_cache=cold["cache"]["id"])
    assert hot["cache"]["reusedFrames"] == 13 and hot["pairs"] == cold["pairs"]
    for roi in ([8, 8, 99, 96], [20, 20, 66, 66]):
        crop = read("analyze_motion", **opts, roi=roi)
        assert crop["analysisSize"] == [roi[2] - roi[0], roi[3] - roi[1]]
    assert state(ae, c) == initial
    path = ["ADBE Transform Group", "ADBE Opacity"]
    _edit(ae, motion_id, [dict(op="set", layer=ids["tile"], path=path, value=50)])
    invalid = read("video_changes", comp_id=motion_id, ranges=[[0, 12]], since=changes["token"])
    assert invalid["changed"] == [True]
    new = read("analyze_motion", **opts, since_cache=cold["cache"]["id"])
    assert new["cache"]["reusedFrames"] == 0 and new["pairs"] != cold["pairs"]
    _stage(
        "motion",
        {
            "frames": 13,
            "reused": 13,
            "recaptured": 13,
            "lastPoint": track["positions"][-1],
            "registeredPairs": len(cold["pairs"]),
            "flowX": cold["pairs"][0]["flow"][0],
        },
        report,
        folder,
    )
    other = dict(op="set", layer=green, path=path, value=68)
    curve = dict(
        op="curve",
        layer=red,
        path=path,
        keys=[dict(frame=k, value=v) for k, v in [(0, 72), (10, 95), (18, 26)]],
    )
    saved = _edit(ae, c, [curve, other])
    receipt = saved["history"]["id"]
    assert saved["history"]["reversible"] == [0, 1]
    assert read("edit_history", receipt_id=receipt)["entries"][0]["after"]["keys"][1]["value"] == 95
    _edit(ae, c, [{**other, "value": 76}])
    both = run("restore_properties", dict(receipt_id=receipt, indices=[0, 1]), ae=ae)
    assert both["error"] == "property_conflict" and both["conflicts"] == [1]
    args = dict(receipt_id=receipt, indices=[0])
    plan = _check_packet(run("restore_properties", args, ae=ae))
    # Confirm across an independent process. It has only a receipt ID, selection and fresh expected state.
    cmd = [
        sys.executable,
        "-m",
        "ae2claude_mcp.cli",
        "analyze",
        "restore_properties",
        "-",
        "--apply",
        "--confirm",
    ]
    restore = subprocess.run(
        cmd,
        input=json.dumps(dict(args, expected=plan["expected"])),
        text=True,
        capture_output=True,
        encoding="utf8",
        timeout=90,
    )
    assert restore.returncode == 0, restore.stderr or restore.stdout[:500]
    restored = _check_packet(json.loads(restore.stdout))
    assert restored["history"]["reversible"] == [0]
    values = jsx(
        ae,
        "return JSON.stringify({ok:true,n:p.layerByID(q.red).opacity.numKeys,value:p.layerByID(q.green).opacity.value});",
        red=red,
        green=green,
    )
    assert values["n"] == 0 and values["value"] == 76
    revision = restored["state"]["revision"]
    _stage(
        "restore",
        {"conflict": 1, "restored": 0, "preserved": values["value"], "crossProcess": True},
        report,
        folder,
    )
    before_reopen = state(ae, c)
    view = ("project", "compId", "activeId", "time", "workArea")
    assert all(before_reopen[k] == initial[k] for k in view), (initial, before_reopen)
    # A manual edit between explicit reads. Restore key data after an actual save, close and reopen.
    position = ["ADBE Transform Group", "ADBE Position"]
    jsx(
        ae,
        r"""
    if(!p.file||p.file.fsName!==q.file||p.revision!==q.rev)throw Error("fixture_changed");
    var pos=p.layerByID(q.tile).position;
    pos.setValueAtTime(6/25,[52,33]);
    pos.setInterpolationTypeAtKey(2,KeyframeInterpolationType.BEZIER,KeyframeInterpolationType.BEZIER);
    pos.setTemporalEaseAtKey(2,[new KeyframeEase(3,39)],[new KeyframeEase(6,61)]);
    pos.setSpatialTangentsAtKey(2,[-5,-1,0],[2,7,0]);
    if(typeof pos.setLabelAtKey==="function")pos.setLabelAtKey(2,5);
    return JSON.stringify({ok:true});
    """,
        tile=ids["tile"],
        file=str(file),
        rev=revision,
    )
    base = read(
        "watch_properties", comp_id=motion_id, targets=[{"layer": ids["tile"], "path": position}]
    )
    jsx(
        ae,
        r"""
    if(!p.file||p.file.fsName!==q.file||p.itemByID(q.id).name!=="motion")throw Error("fixture_changed");
    var pos=p.layerByID(q.tile).position;pos.removeKey(2);pos.setValueAtTime(.28,[68,63]);
    p.save();
    if(p.dirty||p.file.fsName!==q.file)throw Error("dedicated_save_failed");
    if(!p.close(CloseOptions.DO_NOT_SAVE_CHANGES))throw Error("close_failed");
    if(app.project.file||app.project.dirty||app.project.numItems)throw Error("non_empty_host");
    app.open(new File(q.file));
    return JSON.stringify({ok:app.project.file.fsName===q.file});
    """,
        tile=ids["tile"],
        id=motion_id,
        file=str(file),
    )
    after_reopen = state(ae, c)
    compared = read("watch_properties", comp_id=motion_id, baseline=base["baseline"])
    assert compared["history"]["reversible"] == [0], compared["history"]
    selected = dict(receipt_id=compared["history"]["id"], indices=[0])
    retry = _check_packet(run("restore_properties", selected, ae=ae))
    write = run(
        "restore_properties",
        dict(selected, dry_run=False, expected=retry["expected"], confirm=True),
        ae=ae,
    )
    assert write["ok"], {k: write.get(k) for k in ("error", "outcome", "rollbackVerified")}
    revision = write["state"]["revision"]
    previous = read("edit_history", receipt_id=selected["receipt_id"])["entries"][0]["before"]
    now = read("edit_history", receipt_id=write["history"]["id"])["entries"][0]["after"]
    assert [k["frame"] for k in now["keys"]] == [0, 6, 12]
    for prop in ("stIn", "stOut", "teIn", "teOut", "value"):
        assert np.allclose(previous["keys"][1][prop], now["keys"][1][prop])
    _stage(
        "manual",
        {"savedAndReopened": True, "restoredFrames": [0, 6, 12], "tangentsAndEase": True},
        report,
        folder,
    )

    async def mcp_check():
        tools = await server.ae_tools("光流")
        assert "ae_analyze_motion" in {x["name"] for x in tools["tools"]}
        res = await server.ae_invoke(
            "ae_probe_pixels",
            dict(comp_id=c, frame=0, layer_id=red, effect_index=0, stage="compare", roi=[0, 0, 20, 20]),
        )
        assert [r.type for r in res.content] == ["text", "image", "image", "image"]
        return len(res.content) - 1

    _stage("mcp", {"images": asyncio.run(mcp_check())}, report, folder)
    final = state(ae, c)
    assert all(final[k] == after_reopen[k] for k in view), (after_reopen, final)
    assert all(final[k] == initial[k] for k in ("project", "compId", "workArea"))
    _clean(ae, file, ids, revision)
    assert jsx(ae, "return JSON.stringify({ok:!p.file&&!p.dirty&&!p.numItems});")["ok"]
    _stage("verified", True, report, folder)
