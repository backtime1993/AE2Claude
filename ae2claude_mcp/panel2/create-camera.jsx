return (function () {
    var comp = app.project.activeItem;
    if (!comp || !(comp instanceof CompItem)) return;

    var selected = comp.selectedLayers;
    var refLayer = selected && selected.length > 0 ? selected[0] : null;

    var startTime = refLayer ? refLayer.inPoint : 0;
    var endTime = refLayer ? refLayer.outPoint : comp.duration;

    app.beginUndoGroup("Create Camera + Null Rig");

    try {
    var zoom = 702.42;

    // 1. 创建空对象
    var nullLayer = comp.layers.addNull();
    nullLayer.threeDLayer = true;
    nullLayer.name = "Camera Ctrl";
    if (nullLayer.source) nullLayer.source.name = "Camera Ctrl";

    nullLayer.transform.position.setValue([comp.width / 2, comp.height / 2, -zoom]);
    nullLayer.label = 2;
    nullLayer.inPoint = startTime;
    nullLayer.outPoint = endTime;

    // 2. 创建摄像机
    var cam = comp.layers.addCamera("Camera 28mm", [comp.width / 2, comp.height / 2]);
    cam.autoOrient = AutoOrientType.NO_AUTO_ORIENT;
    cam.property("ADBE Camera Options Group").property("ADBE Camera Zoom").setValue(zoom);

    cam.inPoint = startTime;
    cam.outPoint = endTime;

    cam.parent = nullLayer;
    cam.property("ADBE Transform Group").property("ADBE Position").setValue([0, 0, 0]);

    // 3. 排列层级：有参考图层就放它上方；没有就放到最上面
    if (refLayer) {
        cam.moveBefore(refLayer);
        nullLayer.moveBefore(cam);
    } else {
        cam.moveToBeginning();
        nullLayer.moveBefore(cam);
    }

    // 4. 开启未锁定的非摄像机/灯光图层 3D
    for (var i = 1; i <= comp.numLayers; i++) {
        var layer = comp.layer(i);
        if (layer.locked || layer instanceof CameraLayer || layer instanceof LightLayer) continue;
        if (!layer.threeDLayer) layer.threeDLayer = true;
    }

    } finally {
        app.endUndoGroup();
    }
})();
