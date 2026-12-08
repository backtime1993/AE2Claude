var UP_AFTER_FRAMES = 35;
    var BACK_AFTER_FRAMES = 70;
    var STAGGER_FRAMES = 3;
    var OFFSET_PIXELS = 5;
    var EASE_INFLUENCE = 66;
    var LOOP_EXPRESSION = 'loopOut(type = "cycle", numKeyframes = 0)';

    var PARTS = [
        { label: "核心点 20", name: "核心点", pixels: 20, staggerIndex: 0 },
        { label: "边缘点 7", name: "边缘点", pixels: 7, staggerIndex: 10 },
        { label: "女性胸部 22", name: "女性胸部", pixels: 22, staggerIndex: 4 },
        { label: "胸廓/锁骨 14", name: "胸廓锁骨", pixels: 14, staggerIndex: 3 },
        { label: "肩膀 10", name: "肩膀", pixels: 10, staggerIndex: 5 },
        { label: "腹部 9", name: "腹部", pixels: 9, staggerIndex: 1 },
        { label: "头顶 4", name: "头顶", pixels: 4, staggerIndex: 7 },
        { label: "脖子 5", name: "脖子", pixels: 5, staggerIndex: 6 },
        { label: "上臂 6", name: "上臂", pixels: 6, staggerIndex: 8 },
        { label: "手腕/手 3", name: "手腕手", pixels: 3, staggerIndex: 9 },
        { label: "腰胯 5", name: "腰胯", pixels: 5, staggerIndex: 2 },
        { label: "头发/衣摆 5", name: "头发衣摆", pixels: 5, staggerIndex: 11 }
    ];

    function isArrayLike(v) {
        return v !== null && v !== undefined && typeof v.length === "number";
    }

    function cloneValue(v) {
        var a = [];
        for (var i = 0; i < v.length; i++) a[i] = v[i];
        return a;
    }

    function hasText(s, word) {
        return String(s).indexOf(word) !== -1;
    }

    function normalizePartText(s) {
        return String(s)
            .replace(/\s/g, "")
            .replace(/[\/／]/g, "")
            .replace(/[0-9０-９]/g, "");
    }

    function getPartByPinName(pinName) {
        var raw = String(pinName || "");
        var normalized = normalizePartText(raw);

        for (var i = 0; i < PARTS.length; i++) {
            if (raw === PARTS[i].label || raw === PARTS[i].name) return PARTS[i];
            if (normalized === normalizePartText(PARTS[i].label)) return PARTS[i];
            if (normalized === normalizePartText(PARTS[i].name)) return PARTS[i];
        }

        return null;
    }

    function hasPuppetAncestor(prop) {
        var p = prop;
        while (p) {
            var n = "";
            var m = "";

            try { n = p.name || ""; } catch (e1) {}
            try { m = p.matchName || ""; } catch (e2) {}

            if (
                hasText(m, "FreePin") || hasText(m, "Puppet") || hasText(m, "PosPin")
            ) {
                return true;
            }

            try { p = p.parentProperty; } catch (e3) { p = null; }
        }
        return false;
    }

    function isSelectedPuppetPosition(prop) {
        if (!prop) return false;
        if (prop.propertyType !== PropertyType.PROPERTY) return false;
        if (!prop.canVaryOverTime) return false;

        var v;
        try { v = prop.value; } catch (e) { return false; }

        if (!isArrayLike(v) || v.length < 2) return false;

        var n = "";
        var m = "";
        try { n = prop.name || ""; } catch (e1) {}
        try { m = prop.matchName || ""; } catch (e2) {}

        var isPosition =
            n === "位置" ||
            n === "Position" ||
            hasText(m, "Position") ||
            hasText(m, "PosPin");

        return isPosition && hasPuppetAncestor(prop);
    }

    function isPuppetPinGroup(prop) {
        if (!prop) return false;
        if (prop.propertyType === PropertyType.PROPERTY) return false;

        var n = "";
        var m = "";
        try { n = prop.name || ""; } catch (e1) {}
        try { m = prop.matchName || ""; } catch (e2) {}

        return (
            hasText(n, "操控点") ||
            hasText(n, "Puppet Pin") ||
            hasText(m, "PosPin Atom") ||
            hasText(m, "FreePin3 PosPin")
        );
    }

    function getPositionFromPuppetPinGroup(prop) {
        if (!isPuppetPinGroup(prop)) return null;

        var p = null;

        try { p = prop.property("位置"); } catch (e1) {}
        if (isSelectedPuppetPosition(p)) return p;

        try { p = prop.property("Position"); } catch (e2) {}
        if (isSelectedPuppetPosition(p)) return p;

        try { p = prop.property("ADBE FreePin3 PosPin Position"); } catch (e3) {}
        if (isSelectedPuppetPosition(p)) return p;

        try {
            for (var i = 1; i <= prop.numProperties; i++) {
                p = prop.property(i);
                if (isSelectedPuppetPosition(p)) return p;
            }
        } catch (e4) {}

        return null;
    }

    function resolveSelectedPuppetPosition(prop) {
        if (isSelectedPuppetPosition(prop)) return prop;
        return getPositionFromPuppetPinGroup(prop);
    }

    function getPuppetPinGroupFromPosition(prop) {
        var p = null;
        try { p = prop.parentProperty; } catch (e1) { p = null; }

        while (p) {
            if (isPuppetPinGroup(p)) return p;
            try { p = p.parentProperty; } catch (e2) { p = null; }
        }

        return null;
    }

    function renamePuppetPin(prop, newName) {
        var pinGroup = getPuppetPinGroupFromPosition(prop);
        if (!pinGroup) return false;

        try {
            pinGroup.name = newName;
            return true;
        } catch (e) {
            return false;
        }
    }

    function getAppliedPartFromTarget(prop) {
        var pinGroup = getPuppetPinGroupFromPosition(prop);
        if (!pinGroup) return null;

        var n = "";
        try { n = pinGroup.name || ""; } catch (e) {}

        return getPartByPinName(n);
    }

    function pushUniqueTarget(targets, prop) {
        if (!prop) return;

        for (var i = 0; i < targets.length; i++) {
            if (targets[i] === prop) return;
        }

        targets.push(prop);
    }

    function getComp() {
        var comp = app.project.activeItem;
        if (!(comp instanceof CompItem)) {
            alert("请先打开一个合成。");
            return null;
        }
        return comp;
    }

    function getSelectedTargets(comp) {
        var selectedProps = comp.selectedProperties;
        var targets = [];

        if (!selectedProps || selectedProps.length === 0) return targets;

        for (var i = 0; i < selectedProps.length; i++) {
            pushUniqueTarget(targets, resolveSelectedPuppetPosition(selectedProps[i]));
        }

        return targets;
    }

    function scanAppliedPuppetTargets(prop, targets) {
        if (!prop) return;

        var pos = getPositionFromPuppetPinGroup(prop);
        if (pos && getAppliedPartFromTarget(pos)) {
            pushUniqueTarget(targets, pos);
            return;
        }

        var count = 0;
        try { count = prop.numProperties; } catch (e1) { count = 0; }

        for (var i = 1; i <= count; i++) {
            try { scanAppliedPuppetTargets(prop.property(i), targets); } catch (e2) {}
        }
    }

    function getAppliedTargetsFromSelectedLayers(comp) {
        var targets = [];
        var layers = comp.selectedLayers;

        if (!layers || layers.length === 0) return targets;

        for (var i = 0; i < layers.length; i++) {
            scanAppliedPuppetTargets(layers[i], targets);
        }

        return targets;
    }

    function snapToCurrentFrame(comp) {
        var fd = comp.frameDuration;
        return Math.round(comp.time / fd) * fd;
    }

    function getBaseValue(prop, time) {
        try {
            return cloneValue(prop.valueAtTime(time, true));
        } catch (e) {
            return cloneValue(prop.value);
        }
    }

    function findKeyAtTime(prop, time, tolerance) {
        for (var i = 1; i <= prop.numKeys; i++) {
            if (Math.abs(prop.keyTime(i) - time) <= tolerance) return i;
        }
        return 0;
    }

    function makeEaseArray(dim) {
        var arr = [];
        for (var i = 0; i < dim; i++) {
            arr.push(new KeyframeEase(0, EASE_INFLUENCE));
        }
        return arr;
    }

    function applyEasyEase(prop, time) {
        var keyIndex = findKeyAtTime(prop, time, 0.0001);
        if (keyIndex === 0) return;

        var dim = 2;
        try {
            var v = prop.keyValue(keyIndex);
            if (isArrayLike(v)) dim = v.length;
        } catch (e1) {}
        if (prop.isSpatial) dim = 1;

        try {
            prop.setInterpolationTypeAtKey(
                keyIndex,
                KeyframeInterpolationType.BEZIER,
                KeyframeInterpolationType.BEZIER
            );
        } catch (e2) {}

        try {
            prop.setTemporalEaseAtKey(
                keyIndex,
                makeEaseArray(dim),
                makeEaseArray(dim)
            );
        } catch (e3) {}
    }

    function applyBreath(prop, comp, pixels) {
        var fd = comp.frameDuration;
        var t0 = snapToCurrentFrame(comp);
        var t1 = t0 + UP_AFTER_FRAMES * fd;
        var t2 = t0 + BACK_AFTER_FRAMES * fd;

        var base = getBaseValue(prop, t0);
        var up = cloneValue(base);
        up[1] = up[1] - pixels;

        prop.setValueAtTime(t0, base);
        prop.setValueAtTime(t1, up);
        prop.setValueAtTime(t2, cloneValue(base));

        applyEasyEase(prop, t0);
        applyEasyEase(prop, t1);
        applyEasyEase(prop, t2);

        if (prop.canSetExpression) {
            prop.expression = LOOP_EXPRESSION;
            prop.expressionEnabled = true;
        }
    }

    function runBreath(part) {
        var comp = getComp();
        if (!comp) return;

        var targets = getSelectedTargets(comp);
        if (targets.length === 0) {
            alert("请选中要处理的木偶操控点，或木偶点里的「位置」属性行。");
            return;
        }

        app.beginUndoGroup("木偶呼吸 - " + part.name);
        try {
            for (var i = 0; i < targets.length; i++) {
                applyBreath(targets[i], comp, part.pixels);
                renamePuppetPin(targets[i], part.label);
            }
        } catch (err) {
            alert("脚本执行出错：\n" + err.toString());
        } finally {
            app.endUndoGroup();
        }
    }

    function offsetValue(v, dy) {
        if (!isArrayLike(v) || v.length < 2) return v;

        var nv = cloneValue(v);
        nv[1] = nv[1] + dy;
        return nv;
    }

    function offsetProperty(prop, dy) {
        if (prop.numKeys > 0) {
            for (var i = 1; i <= prop.numKeys; i++) {
                prop.setValueAtKey(i, offsetValue(prop.keyValue(i), dy));
            }
        } else {
            prop.setValue(offsetValue(prop.value, dy));
        }
    }

    function runOffset(dy, name) {
        var comp = getComp();
        if (!comp) return;

        var targets = getSelectedTargets(comp);
        if (targets.length === 0) {
            alert("请选中要偏移的木偶操控点，或木偶点里的「位置」属性行。");
            return;
        }

        app.beginUndoGroup(name);
        try {
            for (var i = 0; i < targets.length; i++) {
                offsetProperty(targets[i], dy);
            }
        } catch (err) {
            alert("偏移出错：\n" + err.toString());
        } finally {
            app.endUndoGroup();
        }
    }

    function readKeys(prop) {
        var keys = [];

        for (var i = 1; i <= prop.numKeys; i++) {
            var k = {};
            k.time = prop.keyTime(i);
            k.value = prop.keyValue(i);

            try { k.inType = prop.keyInInterpolationType(i); } catch (e1) {}
            try { k.outType = prop.keyOutInterpolationType(i); } catch (e2) {}
            try { k.inEase = prop.keyInTemporalEase(i); } catch (e3) {}
            try { k.outEase = prop.keyOutTemporalEase(i); } catch (e4) {}
            try { k.temporalContinuous = prop.keyTemporalContinuous(i); } catch (e5) {}
            try { k.temporalAutoBezier = prop.keyTemporalAutoBezier(i); } catch (e6) {}

            try { k.label = prop.keyLabel(i); } catch (e7) {}
            if (prop.isSpatial) {
                k.inTangent = prop.keyInSpatialTangent(i); k.outTangent = prop.keyOutSpatialTangent(i);
                k.spatialContinuous = prop.keySpatialContinuous(i); k.spatialAuto = prop.keySpatialAutoBezier(i);
                k.roving = prop.keyRoving(i);
            }
            keys.push(k);
        }

        return keys;
    }

    function restoreKeyStyle(prop, keyIndex, k) {
        if (k.label !== undefined) prop.setLabelAtKey(keyIndex, k.label);
        if (prop.isSpatial && k.inTangent) {
            prop.setSpatialAutoBezierAtKey(keyIndex, false);
            prop.setSpatialContinuousAtKey(keyIndex, k.spatialContinuous);
            prop.setSpatialTangentsAtKey(keyIndex, k.inTangent, k.outTangent);
            prop.setSpatialAutoBezierAtKey(keyIndex, k.spatialAuto);
        }
        try {
            if (k.inType !== undefined && k.outType !== undefined) {
                prop.setInterpolationTypeAtKey(keyIndex, k.inType, k.outType);
            }
        } catch (e1) {}

        try {
            if (k.inEase && k.outEase) {
                prop.setTemporalEaseAtKey(keyIndex, k.inEase, k.outEase);
            }
        } catch (e2) {}

        try {
            if (k.temporalContinuous !== undefined) {
                prop.setTemporalContinuousAtKey(keyIndex, k.temporalContinuous);
            }
        } catch (e3) {}

        try {
            if (k.temporalAutoBezier !== undefined) {
                prop.setTemporalAutoBezierAtKey(keyIndex, k.temporalAutoBezier);
            }
        } catch (e4) {}
    }

    function shiftPropertyKeys(prop, offsetTime) {
        if (prop.numKeys === 0) return false;
        if (Math.abs(offsetTime) <= 0.00001) return true;

        var oldExpression = "";
        var expressionWasEnabled = false;

        try { oldExpression = prop.expression; } catch (e1) {}
        try { expressionWasEnabled = prop.expressionEnabled; } catch (e2) {}

        var keys = readKeys(prop);

        while (prop.numKeys > 0) {
            prop.removeKey(prop.numKeys);
        }

        for (var i = 0; i < keys.length; i++) {
            var newTime = keys[i].time + offsetTime;
            prop.setValueAtTime(newTime, keys[i].value);

        }
        for (var i = 0; i < keys.length; i++) {
            var newTime = keys[i].time + offsetTime;
            var idx = findKeyAtTime(prop, newTime, 0.0001);
            if (idx > 0) restoreKeyStyle(prop, idx, keys[i]);
        }

        if (prop.isSpatial) {
            for (var i = 1; i < keys.length - 1; i++) prop.setRovingAtKey(i + 1, keys[i].roving);
        }
        if (prop.canSetExpression && oldExpression !== "") {
            prop.expression = oldExpression;
            prop.expressionEnabled = expressionWasEnabled;
        }

        return true;
    }

    function runStagger() {
        var comp = getComp();
        if (!comp) return;

        var targets = getSelectedTargets(comp);
        if (targets.length === 0) {
            alert("请选中已经加好呼吸的木偶操控点，或木偶点里的「位置」属性行。");
            return;
        }

        app.beginUndoGroup("木偶呼吸错帧");
        try {
            var shifted = 0;

            for (var i = 0; i < targets.length; i++) {
                var offset = i * STAGGER_FRAMES * comp.frameDuration;
                if (shiftPropertyKeys(targets[i], offset)) shifted++;
            }

            if (shifted === 0) {
                alert("选中的位置还没有关键帧。先点身体部位按钮，再点「错帧」。");
            }
        } catch (err) {
            alert("错帧执行出错：\n" + err.toString());
        } finally {
            app.endUndoGroup();
        }
    }


var names=["core", "edge", "chest", "collar", "shoulder", "belly", "head", "neck", "arm", "wrist", "hip", "hair"];
if (__mode__==="stagger") runStagger(); else if (__mode__==="up"||__mode__==="down") runOffset(__mode__==="up"?-5:5,"木偶点位移"); else {for(var i=0;i<names.length;i++) if(names[i]===__mode__)runBreath(PARTS[i]);}
