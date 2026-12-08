return (function muteNonAudioLayers() {
    app.beginUndoGroup("静音非音频图层");

    try {
        var comp = app.project.activeItem;

        if (!(comp instanceof CompItem)) {
            alert("请先打开一个合成。");
            return;
        }

        var mutedCount = 0;

        for (var i = 1; i <= comp.numLayers; i++) {
            var layer = comp.layer(i);

            if (!canUseAudioSwitch(layer)) {
                continue;
            }

            if (!isAudioOnlyLayer(layer) && layer.audioEnabled) {
                layer.audioEnabled = false;
                mutedCount++;
            }
        }

        $.writeln("静音非音频图层：" + mutedCount);
    } finally {
        app.endUndoGroup();
    }

    function canUseAudioSwitch(layer) {
        try {
            return layer && layer.hasAudio === true;
        } catch (e) {
            return false;
        }
    }

    function isAudioOnlyLayer(layer) {
        try {
            return layer.hasAudio === true && layer.hasVideo !== true;
        } catch (e) {
            return false;
        }
    }
})();
