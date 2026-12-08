return (function duplicateCompAndReplace(thisObj) {
    var SCRIPT_NAME = "复制图层并替换合成";

    function isPrecompLayer(layer) {
        try {
            return layer && layer.source && layer.source instanceof CompItem;
        } catch (err) {
            return false;
        }
    }

    function getActiveComp() {
        if (!app.project || !(app.project.activeItem instanceof CompItem)) {
            return null;
        }
        return app.project.activeItem;
    }

    function isAltPressed() {
        try {
            if (typeof __mode__ !== "undefined" && String(__mode__).toLowerCase() === "alt") {
                return true;
            }
        } catch (err) {}

        try {
            return panelKeys.altKey === true;
        } catch (err2) {}

        return false;
    }

    function itemNameExists(name) {
        for (var i = 1; i <= app.project.numItems; i++) {
            if (app.project.item(i).name === name) {
                return true;
            }
        }
        return false;
    }

    function getBaseName(name) {
        return name.replace(/_[b-z]$/i, "");
    }

    function getNextName(sourceName) {
        var baseName = getBaseName(sourceName);
        var letters = "bcdefghijklmnopqrstuvwxyz";
        for (var i = 0; i < letters.length; i++) {
            var nextName = baseName + "_" + letters.charAt(i);
            if (!itemNameExists(nextName)) {
                return nextName;
            }
        }
        var suffix = 1, nextName = baseName + "_copy";
        while (itemNameExists(nextName)) {
            suffix++;
            nextName = baseName + "_copy_" + suffix;
        }
        return nextName;
    }

    function run() {
        var comp = getActiveComp();
        if (!comp) {
            alert("请先打开一个合成，并在时间线里选中预合成图层。");
            return;
        }

        var layers = comp.selectedLayers;
        if (!layers || layers.length === 0) {
            alert("请先选中一个或多个预合成图层。");
            return;
        }

        var replaceOriginalLayer = isAltPressed();

        app.beginUndoGroup(SCRIPT_NAME);
        try {

        var newLayers = [];

        for (var i = 0; i < layers.length; i++) {
            var layer = layers[i];
            if (!isPrecompLayer(layer)) {
                continue;
            }

            var newLayer = replaceOriginalLayer ? layer : layer.duplicate();

            // 复制该图层的合成源，Alt 模式只跳过图层复制，命名和替换规则保持一致。
            var oldSource = newLayer.source;
            var newName = getNextName(oldSource.name);
            var newSource = oldSource.duplicate();
            newSource.name = newName;

            newLayer.replaceSource(newSource, false);
            newLayer.name = newName;

            newLayers.push(newLayer);
        }

        // 运行后只保留新/被替换图层为选中状态，方便继续操作
        if (newLayers.length > 0) {
            for (var k = 0; k < layers.length; k++) {
                layers[k].selected = false;
            }
            for (var m = 0; m < newLayers.length; m++) {
                newLayers[m].selected = true;
            }
        }

        } finally { app.endUndoGroup(); }
    }

    if (thisObj instanceof Panel) {
        var panel = thisObj;
        panel.orientation = "column";
        panel.alignChildren = ["fill", "top"];
        var btn = panel.add("button", undefined, "复制并替换");
        btn.onClick = run;
        panel.layout.layout(true);
    } else {
        run();
    }
})(this);
