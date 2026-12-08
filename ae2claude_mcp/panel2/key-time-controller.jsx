// Time Controller — 选中关键帧统一时间重映射（全局最大跨度）
return (function () {
    var comp = app.project.activeItem;
    if (!comp || !(comp instanceof CompItem) || !comp.selectedProperties.length) return;

    var props = comp.selectedProperties;
    var validProps = [];
    var minTime = Infinity, maxTime = -Infinity;

    for (var i = 0; i < props.length; i++) {
        var p = props[i];
        if (!(p.numKeys >= 2 && p.canSetExpression)) continue;

        var sel = p.selectedKeys;   // 只统计选中的关键帧
        var t1, t2;
        if (sel.length >= 2) {
            t1 = p.keyTime(sel[0]);
            t2 = p.keyTime(sel[sel.length - 1]);
        } else {
            // 未选中具体关键帧（只选了属性行）时回退到该属性全范围
            t1 = p.keyTime(1);
            t2 = p.keyTime(p.numKeys);
        }
        if (t2 <= t1) continue;

        validProps.push(p);
        minTime = Math.min(minTime, t1);
        maxTime = Math.max(maxTime, t2);
    }

    if (!validProps.length || minTime >= maxTime) return;

    var targetLayer = comp.selectedLayers.length ? comp.selectedLayers[0] : comp.layer(1);

    app.beginUndoGroup("Create Time Controller");

    var baseName = "Time_Ctrl";
    var suffix = 0;
    while (comp.layer(baseName) != null) {
        baseName = "Time_Ctrl_" + (++suffix);
    }

    // 控制层时长 = 所有选中关键帧的最大跨度
    var duration = maxTime - minTime;
    var ctrlLayer = comp.layers.addNull(duration);
    ctrlLayer.startTime = minTime;
    ctrlLayer.inPoint  = minTime;
    ctrlLayer.outPoint = maxTime;
    ctrlLayer.name = baseName;
    ctrlLayer.moveBefore(targetLayer);
    ctrlLayer.guideLayer = true;
    ctrlLayer.shy = true;
    ctrlLayer.label = 14;

    var fx = ctrlLayer.Effects.addProperty("ADBE Slider Control");
    fx.name = "Progress";
    var slider = fx.property(1);
    slider.setValueAtTime(minTime, 0);
    slider.setValueAtTime(maxTime, 100);

    var tS = minTime.toFixed(6);
    var tE = maxTime.toFixed(6);
    var ctrlName = ctrlLayer.name;

    // 所有属性共用同一个全局 tS/tE
    for (var i = 0; i < validProps.length; i++) {
        validProps[i].expression =
            'var p = thisComp.layer("' + ctrlName + '").effect("Progress")(1);\n' +
            'var tS = ' + tS + ', tE = ' + tE + ';\n' +
            'valueAtTime(tS + (p / 100) * (tE - tS));';
    }

    app.endUndoGroup();
})();
