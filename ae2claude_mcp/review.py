"""Local-only, self-contained review packets. Never export a project path or executable source."""

import base64
import json
import uuid
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from pathlib import Path

from PIL import Image

from .previews import preview_root, prune_if_due

TITLES = {
    "edit_shot": "镜头修改对照",
    "apply_plan": "操作记录",
    "dependency_graph": "工程影响范围",
    "map_time": "跨合成时间",
    "project_points": "屏幕投影",
    "probe_pixels": "精度与效果",
    "trace_pixel": "像素来源",
    "analyze_motion": "连续运动",
    "video_changes": "变化区间",
    "analyze_audio": "节拍与乐句",
    "edit_history": "修改记录",
    "restore_properties": "属性恢复",
    "watch_properties": "手调前后对照",
}

NOTES = {
    "trace_pixel": "实际取样与几何候选需结合判断。折叠变换、遮罩、变形、调整层和三维遮挡都可能改变最终结果。",
    "probe_pixels": "数值保留负值和高光。差异图取黑底、白底上较大的变化，忽略全透明区域的隐藏颜色。描边也可能是有意保留的。",
    "analyze_motion": "区间内每帧均已分析。静帧、闪光、转向或切点可能是有意设计，请结合正常速度播放判断。",
    "analyze_audio": "拍点和乐句来自合成混音的频谱估计，未写入时间线。",
    "dependency_graph": "只解析可静态识别的引用。复杂表达式、未读属性和其他限制请查看完整分析结果。",
    "map_time": "源帧从零开始。帧混合、运动模糊和时间类效果可能额外取样。",
    "project_points": "结果为平面投影。像素特效、裁切和遮挡可能改变可见范围。",
    "video_changes": "根据 AE 的画面变化标记判断是否需要重查。音频需单独检查。",
    "restore_properties": "恢复前先核对选中项和当前状态。后续手动调整会触发冲突保护。",
    "edit_history": "这里只显示本地已记录的操作，结构变化和未支持的属性需单独处理。",
    "watch_properties": "只对照两次读取时选中的属性。中间的操作和操作者不在记录范围内。",
}


def _thumbnail(path):
    p = Path(path).resolve()
    if not p.is_relative_to(preview_root().resolve()) or p.suffix.lower() != ".png":
        raise ValueError("unmanaged preview")
    with Image.open(p) as img:
        img.thumbnail((1100, 760), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.convert("RGBA").save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _clip(value, limit=160):
    return str(value)[:limit]


def packet(action, result):
    r = result
    rows = []
    images = []

    def add(label, value, tone="normal"):
        if len(rows) < 100:
            rows.append({"label": _clip(label, 70), "value": _clip(value), "tone": tone})

    paths = r.get("previews", [])
    labels = []
    edit = r.get("edit", r)
    history = edit.get("history") or {}
    cid = (
        r.get("compId")
        or (r.get("state") or {}).get("compId")
        or (r.get("expected") or {}).get("compId")
    )
    if action in ("edit_shot", "apply_plan", "restore_properties"):
        outcomes = {
            "applied": "已执行",
            "plan": "仅预检",
            "partial": "部分完成",
            "review_pending": "待复核",
        }
        add("执行", outcomes.get(r.get("outcome"), r.get("outcome", "")), "accent")
        if "completed" in edit:
            add("完成操作", edit["completed"])
        if "verifiedKeys" in edit:
            add("关键帧回读", edit["verifiedKeys"])
        if history.get("id"):
            add("修改记录", history["id"])
            add("可局部恢复", len(history.get("reversible", [])))
        if action == "edit_shot":
            paths = [r[stage]["grid"] for stage in ("before", "after") if stage in r]
            labels = ["修改前", "修改后"]
            for c in r.get("comparisons", []):
                add(f"第 {c['frame']} 帧", f"变化 {c['changedRatio']:.2%} · 最大差 {c['maxAbsDiff']}")
    elif action == "analyze_motion":
        add("核对区间", f"{r['startFrame']} – {r['endFrame']} 帧", "accent")
        add("分析分辨率", " × ".join(map(str, r["analysisSize"])))
        add("复用帧数", r["cache"]["reusedFrames"])
        if r["cache"].get("changedRanges") is not None:
            spans = r["cache"]["changedRanges"]
            add("复用相邻帧分析", r["cache"]["reusedPairs"])
            add(
                "发生变化的帧",
                "、".join(str(a) if a == b else f"{a}–{b}" for a, b in spans) or "无",
                "accent",
            )
        for track in r.get("tracks", []):
            lost = track["lostAt"]
            add(
                f"跟踪点 {track['index'] + 1}",
                f"第 {lost} 帧失去特征"
                if lost is not None
                else f"{track['positions'][0]} → {track['positions'][-1]}",
                "warn" if lost is not None else "normal",
            )
        add("待复核", len(r["findings"]))
        labels = ["抽查帧  " + " / ".join(map(str, r["previewFrames"]))]
        reasons = {
            "hold_or_duplicate": "静止或重复",
            "motion_spike": "速度突变",
            "cut_or_flash": "切点或闪光",
            "new_transparent_area": "出现透明区",
            "direction_reversal": "运动反向",
            "brightness_reversal": "明暗反转",
            "possible_loop_seam": "循环接缝",
        }
        for f in r["findings"]:
            add(f"第 {f['frame']} 帧", reasons.get(f["reason"], f["reason"]), "warn")
    elif action == "trace_pixel":
        add("画面坐标", r["point"], "accent")
        add("RGBA", [round(x, 4) for x in r["rgba"]])
        labels = ["追踪区域"]
        edge_names = {"white": "白边候选", "black": "黑边候选", None: "未检出"}
        for c in r["candidates"]:
            add(
                c["name"],
                "层 " + str(c["layerId"]) + " · " + str([round(v, 2) for v in c["layerPoint"]]),
            )
            if c.get("sourceFrame") is not None:
                add("源帧", c["sourceFrame"])
            if c.get("alphaAtPoint") is not None:
                add("取样 Alpha", f"{c['alphaAtPoint']:.5g}")
            if c.get("edgeHint"):
                add("半透明边缘", edge_names[c["edgeHint"]], "warn")
            for effect in c["effects"]:
                if "visibleMaxDelta" in effect:
                    add(effect["name"], f"可见变化 {effect['visibleMaxDelta']:.5g}", "accent")
                else:
                    add(effect["name"], f"最大变化 {effect['maxDelta']:.5g}", "accent")
                a, b = effect.get("edgeBefore"), effect.get("edgeAfter")
                if a != b:
                    add("效果前后", f"{edge_names[a]} → {edge_names[b]}", "warn")
    elif action == "probe_pixels":
        add("取样", f"{r['depth']} 位 · 第 {r['frame']} 帧", "accent")
        labels = ["处理前", "处理后", "差异"] if len(r["stages"]) > 1 else ["取样画面"]
        names = {"before": "处理前", "after": "处理后", "output": "输出"}
        for item in r["stages"]:
            stage = names.get(item.get("stage"), "画面")
            add(
                (stage + "   " + item["effectMatchName"]) if item["effectMatchName"] else stage,
                f"{item['width']} × {item['height']}",
                "accent",
            )
            if "meanRGBA" in item["stats"]:
                add("平均 RGBA", " · ".join(f"{v:.5g}" for v in item["stats"]["meanRGBA"]))
            if "fractionalAlpha" in item["stats"]:
                add("半透明像素", item["stats"]["fractionalAlpha"])
            add("高于白点", item["stats"]["aboveWhiteRGB"])
            add("负色值", item["stats"]["negativeRGB"])
            if item["stats"].get("nonFinite"):
                add("非有限值", item["stats"]["nonFinite"], "warn")
            edges = item["stats"].get("edgeCandidates")
            if edges and (edges["white"] or edges["black"]):
                add("边缘候选像素", f"白 {edges['white']} · 黑 {edges['black']}", "warn")
        if r.get("difference", {}).get("comparable"):
            diff = r["difference"]
            add("原始变化像素", diff["changedPixels"])
            if "visible" in diff:
                add("黑白底可见变化", diff["visible"]["changedPixels"], "accent")
                add("全透明区域变化", diff["fullyTransparentChanges"])
            if "visible" in r.get("convertedDifference", {}):
                add("转换后可见变化", r["convertedDifference"]["visible"]["changedPixels"])
        elif "difference" in r:
            add("逐像素比较", "前后尺寸不同", "warn")
        if r.get("transform"):
            add("显示转换", r["transform"]["source"] + " → " + r["transform"]["destination"])
    elif action == "analyze_audio":
        add("估算速度", str(r["bpm"]) + " BPM" if r["bpm"] else "无稳定节拍", "accent")
        add("起音 / 节拍", f"{len(r['onsets'])} / {len(r['beats'])}")
        for f in r["phrases"]:
            add("候选乐句", f"第 {f['frame']} 帧 · {f['time']:.2f} 秒")
        for f in r["beats"]:
            add(f"第 {f['frame']} 帧", "匹配起音" if f["onsetAligned"] else "估算拍点")
    elif action == "dependency_graph":
        add("关联对象", len(r["nodes"]), "accent")
        add("未解析引用", len(r["coverage"]["unresolved"]))
        if r["coverage"]["truncated"]:
            add("覆盖范围", "扫描受限，结果可能不完整", "warn")
        for n in r["nodes"]:
            if n["kind"] == "comp":
                add("合成 " + str(n["id"]), n["name"])
            elif n["kind"] == "renderQueue":
                add("渲染队列 " + str(n["index"]), n["name"], "accent")
    elif action == "map_time":
        for f in r["frames"]:
            value = " → ".join(
                str(x["sourceFrame"]) if x["sourceFrame"] is not None else x["sourceKind"]
                for x in f["chain"]
            )
            add(
                f"第 {f['frame']} 帧",
                value if f["status"] == "resolved" else value + " · " + f["status"],
                "normal" if f["status"] == "resolved" else "warn",
            )
    elif action == "project_points":
        add("屏幕范围", r["bounds"], "accent")
        for pt in r["points"]:
            add("坐标", pt)
    elif action == "video_changes":
        for span, changed in zip(r["ranges"], r["changed"]):
            add(f"{span[0]} – {span[1]} 帧", "需要复查" if changed else "未变化")
    elif action == "watch_properties":
        add("对照基准", r["baseline"], "accent")
        if r.get("properties"):
            for row in r["properties"]:
                add(str(row["target"]["path"][-1]), row["reason"] or "已记录")
        if history.get("id"):
            add("修改记录", history["id"])
            add("可局部恢复", len(history["reversible"]))
    elif action == "edit_history":
        for row in r.get("receipts", [r]):
            add(row["name"], row.get("id", ""))
        for e in r.get("entries", []):
            add(
                str(e["before"]["target"]["path"][-1]), "可局部恢复" if e["restorable"] else e["reason"]
            )
    for i, path in enumerate(paths[:3]):
        images.append({"label": labels[i] if i < len(labels) else "预览", "src": _thumbnail(path)})
    return {
        "format": "ae2claude-review/1",
        "title": TITLES[action],
        "created": datetime.now(timezone.utc).isoformat(),
        "compId": cid,
        "action": action,
        "rows": rows,
        "images": images,
        "status": "pending",
        "note": NOTES.get(action, "抽查结果仍需人工确认。"),
    }


def standalone(payload):
    """Render generated report data as a self-contained, script-free review page."""

    def esc(value):
        return escape(str(value), quote=True)

    rows = "".join(
        f'<div><dt>{esc(r["label"])}</dt><dd class="{esc(r["tone"])}">{esc(r["value"])}</dd></div>'
        for r in payload["rows"]
    )
    tabs, images, rules = [], [], []
    for i, image in enumerate(payload["images"]):
        checked = " checked" if not i else ""
        label = esc(image["label"])
        tabs.append(
            f'<input type="radio" name="v" id="v{i}"{checked}><label for="v{i}">{label}</label>'
        )
        images.append(f'<img id="img{i}" alt="{label}" src="{esc(image["src"])}">')
        rules.append(f"#v{i}:checked~#img{i}{{display:block}}")
    comp = f"合成 {esc(payload['compId'])} · " if payload["compId"] else ""
    title = esc(payload["title"])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} · AE2Claude</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#15171b;color:#e9ecf3;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif}}
main{{max-width:1024px;padding:clamp(16px,4vw,44px);margin:auto}}header,dl div{{display:flex;justify-content:space-between;gap:12px}}
header{{padding-bottom:18px;border-bottom:1px solid #393c45}}b,.accent{{color:#97e3ca}}
h1{{font-size:clamp(21px,4vw,32px);margin:24px 0 4px}}aside,dt,footer{{color:#acb3c2}}aside,footer{{font-size:13px}}
section{{margin:24px 0 0}}input{{opacity:0;width:1px;height:1px;position:absolute}}
label{{display:inline-block;padding:6px 14px;border-radius:5px;margin:0 8px 10px 0;background:#30343d;cursor:pointer}}
input:checked+label{{background:#97e3ca;color:#142721}}input:focus-visible+label{{outline:2px solid white}}
img{{display:none;background:#0b0c10;max-height:66vh;width:100%;object-fit:contain;border-radius:6px}}
dl{{border-radius:8px;background:#20232a;padding:0 18px;margin:22px 0 16px}}dl div{{padding:12px 0;border-bottom:1px solid #30343d}}
dl div:last-child{{border:0}}dt,dd{{overflow-wrap:anywhere}}dd{{margin:0;max-width:65%;text-align:right;font-variant-numeric:tabular-nums}}
.warn{{color:#ffc57c}}{"".join(rules)}
</style></head><body><main><header><strong>AE2Claude <b>5.5</b></strong><span>本地复核 · 待确认</span></header>
<h1>{title}</h1><aside>{comp}{esc(payload["created"][:19].replace("T", " "))} UTC</aside>
<section>{"".join(tabs)}{"".join(images)}</section><dl>{rows}</dl><footer>{esc(payload["note"])}</footer>
</main></body></html>"""


def attach(action, result):
    """Review generation is secondary to the authoritative AE outcome."""
    try:
        prune_if_due()
        payload = packet(action, result)
        encoded = json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf8")
        if len(encoded) > 16 * 1024**2:
            raise ValueError("review packet too large")
        path = preview_root() / ("review55-" + uuid.uuid4().hex + ".json")
        with path.open("xb") as fh:
            fh.write(encoded)
        result["reviewPacket"] = str(path)
        page = path.with_suffix(".html")
        with page.open("x", encoding="utf8") as fh:
            fh.write(standalone(payload))
        result["reviewPage"] = str(page)
    except Exception as exc:
        result["reviewWarning"] = str(exc)
    return result
