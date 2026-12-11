"""Opt-in smoke test. Use only a dedicated host with a blank, clean project."""
import json
import os
import tempfile
from pathlib import Path

import pytest

from ae2claude_mcp import checkpoints, frame_review, mobar, server
from ae2claude_mcp.runtime import bridge


@pytest.mark.skipif(os.getenv("AE2CLAUDE_SHOT_TEST") != "1", reason="dedicated blank AE only")
def test_shot_roundtrip(monkeypatch):
    ae = bridge(fresh=True)
    version = str(ae.run_jsx("app.version"))
    assert version.startswith(os.environ["AE2CLAUDE_EXPECTED_AE_MAJOR"] + ".")
    assert ae.project_info()["numItems"] == 0
    root = Path(tempfile.mkdtemp(prefix="ae2-shot-"))
    monkeypatch.setenv("AE2CLAUDE_CHECKPOINT_DIR", str(root/"snapshots"))
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(root/"previews"))
    aep = root/"isolated.aep"
    filename = json.dumps(str(aep))
    setup = json.loads(ae.run_jsx("""(function(file){
        if(app.project.file || app.project.dirty || app.project.numItems || file.exists)
            throw Error("dedicated_empty_project_required");
        var c=app.project.items.addComp("AE2Claude isolated test",640,360,1,2,25);
        var l=c.layers.addSolid([1,0.2,0.1],"test",640,360,1,2);
        c.openInViewer();c.time=0.4;c.workAreaDuration=1;
        var big=app.project.items.addComp("UHD",3840,2160,1,2,24000/1001);
        var u=big.layers.addNull();
        c.openInViewer();
        app.project.save(file);
        return JSON.stringify({comp:c.id,layer:l.id,big:big.id,other:u.id});
    })(new File(%s))""" % filename))
    cid, lid = setup["comp"], setup["layer"]
    path = ["ADBE Transform Group", "ADBE Opacity"]
    op = dict(op="curve", layer=lid, path=path, keys=[dict(frame=0,value=20),dict(frame=25,value=80)])
    try:
        plan = server.ae_edit_shot(cid,[op]).structuredContent
        assert plan["ok"], plan
        receipt = server.ae_edit_shot(cid,[op],expected=plan["expected"],dry_run=False)
        result = receipt.structuredContent
        print(version, result.get("stage"), result.get("error"), result.get("edit"))
        assert result["ok"] and result["visibleChange"], result
        assert len(receipt.content) == 3 and result["workArea"] == [0,2]
        assert result["edit"]["verifiedKeys"] == 2
        assert result["after"]["preview"]["native"]
        fast = server.ae_preview_frames(times=[0,.2,.4,.6,.8,1],comp_id=setup["big"],max_width=960)
        assert fast.structuredContent["previewPlan"]["downsample"] == 4
        assert len(fast.structuredContent["frames"]) == 6
        ntsc = server.ae_set_native_keyframes(setup["other"],path,[{"time":.51,"value":25}],setup["big"],False)
        assert ntsc["ok"] and ntsc["verifiedKeys"]==1 and ntsc["grid"]["snappedFrames"]==[12], ntsc
        assert frame_review.composition_state(ae,cid)["time"] == pytest.approx(.4)
        # A stale plan cannot apply a second time.
        assert not server.ae_edit_shot(cid,[op],expected=plan["expected"],dry_run=False).structuredContent["ok"]
        region = frame_review.capture_frames(ae, times=[0,.4], comp_id=cid, roi=[20,20,120,80], purpose="detail")
        assert region["frames"][0]["previewWidth"] == 100
        snapped = server.ae_set_native_keyframes(lid,path,[{"time":.50,"value":52}],cid,False)
        print("snap",snapped)
        assert snapped["ok"] and snapped["grid"]["snappedFrames"] == [13] and snapped["verifiedKeys"] == 1
        sel = mobar.select(cid,[lid],[dict(layer_id=lid,path=path,keys=[1])])
        assert sel["ok"], sel
        collision = mobar.execute("shift-keys",frames=13,dry_run=True)
        assert not collision["ok"] and collision["outcome"]=="not_started", collision
        guard = mobar.execute("shift-keys",frames=2,dry_run=True)
        assert guard["ok"], guard
        mobar.select(cid,[lid],[dict(layer_id=lid,path=path,keys=[2])])
        changed = mobar.execute("shift-keys",frames=2,expected_guard=guard["guard"])
        assert not changed["ok"] and changed["outcome"] == "not_started", changed
        guard = mobar.execute("shift-keys",frames=2,dry_run=True)
        shifted = mobar.execute("shift-keys",frames=2,expected_guard=guard["guard"])
        assert shifted["ok"], shifted
        rows = ae.get_native_keyframes(lid,path,cid)["keyframes"]
        assert [k["time"]*25 for k in rows] == pytest.approx([0,15,25],abs=.001)
        batch = ae.property_batch({"id":lid},[dict(action="set",path=path,time=.5,value=30)])
        assert batch["ok"] and batch["results"][0]["verifiedFrame"]==13, batch
        deleted = server.ae_apply_plan(cid,[dict(op="curve",layer=lid,path=path,delete_frames=[13])],
                                       dry_run=False,confirm=True)
        assert deleted["ok"] and deleted["verifiedDeletes"]==1, deleted
        assert [k["time"]*25 for k in ae.get_native_keyframes(lid,path,cid)["keyframes"]] == pytest.approx([0,15,25],abs=.001)
        restore = checkpoints.revert_checkpoint(ae,result["checkpoint"]["id"])
        assert restore["ok"] and ae.get_native_keyframes(lid,path,cid)["total"] == 0
        assert frame_review.composition_state(ae,cid)["time"] == pytest.approx(.4)
    finally:
        # Only this exact disposable test project may be closed.
        closed = ae.run_jsx("""(function(file){
            if(!app.project.file || app.project.file.fsName!==file.fsName) return "left_other_project_alone";
            if(!app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES))return "close_failed";
            return "closed";
        })(new File(%s))""" % filename)
        print("cleanup",closed)
        assert closed == "closed" and ae.project_info()["numItems"] == 0
