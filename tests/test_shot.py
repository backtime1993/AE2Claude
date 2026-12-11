import asyncio
from contextlib import nullcontext
import json
import subprocess
from unittest.mock import Mock, patch

import pytest

from ae2claude_mcp import authoring, checkpoints, frame_grid, frame_review, mobar, server, shot
from ae2claude_mcp.runtime import SafetyError
from ae2claude_mcp.skill_reports import run_motion_review

PATH = ["ADBE Transform Group", "ADBE Opacity"]
OP = dict(op="curve", layer=2, path=PATH, keys=[{"frame":0,"value":30},{"frame":25,"value":80}])
STATE = dict(project="test.aep", revision=5, activeId=1, compId=1, dirty=False, width=3840,
             height=2160, step=.04, time=0, duration=2, workArea=[0,2])


def test_discovery_and_dry_schema():
    assert "ae_edit_shot" in {t.name for t in asyncio.run(server.mcp.list_tools())}
    schema = asyncio.run(server.ae_tools("ae_edit_shot"))["tools"][0]["inputSchema"]
    assert "Curve" in schema["$defs"] and schema["properties"]["dry_run"]["default"]


@pytest.mark.parametrize("change", [{"file":"another.aep"}, {"revision":2}])
def test_recovery_refuses_switch_before_saving(tmp_path, change):
    path = tmp_path/"original.aep"
    path.write_bytes(b"pending")
    store = checkpoints.CheckpointStore(tmp_path/"copies")
    store.aep_path(str(path),"old").write_bytes(b"old")
    store.write_meta(str(path),"old",{})
    info = dict(file=str(path),revision=1)
    ae = Mock()
    ae.project_info.side_effect = [info,{**info,**change}]
    with pytest.raises(RuntimeError,match="project_changed"):
        checkpoints.revert_checkpoint(ae,"old",store=store)
    ae.run_jsx.assert_not_called()
    assert path.read_bytes() == b"pending"


@pytest.mark.parametrize("info", [dict(skipped=True), dict(includesUnsavedEdits=False)])
def test_exec_does_not_continue_without_protection(info):
    with patch.object(server,"bridge") as b, patch.object(checkpoints,"create_checkpoint",return_value=info):
        with pytest.raises(RuntimeError,match="incomplete"):
            server.ae_exec("noop",checkpoint_label="test",confirm=True)
        b.return_value.__enter__.return_value.run_jsx.assert_not_called()


def test_off_grid_report():
    data = dict(fps=25,compId=1,targets=[dict(layerId=2,path=PATH)])
    rows = [dict(index=i,time=t,inInterpolation=1,outInterpolation=1) for i,t in enumerate([0,.5,1])]
    report = run_motion_review(Mock(side_effect=[data,dict(keyframes=rows)]),{})
    assert report["status"]=="issues" and report["findings"][0]["frame"]==12.5
    assert report["findings"][0]["nearestFrame"]==13


def test_grid_collision_and_failed_readback():
    ae = Mock()
    ae.get_native_snapshot.return_value = dict(composition=dict(id=1,frameRate=25))
    request = dict(comp_id=1,layer_id=2,path=PATH,dry_run=False,keyframes=[dict(time=.5,value=50)])
    with pytest.raises(ValueError,match="off_grid"):
        frame_grid.write_native(ae,request,"strict")
    duplicate = [dict(time=.5,value=50),dict(time=.51,value=60)]
    with pytest.raises(ValueError,match="duplicate"):
        frame_grid.write_native(ae,dict(request,keyframes=duplicate),"snap")
    ae.get_native_keyframes.return_value = dict(ok=True,keyframes=[dict(time=.52,value=70)])
    with pytest.raises(ValueError,match="occupied"):
        frame_grid.write_native(ae,request,"snap")
    ae._native_request.assert_not_called()
    ae.get_native_keyframes.return_value = dict(ok=True,keyframes=[])
    ae._native_request.return_value = dict(ok=True)
    result = frame_grid.write_native(ae,request,"snap")
    assert not result["ok"] and not result["retrySafe"] and result["mismatchFrames"]==[13]
    ae._native_request.assert_called_once()


def test_curve_conflicts_are_preflight_only():
    with pytest.raises(ValueError):
        authoring.validate_operations([OP,OP])
    with pytest.raises(ValueError):
        authoring.validate_operations([dict(OP,delete_frames=[0])])


def test_automatic_preview_budget_and_detail():
    plan = frame_review.preview_plan(3840,2160,6,purpose="motion",available=True)
    assert plan["downsample"]==4 and plan["batchSize"]==6
    assert plan["rawBytesPerFrame"]*6 <= 32*1024**2
    detail = frame_review.preview_plan(3840,2160,8,purpose="detail",roi=[0,0,2400,1600],available=True)
    assert detail["maxWidth"]==2400 and detail["downsample"]==1 and detail["batchSize"]==2
    assert not frame_review.preview_plan(3840,2160,8,purpose="motion",available=False)["native"]
    with pytest.raises(ValueError):
        frame_review.preview_plan(3840,2160,8,purpose="detail",roi=[0,0,100,100],available=False)


def test_shot_requires_authorization(monkeypatch):
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE","readonly")
    with pytest.raises(SafetyError):
        shot.edit_shot(1,[OP],dry_run=False,confirm=True)
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE","auto")
    with pytest.raises(SafetyError):
        shot.edit_shot(1,[dict(OP,delete_frames=[10])],dry_run=False)


def test_shot_stops_after_backup_if_revision_changes(monkeypatch):
    ae = Mock(health={})
    monkeypatch.setattr(shot,"bridge",lambda: nullcontext(ae))
    with patch.object(frame_review,"composition_state",side_effect=[STATE,dict(STATE,revision=6)]), \
         patch.object(authoring,"apply",return_value=dict(ok=True)) as apply, \
         patch.object(shot,"protected_checkpoint",return_value={"revision":5}):
        result = shot.edit_shot(1,[OP],dry_run=False)
        assert not result["ok"] and result["outcome"]=="not_started" and result["stage"]=="checkpoint"
        apply.assert_called_once()
        assert apply.call_args.args[3] is True


def test_shot_reports_partial_without_retry(monkeypatch):
    ae = Mock(health={})
    monkeypatch.setattr(shot,"bridge",lambda: nullcontext(ae))
    with patch.object(frame_review,"composition_state",return_value=STATE), \
         patch.object(authoring,"apply",side_effect=[dict(ok=True),dict(ok=False,error="x",outcome="partial")]) as apply, \
         patch.object(shot,"protected_checkpoint",return_value={"revision":5}), patch.object(shot,"_capture",return_value={}):
        result = shot.edit_shot(1,[OP],dry_run=False)
        assert not result["ok"] and not result["retrySafe"] and result["outcome"]=="partial"
        assert apply.call_count==2 and result["frames"]==[0,12,25]


def test_mobar_host_guards_and_failed_setter():
    harness = """
const vm=require("vm");
const [plan,run,shift,insert]=JSON.parse(require("fs").readFileSync(0,"utf8"));
function CompItem(){}
const c=Object.assign(new CompItem(),{id:11,name:"Test",numLayers:1,time:.4,frameDuration:.04});
const l={id:22,propertyType:2,numProperties:1};
const app={project:{activeItem:c,numItems:1,revision:43},beginUndoGroup(){},endUndoGroup(){}};
const ctx=vm.createContext({app,CompItem,PropertyType:{PROPERTY:1,INDEXED_GROUP:3,NAMED_GROUP:2},
  KeyframeInterpolationType:{LINEAR:1,BEZIER:2},PropertyValueType:{TwoD_SPATIAL:4,ThreeD_SPATIAL:5}});
const exec=code=>JSON.parse(vm.runInContext(code,ctx,{timeout:1000}));
const p={name:"Opacity",matchName:"Opacity",parentProperty:l,propertyType:1,propertyValueType:1,
  canVaryOverTime:true,isTimeVarying:true,valueAtTime:()=>6,numKeys:2,selectedKeys:[1],
  keyTime:i=>i*.2,keyValue:i=>i*10,keyInInterpolationType:()=>1,keyOutInterpolationType:()=>1,
  nearestKeyIndex:t=>Math.round(t/.2),removeKey:()=>{throw Error("unexpected removal")},
  setValueAtTime:()=>{throw Error("mock setter rejected")}};
l.property=()=>p;c.selectedLayers=[l];c.selectedProperties=[p];
const merge=exec(plan),conflict=exec(shift);
c.time=.6;
const guard=exec(plan).guard;
p.name="Scale";p.matchName="Scale";
const changed=exec(run.replace('"GUARD"',JSON.stringify(guard)));
const failed=exec(insert);
console.log(JSON.stringify([merge,conflict,changed,failed]));
"""
    with patch.object(mobar,"_run",side_effect=lambda code:code):
        src=[mobar.execute("align-keys",dry_run=True),
             mobar.execute("align-keys",expected_guard="GUARD",confirm=True),
             mobar.execute("shift-keys",frames=5,dry_run=True),mobar.execute("key-at-cti")]
    out = subprocess.run(["node","-e",harness],input=json.dumps(src),encoding="utf8",capture_output=True,check=True)
    merge,conflict,changed,failed=json.loads(out.stdout)
    assert merge["error"]=="unselected_destination_key" and not conflict["ok"]
    assert conflict["outcome"]=="not_started" and conflict["error"]=="unselected_destination_key"
    assert changed["error"]=="selection_or_project_changed"
    assert failed["error"]=="key_write_failed" and not failed["ok"]
