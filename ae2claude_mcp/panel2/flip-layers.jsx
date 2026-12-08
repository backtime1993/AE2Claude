/* Flip Layer v1.1 */
// 默认：左右翻转
// Ctrl / Alt：上下翻转
// 外部启动器也可传入：var __mode__ = "ctrl"; 或 var __mode__ = "alt";

return (function flipLayer() {
    var comp = app.project.activeItem;
    if (!(comp && comp instanceof CompItem)) return;

    var sel = comp.selectedLayers;
    if (!sel || sel.length === 0) return;

    function getMode() {
        if (typeof __mode__ !== "undefined") {
            return String(__mode__).toLowerCase();
        }

        try {
            var ks = panelKeys;
            if (ks.ctrlKey) return "ctrl";
            if (ks.altKey) return "alt";
        } catch (e) {}

        return "default";
    }

    app.beginUndoGroup("Flip Layer");

    try {
        var mode = getMode();
        var isVertical = (mode === "ctrl" || mode === "alt");

        for (var i = 0; i < sel.length; i++) {
            var layer = sel[i];
            var transform = layer.property("ADBE Transform Group");
            if (!transform) continue;

            var scale = transform.property("ADBE Scale");
            if (!scale) continue;

            if (layer.locked || scale.expressionEnabled) continue;
            var axis = isVertical ? 1 : 0;
            if (scale.numKeys > 0) {
                for (var k = 1; k <= scale.numKeys; k++) {
                    var val = scale.keyValue(k); val[axis] = -val[axis];
                    scale.setValueAtKey(k, val);
                }
            } else {
                var val = scale.value; val[axis] = -val[axis]; scale.setValue(val);
            }
        }
    } finally {
        app.endUndoGroup();
    }
})();
