"""Opt-in ScriptUI integration test. Always runs with an invisible window in a clean host."""

import json
import os
from pathlib import Path

import pytest
from PIL import Image

from ae2claude_mcp import __version__, review
from ae2claude_mcp.inspection.host import jsx
from ae_bridge import AEBridge

pytestmark = pytest.mark.skipif(
    os.getenv("AE2CLAUDE_55_PANEL_LIVE") != "1", reason="dedicated empty ScriptUI host only"
)


def test_scriptui_55(tmp_path, monkeypatch):
    ae = AEBridge(port=int(os.environ["AE2CLAUDE_PORT"]), timeout=120)
    assert ae.health["bridge_version"] == __version__
    version = str(ae.run_jsx("app.version"))
    assert version.startswith(os.environ["AE2CLAUDE_EXPECTED_AE_MAJOR"] + ".")
    script = Path(__file__).resolve().parents[1] / "extensions/review-scriptui/AE2Claude Review.jsx"
    if os.getenv("AE2CLAUDE_55_PANEL_INSTALLED") == "1":
        support = Path(ae.health["plugin_artifact"]["path"]).resolve().parents[1]
        installed = support / "Scripts/ScriptUI Panels" / script.name
        assert installed.read_bytes() == script.read_bytes()
        script = installed
        menu = jsx(
            ae,
            r"""
        return JSON.stringify({ok:!p.file&&!p.dirty&&!p.numItems,
            id:app.findMenuCommandId("AE2Claude Review.jsx")||app.findMenuCommandId("AE2Claude Review"),
            missing:app.findMenuCommandId("__AE2Claude55_no_such_panel_27bc5c8__")});
        """,
        )
        print("Window menu", menu["id"], flush=True)
        # AE also assigns negative IDs to dynamically installed window panels.
        assert menu["missing"] == 0 and menu["id"] != menu["missing"]
    source = script.read_text("utf-8-sig").rstrip()
    assert source.endswith("})(this);")
    source = source.removesuffix("})(this);") + "})(w);"
    assert source.count("win.show()") == 1
    source = source.replace("win.show()", "fail()")
    monkeypatch.setenv("AE2CLAUDE_PREVIEW_ROOT", str(tmp_path))
    paths = []
    sizes = [[36, 20], [110, 76], [77, 19]]
    for i, size in enumerate(sizes):
        img = tmp_path / f"view-{i}.png"
        Image.new("RGBA", size, (240, i * 50, 20, 128)).save(img, "PNG")
        paths.append(str(img))
    result = review.attach(
        "probe_pixels",
        {
            "frame": 10,
            "compId": 123,
            "depth": 32,
            "previews": paths,
            "stages": [
                {
                    "effectMatchName": 'test"\\效果\n2',
                    "width": 4,
                    "height": 4,
                    "stats": {"aboveWhiteRGB": 0, "negativeRGB": 1},
                }
            ]
            * 2,
        },
    )
    file = Path(result["reviewPacket"])
    packet = json.loads(file.read_text("utf8"))
    bad = []
    for i, data in enumerate(
        [
            "({})",
            file.read_text("utf8") + ";",
            '{"constructor":null}',
            json.dumps(dict(packet, images=[{"label": "bad", "src": "file:///does-not-exist"}])),
            json.dumps(
                dict(packet, images=[{"label": "bad", "src": "data:image/png;base64,iVBORw0KGgo="}])
            ),
            json.dumps(dict(packet, status="approved")),
            json.dumps(dict(packet, images=packet["images"] * 2)),
        ]
    ):
        f = tmp_path / f"bad-{i}.json"
        f.write_text(data, encoding="utf8")
        bad.append(str(f))
    files = []
    for path in os.getenv("AE2CLAUDE_55_PANEL_PACKETS", "").split(os.pathsep):
        if path:
            reports = sorted(Path(path).glob("review55-*.json"))
            assert reports
            files.extend(str(f) for f in reports)
    r = jsx(
        ae,
        r"""
if(!p||p.file||p.dirty||p.numItems)throw Error("dedicated_empty_project_required");
var revision=p.revision;
var w=new Window("palette","AE2Claude 5.5 hidden test");
try {
    var panel=
"""
        + source
        + r"""
    var invalid=0,i,j;
    for(i=0;i<q.bad.length;i++) {
        try { panel.load(new File(q.bad[i])); } catch(e){invalid++;}
    }
    var f=panel.latest(new Folder(q.folder));
    var info=panel.load(f);
    var dims=[], images=0;
    for(j=0;j<info.images;j++) dims.push(panel.show(j));
    var label=w.children[5].items[1].text;
    for (i=0; i<q.files.length; i++) {
        var d=panel.load(new File(q.files[i]));
        for(j=0;j<d.images;j++) { panel.show(j); images++; }
    }
    return JSON.stringify({ok:!w.visible&&!p.dirty&&!p.file&&!p.numItems&&p.revision===revision,
        filename:f.name,invalid:invalid,dimensions:dims,info:info,label:label,reports:i,images:images});
} catch(e) {
    return JSON.stringify({ok:false,error:String(e)+" @"+e.line});
} finally {w.close();}
""",
        folder=str(tmp_path),
        files=files,
        bad=bad,
    )
    assert r["invalid"] == len(bad)
    assert r["filename"] == file.name
    assert r["info"] == {"images": 3, "rows": 7, "compId": 123, "title": packet["title"]}
    assert r["dimensions"] == sizes
    assert r["label"] == packet["rows"][1]["label"]
    assert r["reports"] == len(files)
    assert r["images"] == sum(len(json.loads(Path(f).read_text("utf8"))["images"]) for f in files)
    print(version, "ScriptUI", r)
