// 开始撤销组
app.beginUndoGroup("Add Black Solid");

var comp;

// 前置判断：项目中没有任何合成时，新建一个
if (!app.project || app.project.numItems === 0 || !hasComp()) {
    // 新建合成，匹配默认固态层大小（使用项目设置或常用默认值）
    var w = 1920, h = 1080, fps = 30, dur = 10;
    comp = app.project.items.addComp("Comp 1", w, h, 1, dur, fps);
    comp.openInViewer();
} else if (app.project.activeItem && app.project.activeItem instanceof CompItem) {
    comp = app.project.activeItem;
} else {
    comp = null;
}

if (comp) {
    var selectedLayers = comp.selectedLayers;
    var blackSolid = comp.layers.addSolid([0, 0, 0], "Black Solid", comp.width, comp.height, comp.pixelAspect);

    if (selectedLayers.length > 0) {
        var mode = (typeof __mode__ !== "undefined") ? __mode__ : "default";
    var ks = panelKeys;
    if (mode === "default") mode = ks.altKey ? "alt" : (ks.ctrlKey ? "ctrl" : "default");
        var ctrlPressed = (mode === "ctrl");
        var altPressed = (mode === "alt");

        if (ctrlPressed) {
            blackSolid.moveToEnd();
        } else if (altPressed) {
            blackSolid.moveToBeginning();
            blackSolid.inPoint = selectedLayers[0].inPoint;
            blackSolid.outPoint = selectedLayers[0].outPoint;
        } else {
            blackSolid.moveBefore(selectedLayers[0]);
            blackSolid.inPoint = selectedLayers[0].inPoint;
            blackSolid.outPoint = selectedLayers[0].outPoint;
        }
    }
}

app.endUndoGroup();

// 辅助函数：遍历项目检查是否存在合成
function hasComp() {
    for (var i = 1; i <= app.project.numItems; i++) {
        if (app.project.item(i) instanceof CompItem) return true;
    }
    return false;
}
