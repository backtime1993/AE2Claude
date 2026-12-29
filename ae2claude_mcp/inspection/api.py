"""One bounded analysis surface shared by MCP, CLI, Python and the UXP report."""

from __future__ import annotations

import inspect

from .. import history
from ..runtime import bridge, require_enabled
from . import audio, geometry, graph, motion, pixels, scene, trace

# action -> input model, implementation, Chinese terms and English help
ACTIONS = {
    "dependency_graph": (
        graph.Graph,
        graph.dependencies,
        "工程依赖 影响范围 素材引用 表达式 遮罩 渲染队列 | Graph of sources, comps, parents, masks, layer controls, literal expressions, 3D cameras/lights, adjustments and queued outputs. Edges point downstream.",
    ),
    "map_time": (
        scene.MapTime,
        scene.map_time,
        "跨合成时间映射 原始帧 变速 倒放 | Follow layer_path from a comp into nested sources at zero-based integer frames.",
    ),
    "project_points": (
        geometry.Project,
        geometry.project,
        "屏幕坐标 摄像机 投影 图层边界 | Map layer points to screen or use inverse=true. layer_path is outermost first.",
    ),
    "probe_pixels": (
        pixels.Pixels,
        pixels.pixels,
        "逐效果对比 高精度取色 辉光 白边 HDR 色彩管理 | Straight RGBA at 8/16/32 bits. effect_index is zero-based. stage=compare gives raw changes and visible differences over black and white. ROI is [left,top,right,bottom) in the selected world.",
    ),
    "trace_pixel": (
        trace.Trace,
        trace.trace,
        "画面反查 像素溯源 白边 效果定位 | Trace a screen pixel through layer and effect candidates. Does not modify the project.",
    ),
    "analyze_motion": (
        motion.Motion,
        motion.analyze,
        "连续运动 光流 跟踪 轮廓 缓存 循环 抖动 跳帧 闪帧溯源 穿帮 | All frames in an inclusive interval. track_points are first-frame composition [x,y] pairs. Pass cache.id as since_cache to reuse host-validated frames. trace_flashes correlates brightness jumps with layer boundaries and opacity keys.",
    ),
    "video_changes": (
        motion.Changes,
        motion.changes,
        "增量感知 渲染缓存 变化区间 | Check inclusive video frame ranges from a prior token. Does not cover audio.",
    ),
    "analyze_audio": (
        audio.Audio,
        audio.audio,
        "音频 节拍 鼓点 乐句 频段 | Analyze composition mix, onset times and beat candidates. Start and duration in seconds.",
    ),
    "color_spaces": (
        pixels.ColorSpaces,
        pixels.color_spaces,
        "OpenColorIO ACES 色彩空间 | List built-in configurations and color spaces for probe_pixels. Offline.",
    ),
    "edit_history": (
        history.History,
        history.history,
        "修改记录 历史 属性差异 | Local cross-session edit history. Request a receipt_id to read typed before/after values.",
    ),
    "watch_properties": (
        history.Watch,
        history.watch,
        "手调对照 记录属性 基准 快照 | Save a baseline for targets=[{layer,path}] in a saved project, or compare by baseline ID after manual or external edits. No background polling.",
    ),
    "restore_properties": (
        history.Restore,
        history.restore,
        "局部恢复 局部回退 | Restore selected zero-based property indices. Preflight, then pass expected, dry_run=false and confirm=true. Refuses conflicts.",
    ),
}
READS = frozenset(ACTIONS) - {"restore_properties"}
OFFLINE = {"color_spaces", "edit_history"}
PANEL = {
    "analyze_motion",
    "probe_pixels",
    "trace_pixel",
    "analyze_audio",
    "project_points",
    "map_time",
    "dependency_graph",
    "video_changes",
    "restore_properties",
    "edit_history",
    "watch_properties",
}


def catalog(action=None):
    if action is not None and action not in ACTIONS:
        raise ValueError("unknown analysis action")
    return {
        name: {
            "tool": "ae_" + name,
            "description": help_text,
            "risk": "read" if name in READS else "destructive",
            "offline": name in OFFLINE,
            **({"schema": model.model_json_schema()} if action else {}),
        }
        for name, (model, _, help_text) in ACTIONS.items()
        if not action or name == action
    }


def run(action, options=None, *, ae=None, panel=True):
    if action not in ACTIONS:
        raise ValueError("unknown analysis action")
    model, fn, _ = ACTIONS[action]
    q = model.model_validate({} if options is None else options)
    require_enabled()
    if action in OFFLINE:
        result = fn(q)
    elif ae is not None:
        result = fn(ae, q)
    else:
        with bridge() as host:
            result = fn(host, q)
    if panel and result.get("ok") and action in PANEL:
        from ..review import attach

        attach(action, result)
    return result


def make_tool(action, image_result):
    model, _, help_text = ACTIONS[action]

    def call(**kwargs):
        body = run(action, kwargs)
        if body.get("previews"):
            try:
                return image_result(body, body["previews"])
            except Exception as exc:
                body["previewWarning"] = str(exc)
        return body

    call.__name__ = "ae_" + action
    call.__doc__ = help_text
    args = []
    for name, field in model.model_fields.items():
        default = inspect.Parameter.empty if field.is_required() else field.get_default()
        args.append(
            inspect.Parameter(
                name,
                inspect.Parameter.KEYWORD_ONLY,
                annotation=field.rebuild_annotation(),
                default=default,
            )
        )
    call.__signature__ = inspect.Signature(parameters=args)
    return call
