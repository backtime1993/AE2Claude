return (function () {
// 创建空对象并设置父级
// __mode__: "default" = 图层中心+修剪到选中范围, "ctrl" = 图层中心+修剪, "alt" = 合成中心+顶置+全长

var comp = app.project.activeItem;

if (comp && comp instanceof CompItem) {
    app.beginUndoGroup("创建空对象并设置父级 (Ctrl/Alt 逻辑)");

    try {
    var sel       = comp.selectedLayers;
    for (var q = 0; q < sel.length; q++) if (sel[q].locked) { alert("请先解锁选中的图层。"); return; }
    var mode = (typeof __mode__ !== "undefined") ? __mode__ : "default";
    var ks = panelKeys;
    if (mode === "default") mode = ks.altKey ? "alt" : (ks.ctrlKey ? "ctrl" : "default");
    var isAlt     = (mode === "alt");       // Top & full-length
    var nullLayer = comp.layers.addNull();
    var need3D    = false;

    // ---------- 判断是否要 3D ----------
    for (var i = 0; i < sel.length; i++) {
        if (sel[i] instanceof CameraLayer || sel[i].threeDLayer) {
            need3D = true;
            break;
        }
    }
    nullLayer.threeDLayer = need3D;

    // ---------- 用第一个选中层的名称命名空对象 ----------
    if (sel.length > 0) {
        var baseName = sel[0].name;
        nullLayer.name = baseName;

        if (nullLayer.source) {
            nullLayer.source.name = baseName;
        }
    }

    function worldAnchor(layer) {
        var fx = nullLayer.property("ADBE Effect Parade").addProperty("ADBE Point3D Control");
        try {
            var point = fx.property(1);
            point.expression = "var l=thisComp.layer(" + layer.index + "); l.toWorld(l.anchorPoint)";
            if (layer instanceof CameraLayer || layer instanceof LightLayer)
                point.expression = "thisComp.layer(" + layer.index + ").toWorld([0,0,0])";
            var value = point.valueAtTime(comp.time, false);
            if (point.expressionError) throw new Error(point.expressionError);
            return value;
        } finally { fx.remove(); }
    }
    // ---------- 计算中心点 ----------
    var centerPos, avgX = 0, avgY = 0, avgZ = 0;

    if (!isAlt && sel.length > 0) {
        // 默认 / Ctrl：用选中图层 Position 的平均中心
        for (var j = 0; j < sel.length; j++) {
            var p = worldAnchor(sel[j]);
            avgX += p[0];
            avgY += p[1];
            avgZ += (need3D && p.length > 2) ? p[2] : 0;
        }

        avgX /= sel.length;
        avgY /= sel.length;
        avgZ /= sel.length;

        centerPos = need3D ? [avgX, avgY, avgZ] : [avgX, avgY];
    } else {
        // Alt 或无选中层：合成中心
        if (need3D && sel.length > 0) {
            for (var k = 0; k < sel.length; k++) {
                var pz = worldAnchor(sel[k]);
                avgZ += (pz.length > 2) ? pz[2] : 0;
            }

            avgZ /= sel.length;
            centerPos = [comp.width / 2, comp.height / 2, avgZ];
        } else {
            centerPos = [comp.width / 2, comp.height / 2];
        }
    }

    nullLayer.transform.position.setValue(centerPos);

    // ---------- 绑定父级 ----------
    for (var m = 0; m < sel.length; m++) {
        var parentSelected = false;
        for (var q = 0; q < sel.length; q++) if (sel[m].parent === sel[q]) parentSelected = true;
        if (!parentSelected) sel[m].parent = nullLayer;
    }

    // ---------- 层级 & 时长 ----------
    if (isAlt) {
        // Alt：顶置 + 全长
        nullLayer.moveToBeginning();
        nullLayer.inPoint  = 0;
        nullLayer.outPoint = comp.duration;
    } else {
        // 默认 / Ctrl：放到第一个选中层上方 + 修剪到选中范围
        if (sel.length > 0) {
            nullLayer.moveBefore(sel[0]);
        }

        var minIn  = sel.length ? sel[0].inPoint  : 0;
        var maxOut = sel.length ? sel[0].outPoint : comp.duration;

        for (var n = 1; n < sel.length; n++) {
            if (sel[n].inPoint < minIn) {
                minIn = sel[n].inPoint;
            }

            if (sel[n].outPoint > maxOut) {
                maxOut = sel[n].outPoint;
            }
        }

        nullLayer.inPoint  = minIn;
        nullLayer.outPoint = maxOut;
    }

    // ---------- 标签 ----------
    nullLayer.label = 2; // 黄色

    } finally { app.endUndoGroup(); }
}

})();
