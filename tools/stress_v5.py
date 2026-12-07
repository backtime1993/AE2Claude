"""Exercise v5 authoring, review and revision guards on a dedicated empty AE host."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ae_bridge import AEBridge
from ae2claude_mcp.authoring import apply, snapshot
from ae2claude_mcp.frame_review import capture_frames, compare_frames
from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ae-major", type=int, choices=(25, 27), required=True)
    parser.add_argument("--rounds", type=int, default=12, choices=range(1, 65))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    port = 18925 if args.ae_major == 25 else 18889
    name = "AE2Claude-accept-" + uuid.uuid4().hex
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {"host": args.ae_major, "rounds": 0, "ok": False}
    elapsed = []
    with AEBridge(port=port) as ae:
        def js(body):
            return json.loads(ae.run_jsx("(function(){"+body+"})()"))
        state = js("return JSON.stringify([app.version,app.project.numItems,!!app.project.file,app.project.dirty]);")
        if not state[0].startswith(str(args.ae_major)+".") or state[1:] != [0,False,False]:
            raise RuntimeError("Requires the selected host and a clean, empty, unsaved project")
        cid = js("var c=app.project.items.addComp("+json.dumps(name)+",960,540,1,2,24);c.openInViewer();return String(c.id);")
        try:
            def ids():
                return js("var c=app.project.itemByID("+str(cid)+"),r=[];for(var i=1;i<=c.numLayers;i++)r.push(c.layer(i).id);return JSON.stringify(r);")
            opacity = ["ADBE Transform Group", "ADBE Opacity"]
            for index in range(args.rounds):
                initial = snapshot(ae,cid)["expected"]
                plan = [{"op":"create","kind":"text","name":"A","text":"PV"+str(index),"ref":"@a"},
                        {"op":"create","kind":"text","name":"B","text":"Review","ref":"@b"},
                        {"op":"layer","layer":"@b","parent":"@a"},
                        {"op":"curve","layer":"@b","path":opacity,"keys":[{"frame":0,"value":100},{"frame":24,"value":20}],"bezier":[.25,.1,.25,1]}]
                start = time.perf_counter()
                assert apply(ae,cid,plan,True,initial)["ok"] and not ids()
                actual = apply(ae,cid,plan,False,initial)
                assert actual["ok"] and len(ids()) == 2
                lid = actual["layerIds"]["@b"]
                assert not apply(ae,cid,plan,False,initial)["ok"] and len(ids()) == 2
                keys = ae.get_native_keyframes_batch([{"layer_id":lid,"path":opacity}],cid)["results"][0]["keyframes"]
                assert [(k["time"],k["value"]) for k in keys] == [(0,100),(1,20)]
                glyph = ae.get_text_outlines(lid,cid)
                assert glyph["ok"] and glyph["contours"]
                settings = dict(comp_id=cid,times=[0,.25,.5,.75,1,1.25],max_width=480,grid_max_side=480)
                exact = capture_frames(ae,**settings)
                native = capture_frames(ae,**settings,native=True,downsample=2)
                repeated = capture_frames(ae,**settings,native=True,downsample=2)
                assert len(exact["frames"]) == len(native["frames"]) == 6
                assert all(x["sha256"]==y["sha256"] for x,y in zip(native["frames"],repeated["frames"]))
                # A missing or wholly transparent result must not pass a self-comparison.
                with Image.open(exact["frames"][0]["path"]) as im:
                    assert im.convert("RGBA").getchannel("A").getextrema()[1] > 0
                with Image.open(native["frames"][0]["path"]) as im:
                    assert im.convert("RGBA").getchannel("A").getextrema()[1] > 0
                check = compare_frames(exact["captureId"],0,"",0,0,exact["frames"][0]["path"])
                assert check["changedPixels"] == 0
                crop = ae._native_request("render_frames",dict(comp_id=cid,times=[0],roi=[32,32,128,96],downsample=1))
                assert crop["ok"] and [crop["frames"][0][key] for key in ("width","height")]==[96,64]
                js("app.executeCommand(16);return 'true';")
                assert not ids()
                report["rounds"] += 1
                elapsed.append(round((time.perf_counter()-start)*1000,2))
            report.update(ok=True,version=state[0],frames=args.rounds*18,medianMs=statistics.median(elapsed),samplesMs=elapsed)
        finally:
            cleanup=js("var p=app.project,c=p.itemByID("+str(cid)+");if(p.file||p.numItems!==1||!c||c.name!=="+json.dumps(name)+")return 'false';p.close(CloseOptions.DO_NOT_SAVE_CHANGES);app.newProject();return JSON.stringify(!app.project.file&&!app.project.dirty&&app.project.numItems===0);")
            report["cleaned"]=cleanup
            args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")
            if not cleanup:raise RuntimeError("Fixture ownership changed; retained the project")
    print(json.dumps(report))

if __name__=="__main__":
    main()
