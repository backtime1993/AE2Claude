/* MoBar 闪白转场 v1.0.0
 * 与“模糊转场”相同：选中层上方，40 帧窗口，入出点右移 5 帧。
 * 当前时间为白色峰值。无弹窗；一个撤销组。仅在点击按钮时修改当前合成。
 */
return (function () {
    var comp = app.project ? app.project.activeItem : null;
    if (!(comp instanceof CompItem)) return "no_active_comp";
    var sel = comp.selectedLayers;
    if (!sel || sel.length === 0) return "no_selected_layers";

    var HALF_FRAMES = 20;
    var SHIFT_FRAMES = 5;
    var PEAK_OPACITY = 100;
    var t = comp.time, fd = comp.frameDuration;
    if (!isFinite(t) || !isFinite(fd) || fd <= 0 || t < 0 || t >= comp.duration) return "time_outside_comp";
    var topLayer = sel[0];
    for (var i = 1; i < sel.length; i++) {
        if (sel[i].index < topLayer.index) topLayer = sel[i];
    }
    var tIn = Math.max(0, t - HALF_FRAMES * fd);
    var tOut = Math.min(comp.duration, t + HALF_FRAMES * fd);
    var shift = Math.min(SHIFT_FRAMES * fd, Math.max(0, comp.duration - tOut), Math.max(0, t - tIn));
    tIn += shift;
    tOut += shift;
    if (tIn >= tOut) return "empty_range";

    var solid = null, source = null;
    app.beginUndoGroup("闪白转场 40帧");
    try {
        solid = comp.layers.addSolid([1, 1, 1], "闪白转场_40f", comp.width, comp.height, comp.pixelAspect, comp.duration);
        source = solid.source;
        solid.adjustmentLayer = false;
        solid.blendingMode = BlendingMode.NORMAL;
        solid.label = 5;
        solid.moveBefore(topLayer);
        solid.inPoint = tIn;
        solid.outPoint = tOut;
        var opacity = solid.property("ADBE Transform Group").property("ADBE Opacity");
        // 在第 0 帧等边界，起点与峰值重合时只写峰值，不用 0 覆盖它。
        if (t - tIn > fd * 0.0001) opacity.setValueAtTime(tIn, 0);
        opacity.setValueAtTime(t, PEAK_OPACITY);
        opacity.setValueAtTime(tOut, 0);
        for (var k = 1; k <= opacity.numKeys; k++) {
            opacity.setInterpolationTypeAtKey(k, KeyframeInterpolationType.LINEAR, KeyframeInterpolationType.LINEAR);
        }
        return "white_flash_created";
    } catch (err) {
        // 失败时仅清理本次新建内容，不碰原图层或用户选择。
        try { if (solid) solid.remove(); } catch (cleanupLayerError) {}
        try { if (source && source.usedIn.length === 0) source.remove(); } catch (cleanupSourceError) {}
        try { for (var j = 0; j < sel.length; j++) sel[j].selected = true; } catch (selectionError) {}
        var message = "MoBar 闪白转场失败：" + String(err);
        try { $.writeln(message); } catch (logError) {}
        return message;
    } finally {
        app.endUndoGroup();
    }
})();
