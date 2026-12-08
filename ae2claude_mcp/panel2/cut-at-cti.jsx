return (function () {
    var comp = app.project.activeItem;
    if (!(comp && comp instanceof CompItem)) {
        return;
    }
    var sel = comp.selectedLayers;
    if (sel.length === 0) {
        return;
    }

    app.beginUndoGroup("CTI裁切（不位移）");
    try {

    var t = comp.time;                         // CTI
    // __mode__: "default" = 保留前半段, "ctrl" = 复制+保留后半段
    var mode = (typeof __mode__ !== "undefined") ? __mode__ : "default";
    var ks = panelKeys;
    if (mode === "default") mode = ks.altKey ? "alt" : (ks.ctrlKey ? "ctrl" : "default");
    var ctrl = (mode === "ctrl");

    // 倒序处理，防止索引变化
    for (var i = sel.length - 1; i >= 0; i--) {
        var L = sel[i];
        if (L.locked) continue;
        var reversed = L.inPoint > L.outPoint;
        var first = Math.min(L.inPoint, L.outPoint);
        var last = Math.max(L.inPoint, L.outPoint);
        if (t <= first || t >= last) continue;

        if (ctrl) {
            // 复制＋保留后半段
            var dup = L.duplicate();
            dup.inPoint  = reversed ? last : t;
            dup.outPoint = reversed ? t : last;
            L.remove();
        } else {
            // 直接保留前半段
            if (reversed) { L.inPoint = t; L.outPoint = first; }
            else L.outPoint = t;
        }
    }

    } finally { app.endUndoGroup(); }
})();
