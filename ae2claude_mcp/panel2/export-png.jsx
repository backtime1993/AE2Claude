return (function () {
    var MAX_EDGE = 2048;

    function sanitizeName(name) {
        return String(name).replace(/[\\\/:\*\?"<>\|]/g, "_");
    }

    function pad(num, size) {
        var s = String(Math.abs(num));
        while (s.length < size) s = "0" + s;
        return (num < 0 ? "-" : "") + s;
    }

    function getOutputFolder() {
        var baseFolder;

        if (app.project && app.project.file) {
            baseFolder = app.project.file.parent;
        } else {
            baseFolder = Folder.desktop;
        }

        var outFolder = new Folder(baseFolder.fsName + "/AE_Frame_PNG");
        if (!outFolder.exists) {
            outFolder.create();
        }

        return outFolder;
    }

    function getFrameTime(comp) {
        var frameIndex = Math.round(comp.time / comp.frameDuration);
        var t = frameIndex * comp.frameDuration;

        if (t < 0) t = 0;
        if (t > comp.duration - comp.frameDuration) {
            t = Math.max(0, comp.duration - comp.frameDuration);
        }

        return {
            time: t,
            frameIndex: Math.round(t / comp.frameDuration)
        };
    }

    function getTargetSize(comp) {
        var w = comp.width;
        var h = comp.height;
        var maxSide = Math.max(w, h);

        if (maxSide <= MAX_EDGE) {
            return {
                width: w,
                height: h,
                scale: 1
            };
        }

        var scale = MAX_EDGE / maxSide;

        return {
            width: Math.max(4, Math.round(w * scale)),
            height: Math.max(4, Math.round(h * scale)),
            scale: scale
        };
    }

    function buildBaseName(comp, frameInfo) {
        var compName = sanitizeName(comp.name);
        var frameText = "frame_" + pad(frameInfo.frameIndex, 5);
        var timeText = "t_" + frameInfo.time.toFixed(3).replace(".", "_");

        return compName + "_" + frameText + "_" + timeText + "_2K";
    }

    function getIncrementalFile(folder, baseName) {
        var file = new File(folder.fsName + "/" + baseName + ".png");
        if (!file.exists) {
            return file;
        }

        var i = 1;
        while (true) {
            var nextFile = new File(folder.fsName + "/" + baseName + "_" + pad(i, 3) + ".png");
            if (!nextFile.exists) {
                return nextFile;
            }
            i++;
        }
    }

    app.beginUndoGroup("Export Current Frame PNG 2K Incremental");

    var tempComp = null;

    try {
        var comp = app.project.activeItem;

        if (!(comp instanceof CompItem)) {
            alert("请先打开一个合成。");
            return;
        }

        var frameInfo = getFrameTime(comp);
        var target = getTargetSize(comp);
        var outFolder = getOutputFolder();
        var baseName = buildBaseName(comp, frameInfo);
        var outFile = getIncrementalFile(outFolder, baseName);

        tempComp = app.project.items.addComp(
            "__TEMP_EXPORT_2K_DO_NOT_KEEP__",
            target.width,
            target.height,
            comp.pixelAspect,
            comp.frameDuration,
            comp.frameRate
        );

        tempComp.bgColor = comp.bgColor;
        tempComp.resolutionFactor = [1, 1];

        var layer = tempComp.layers.add(comp);
        layer.startTime = -frameInfo.time;
        layer.inPoint = 0;
        layer.outPoint = tempComp.duration;

        var scalePercent = target.scale * 100;
        layer.property("ADBE Transform Group").property("ADBE Scale").setValue([scalePercent, scalePercent]);
        layer.property("ADBE Transform Group").property("ADBE Position").setValue([target.width / 2, target.height / 2]);

        tempComp.saveFrameToPng(0, outFile);

        return {path:outFile.fsName,width:target.width,height:target.height,frame:frameInfo.frameIndex};

    } catch (err) {
        alert("导出失败：\n" + err.toString());
    } finally {
        if (tempComp !== null) {
            try {
                tempComp.remove();
            } catch (e) {}
        }

        app.endUndoGroup();
    }
})();
