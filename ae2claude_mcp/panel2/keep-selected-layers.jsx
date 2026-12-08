// 只删除当前合成中未选中的、未锁定的图层；无图层选择时不处理项目项。
return (function () {
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem) || comp.selectedLayers.length === 0) return;
    var selected = comp.selectedLayers, keep = {};
    for (var i = 0; i < selected.length; i++) keep[selected[i].id] = true;
    app.beginUndoGroup("Keep Selected Layers");
    try {
        for (var i = comp.numLayers; i >= 1; i--) {
            var layer = comp.layer(i);
            if (!keep[layer.id] && !layer.locked) layer.remove();
        }
    } finally { app.endUndoGroup(); }
})();
