// 设置工作区到所选：仅当前合成，包含所选层覆盖的完整帧。
return (function () {
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) return;
    var layers = comp.selectedLayers, fd = comp.frameDuration;
    var start = 0, end = comp.duration, EPS_FRAMES = 0.00001;
    if (layers.length) {
        start = Infinity; end = -Infinity;
        for (var i = 0; i < layers.length; i++) {
            start = Math.min(start, layers[i].inPoint, layers[i].outPoint);
            end = Math.max(end, layers[i].inPoint, layers[i].outPoint);
        }
        start = Math.max(0, Math.floor(start / fd + EPS_FRAMES) * fd);
        end = Math.min(comp.duration, Math.ceil(end / fd - EPS_FRAMES) * fd);
        if (end <= start) { alert("所选图层不在当前合成时间范围内，工作区未修改。"); return; }
    }
    var duration = Math.max(fd, end - start);
    start = Math.max(0, Math.min(start, comp.duration - duration));
    app.beginUndoGroup("设置工作区到所选");
    try {
        // 先放开完整区间；AE 会用当前工作区终点限制新的起点。
        comp.workAreaStart = 0;
        comp.workAreaDuration = comp.duration;
        comp.workAreaStart = start;
        // 起点恰在最后一帧时，AE 已自动给出正确时长；避免再写浮点边界。
        if (Math.abs(comp.workAreaDuration - duration) > fd * EPS_FRAMES)
            comp.workAreaDuration = duration;
    } finally { app.endUndoGroup(); }
})();
