"""Offline tests for opt-in AE2Claude 5.6 workflows. Never contact an editor."""
import asyncio
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest

import ae2claude_server as http
from ae2claude_mcp import agent_runtime, impact, receipts, rehearsal, server, shot
from ae2claude_mcp.inspection import motion

OP = dict(op="curve", layer=2, path=["ADBE Transform Group","ADBE Opacity"],
          keys=[{"frame":0,"value":32},{"frame":2,"value":73}])
STATE = dict(project="test.aep", revision=5, rootId=11, activeId=1, compId=1, dirty=False,
             width=6, height=5, step=.04, time=0, duration=2, workArea=[0,2])
WATCH = [{"comp_id":1, "expect":"change", "regions":[[1,1,3,3]], "frames":[0]},
         {"comp_id":2, "expect":"unchanged","frames":[0]}]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("AE2CLAUDE_RECEIPT_DIR", str(tmp_path/"receipts"))
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(tmp_path/"previews"))
    monkeypatch.setenv("AE2CLAUDE_APPROVAL_MODE","auto")


def test_receipt_pending_replay_restart_content_conflict():
    entered, finish = Event(), Event()
    def write():
        entered.set()
        assert finish.wait(8)
        return {"ok":True,"id":56}
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(receipts.once,"stable","script",["a"],write)
        try:
            assert entered.wait(4)
            assert receipts.lookup("stable")["status"] == "in_progress_or_unknown"
            duplicate = receipts.once("stable","script",["a"],pytest.fail)
            assert duplicate["outcome"] == "unknown" and not duplicate["retrySafe"]
            with pytest.raises(ValueError):
                receipts.once("stable","script",["b"],pytest.fail)
        finally:
            finish.set()
        assert result.result()["ok"]
    code = "from ae2claude_mcp.receipts import once;print(once('stable','script',['a'],None)['id'])"
    assert subprocess.check_output([sys.executable,"-B","-c",code]).strip() == b"56"
    assert server.ae_receipt("stable")["result"]["id"] == 56


def test_batch_and_plan_no_repeat():
    with patch.object(agent_runtime, "_execute_normalized", return_value={"ok":True}) as once:
        for i in range(2):
            assert server.ae_batch([{"method":"run_jsx","args":["42"]}],confirm=True,request_id="batch")["ok"]
        once.assert_called_once()
    with patch.object(server,"bridge"), patch.object(shot.authoring,"apply",return_value={"ok":True}) as apply:
        server.ae_apply_plan(1,[OP],False,request_id="plan")
        assert server.ae_apply_plan(1,[OP],False,request_id="plan")["fromReceipt"]
        apply.assert_called_once()
    with pytest.raises(TimeoutError):
        receipts.once("lost","script",{},Mock(side_effect=TimeoutError))
    assert receipts.once("lost","script",{},pytest.fail)["outcome"] == "unknown"
    assert not server.ae_receipt("missing")["retrySafe"]


def test_http_respects_native_execution_gate(monkeypatch):
    native = Mock()
    monkeypatch.setattr(http,"psc",native)
    monkeypatch.setitem(http._TRANSPORT_STATE,"pipe",True)
    native.pipe_acquire.return_value = False
    op = Mock(return_value={"ok":True})
    assert http._serialized(op)()["kind"] == "busy"
    op.assert_not_called()
    native.pipe_acquire.return_value = True
    assert http._serialized(op)()["ok"]
    native.pipe_release.assert_called_once()
    op.side_effect = ValueError
    with pytest.raises(ValueError):
        http._serialized(op)()
    assert native.pipe_release.call_count == 2


def test_discovery_and_pid_routing(monkeypatch):
    session = "c"*32
    item = dict(pid=222,sessionId=session,port=18889)
    fake = SimpleNamespace(health={"transport":"pipe"},get_overview=lambda n:{"project":{"file":"A.aep"}})
    monkeypatch.setenv("AE2CLAUDE_PORT","18889")
    with patch("ae2claude_mcp.local_pipe.discover",return_value=[item]), \
            patch.object(server,"instance_ports",return_value=(18889,)), \
            patch.object(server,"AEBridge",return_value=nullcontext(fake)) as init:
        data = server.ae_instances()
        init.assert_called_once_with(pid=222,expected_session=session)
    target = data["instances"][0]["target"]
    assert target == dict(pid=222,sessionId=session,file="A.aep")
    with patch.object(agent_runtime,"AEBridge") as init:
        agent_runtime.target_bridge(target)
        init.assert_called_once_with(pid=222,expected_session=session)


def test_cross_comp_regions_and_noise(monkeypatch):
    ae = SimpleNamespace(health={"sessionId":"a"*32})
    original = np.zeros((5,6,4),np.uint8)
    original[...,3] = 255
    frames = {1:original.copy(),2:original.copy()}
    def render(client, op, comp_id, times, downsample):
        assert op=="render_frames" and downsample==1
        return {"compId":comp_id,"frames":[dict(time=times[0],width=6,height=5,rgba=frames[comp_id].tobytes())]}
    monkeypatch.setattr(impact,"native",render)
    monkeypatch.setattr(impact,"state",lambda a,i,*f:dict(STATE,compId=i))
    monkeypatch.setattr(impact,"verify",lambda a,s:None)
    monkeypatch.setattr(impact.graph,"dependencies",lambda a,q:{"compositions":[1,2,3],"coverage":{}})
    data = impact.capture(ae,1,WATCH)
    key = data["baseline"]
    assert data["unwatched"] == [3]
    assert impact.compare(ae,key)["results"][0]["status"] == "expected_change_missing"
    frames[1][1,1,0] = 65
    assert impact.compare(ae,key)["ok"]
    frames[1][3,1,2] = 55
    frames[2][0,0,1] = 50
    report = impact.compare(ae,key)
    assert [r["status"] for r in report["results"]] == ["violation","violation"]
    assert report["results"][0]["frames"][0]["outside"] == 1
    seq = [frames[1],original,frames[2],original]
    with patch.object(impact,"_pixels",side_effect=seq):
        review = impact.compare(ae,key)
        assert all(r["status"]=="inconclusive" for r in review["results"])
    ae.health["sessionId"] = "b"*32
    with pytest.raises(ValueError,match="session"):
        impact.compare(ae,key)
    with pytest.raises(ValueError):
        impact.plan(ae,1,[dict(WATCH[0],regions=[[0,0,7,2]])])
    a = original.copy()
    a[...,3] = 0
    b = a.copy()
    b[...,1] = 200
    assert impact.delta(a,b).max()==0 and impact.delta(a,original).max()==255


def test_flash_reversal_detects_pulse_and_reads_only_nearby_keys():
    row = dict(p95MotionPx=0,flow=[0,0],meanDelta=1,changedRatio=1,openedAlphaRatio=0)
    findings = motion.assess([dict(row,lumaJump=1),dict(row,lumaJump=-1)],40)
    reversal = [f for f in findings if f["reason"]=="brightness_reversal"]
    assert reversal == [dict(reason="brightness_reversal",frame=42)]
    if not shutil.which("node"):
        pytest.skip("node for offline JSX test")
    pre = """
    function CompItem(){this.numLayers=1;this.frameDuration=0.04;}
    CompItem.prototype.layer=function(){return {id:2,index:1,name:"pulse",inPoint:1.64,outPoint:1.68,
        enabled:true,property:function(){return {property:function(){return {numKeys:2,
        keyTime:function(i){return i==1?1.64:3;},keyValue:function(i){return 100;}};}};}};};
    var app={project:{itemByID:function(){return new CompItem();}}};
    """
    def js(code,timeout):
        return subprocess.check_output(["node","-e",pre+"console.log("+code+");"],text=True)
    result = motion.flash_sources(SimpleNamespace(run_jsx=js),1,reversal)
    assert result["frames"]==[41]
    assert {c["kind"] for c in result["candidates"]}=={"in","out","opacity"}
    assert len(result["candidates"])==3 and not result["truncated"]


@pytest.mark.parametrize("dirty", [True,False])
def test_rehearsal_writes_only_secondary(tmp_path,monkeypatch,dirty):
    original = tmp_path/"来源.aep"
    original.write_bytes(b"saved original")
    source = dict(pid=101,sessionId="a"*32,file=str(original))
    blank = dict(pid=102,sessionId="b"*32,file="unsaved")
    src,dst = [SimpleNamespace(health=dict(t,features={"sessionGuard":True}),_pipe=(t["pid"],t["sessionId"]))
               for t in (source,blank)]
    left = dict(version="27",build=41,file=str(original),revision=5,active=1,dirty=dirty,root=11,items=12)
    right = dict(left,file="unsaved",revision=1,dirty=False,items=0,active=0)
    peer = {}
    def jsx(ae,code,**kw):
        if code==rehearsal._OPEN:
            assert ae is dst and not right["items"]
            peer.update(file=kw["path"],revision=6,dirty=False,items=12)
            return peer
        return dict(left if ae is src else right)
    def read(ae,comp):
        if ae is src:
            return dict(STATE,project=str(original),dirty=dirty)
        return dict(STATE,project=peer["file"],revision=6)
    def native(pid,sid,op,body,timeout_ms):
        assert dirty and pid==101 and op==3
        claim, dstfile = body.decode().split("\0")
        assert claim==f"5|11|1|1|{original}"
        Path(dstfile).write_bytes(b"unsaved changes")
        return {"ok":True,"sourceUnchanged":True}
    monkeypatch.setattr(rehearsal,"target_bridge",lambda t:nullcontext(src if t==source else dst))
    monkeypatch.setattr(rehearsal,"jsx",jsx)
    monkeypatch.setattr(rehearsal,"state",read)
    monkeypatch.setattr(rehearsal.local_pipe,"exchange",native)
    write = Mock(return_value={"ok":True})
    monkeypatch.setattr(rehearsal.authoring,"apply",write)
    args = (source,blank,1,[OP])
    right["items"]=1
    with pytest.raises(ValueError,match="empty"):
        rehearsal.rehearse(*args)
    right.update(items=0,version="25")
    with pytest.raises(ValueError,match="version"):
        rehearsal.rehearse(*args)
    right.update(version="27")
    expected = rehearsal.rehearse(*args)["expected"]
    opts=dict(expected=expected,dry_run=False,confirm=True,request_id="rehearse")
    result = rehearsal.rehearse(*args,**opts)
    assert result["ok"] and result["sourceUnchanged"]
    assert rehearsal.rehearse(*args,**opts)["fromReceipt"]
    assert [c.args[0] for c in write.call_args_list if not c.args[3]]==[dst]
    assert original.read_bytes()==b"saved original"
    assert Path(result["copyPath"]).read_bytes()==(b"unsaved changes" if dirty else b"saved original")


def test_new_workflows_discoverable():
    for name in ["ae_watch_impact","ae_verify_impact","ae_receipt","ae_rehearse_edit"]:
        assert asyncio.run(server.ae_tools(name))["tools"][0]["name"]==name
