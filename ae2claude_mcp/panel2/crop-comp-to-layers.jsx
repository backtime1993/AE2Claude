// Match Comp Size to Selected Layer(s) Bounds + Padding (No UI)

return (function () {
    var SAMPLE_STEPS = 32;
    var PADDING = 200; // 四周边距(px)

    function isNum(v) {
        return typeof v === "number" && isFinite(v);
    }

    function newBounds() {
        return {
            has: false,
            left: 0,
            top: 0,
            right: 0,
            bottom: 0
        };
    }

    function addPoint(bounds, p) {
        var x = p[0];
        var y = p[1];

        if (!isNum(x) || !isNum(y)) return;

        if (!bounds.has) {
            bounds.has = true;
            bounds.left = bounds.right = x;
            bounds.top = bounds.bottom = y;
        } else {
            if (x < bounds.left) bounds.left = x;
            if (x > bounds.right) bounds.right = x;
            if (y < bounds.top) bounds.top = y;
            if (y > bounds.bottom) bounds.bottom = y;
        }
    }

    function firstProp(group, names) {
        if (!group) return null;

        for (var i = 0; i < names.length; i++) {
            try {
                var p = group.property(names[i]);
                if (p) return p;
            } catch (e) {}
        }

        return null;
    }

    function propValue(prop, t) {
        if (!prop) return null;

        try {
            return prop.valueAtTime(t, false);
        } catch (e1) {
            try {
                return prop.value;
            } catch (e2) {}
        }

        return null;
    }

    function arrNum(v, index, fallback) {
        if (v && v.length > index && isNum(Number(v[index]))) {
            return Number(v[index]);
        }
        return fallback;
    }

    function getAnchor(layer, t) {
        var tr = layer.property("ADBE Transform Group");
        var v = propValue(firstProp(tr, ["ADBE Anchor Point"]), t);
        return [arrNum(v, 0, 0), arrNum(v, 1, 0)];
    }

    function getScale(layer, t) {
        var tr = layer.property("ADBE Transform Group");
        var v = propValue(firstProp(tr, ["ADBE Scale"]), t);
        return [arrNum(v, 0, 100), arrNum(v, 1, 100)];
    }

    function getRotation(layer, t) {
        var tr = layer.property("ADBE Transform Group");
        var v = propValue(firstProp(tr, ["ADBE Rotate Z", "ADBE Rotation"]), t);
        return isNum(Number(v)) ? Number(v) : 0;
    }

    function getSeparatedPositionProp(pos, tr, dim) {
        var p = null;

        try {
            p = pos.getSeparationFollower(dim);
        } catch (e) {}

        if (!p) {
            p = firstProp(tr, ["ADBE Position_" + dim]);
        }

        return p;
    }

    function getPosition(layer, t) {
        var tr = layer.property("ADBE Transform Group");
        var pos = firstProp(tr, ["ADBE Position"]);

        if (!pos) return [0, 0];

        try {
            if (pos.dimensionsSeparated) {
                var xp = getSeparatedPositionProp(pos, tr, 0);
                var yp = getSeparatedPositionProp(pos, tr, 1);
                var x = propValue(xp, t);
                var y = propValue(yp, t);
                return [
                    isNum(Number(x)) ? Number(x) : 0,
                    isNum(Number(y)) ? Number(y) : 0
                ];
            }
        } catch (e1) {}

        var v = propValue(pos, t);
        return [arrNum(v, 0, 0), arrNum(v, 1, 0)];
    }

    function applyLayer2DTransform(layer, p, t) {
        var anchor = getAnchor(layer, t);
        var scale = getScale(layer, t);
        var rot = getRotation(layer, t);
        var pos = getPosition(layer, t);

        var x = (p[0] - anchor[0]) * scale[0] / 100;
        var y = (p[1] - anchor[1]) * scale[1] / 100;

        var r = rot * Math.PI / 180;
        var cos = Math.cos(r);
        var sin = Math.sin(r);

        return [
            pos[0] + x * cos - y * sin,
            pos[1] + x * sin + y * cos
        ];
    }

    function layerPointToComp(layer, p, t) {
        // AE 脚本 API：优先用 sourcePointToComp，不用表达式里的 toComp。
        try {
            if (typeof layer.sourcePointToComp === "function") {
                var cp = layer.sourcePointToComp([p[0], p[1]]);
                if (cp && cp.length >= 2 && isNum(cp[0]) && isNum(cp[1])) {
                    return [cp[0], cp[1]];
                }
            }
        } catch (e1) {}

        // 备用：普通 2D 图层/父级的手动换算。
        var out = [p[0], p[1]];
        var l = layer;
        var guard = 0;

        while (l && guard < 100) {
            out = applyLayer2DTransform(l, out, t);
            l = l.parent;
            guard++;
        }

        return out;
    }

    function cubicPoint(p0, p1, p2, p3, t) {
        var mt = 1 - t;

        return [
            mt * mt * mt * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t * t * t * p3[0],
            mt * mt * mt * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t * t * t * p3[1]
        ];
    }

    function addMaskShapeBounds(bounds, layer, shape, t) {
        if (!shape || !shape.vertices || shape.vertices.length === 0) return;

        var v = shape.vertices;
        var inT = shape.inTangents;
        var outT = shape.outTangents;
        var n = v.length;

        if (n === 1) {
            addPoint(bounds, layerPointToComp(layer, v[0], t));
            return;
        }

        var segmentCount = shape.closed ? n : n - 1;

        for (var i = 0; i < segmentCount; i++) {
            var j = (i + 1) % n;

            var p0 = v[i];
            var p3 = v[j];

            var ot = outT && outT[i] ? outT[i] : [0, 0];
            var it = inT && inT[j] ? inT[j] : [0, 0];

            var p1 = [p0[0] + ot[0], p0[1] + ot[1]];
            var p2 = [p3[0] + it[0], p3[1] + it[1]];

            for (var s = 0; s <= SAMPLE_STEPS; s++) {
                var tt = s / SAMPLE_STEPS;
                addPoint(bounds, layerPointToComp(layer, cubicPoint(p0, p1, p2, p3, tt), t));
            }
        }
    }

    function getMaskBoundsInComp(comp, layer) {
        var masks = layer.property("ADBE Mask Parade");
        if (!masks || masks.numProperties < 1) return null;

        var bounds = newBounds();

        for (var i = 1; i <= masks.numProperties; i++) {
            var mask = masks.property(i);
            if (!mask) continue;

            try {
                if (mask.enabled === false) continue;
            } catch (e1) {}

            try {
                if (mask.maskMode === MaskMode.NONE || mask.maskMode === MaskMode.SUBTRACT || mask.inverted) continue;
            } catch (e2) {}

            var shapeProp = mask.property("ADBE Mask Shape");
            var shape = propValue(shapeProp, comp.time);

            addMaskShapeBounds(bounds, layer, shape, comp.time);
        }

        return bounds.has ? bounds : null;
    }

    // 取单个图层在合成空间的边界：优先 mask，无 mask 时用图层自身 source rect 四角换算。
    function getLayerBoundsInComp(comp, layer) {
        var maskBounds = getMaskBoundsInComp(comp, layer);
        if (maskBounds && maskBounds.has) return maskBounds;

        var t = comp.time;
        var bounds = newBounds();

        try {
            var r = layer.sourceRectAtTime(t, false);
            if (r && isNum(r.width) && isNum(r.height) && r.width > 0 && r.height > 0) {
                var left = r.left;
                var top = r.top;
                var right = r.left + r.width;
                var bottom = r.top + r.height;

                var corners = [
                    [left, top],
                    [right, top],
                    [right, bottom],
                    [left, bottom]
                ];

                for (var i = 0; i < corners.length; i++) {
                    addPoint(bounds, layerPointToComp(layer, corners[i], t));
                }
            }
        } catch (e) {}

        return bounds.has ? bounds : null;
    }

    function isValidSize(w, h) {
        return w >= 4 && h >= 4 && w <= 32000 && h <= 32000;
    }

    function hasExpression(prop) {
        try {
            return prop.canSetExpression && prop.expression !== "";
        } catch (e) {
            return false;
        }
    }

    function offsetOneDProperty(prop, delta) {
        if (!prop || hasExpression(prop)) return;

        try {
            if (prop.numKeys && prop.numKeys > 0) {
                for (var k = 1; k <= prop.numKeys; k++) {
                    prop.setValueAtKey(k, prop.keyValue(k) + delta);
                }
            } else {
                prop.setValue(prop.value + delta);
            }
        } catch (e) {}
    }

    function shiftedPositionValue(v, dx, dy) {
        if (!v || v.length < 2) return v;

        var out = [];
        for (var i = 0; i < v.length; i++) {
            out[i] = v[i];
        }

        out[0] += dx;
        out[1] += dy;

        return out;
    }

    function offsetLayerPosition(layer, dx, dy) {
        var tr = layer.property("ADBE Transform Group");
        if (!tr) return;

        var pos = firstProp(tr, ["ADBE Position"]);
        if (!pos) return;

        try {
            if (pos.dimensionsSeparated) {
                offsetOneDProperty(getSeparatedPositionProp(pos, tr, 0), dx);
                offsetOneDProperty(getSeparatedPositionProp(pos, tr, 1), dy);
                return;
            }
        } catch (e1) {}

        if (hasExpression(pos)) return;

        try {
            if (pos.numKeys && pos.numKeys > 0) {
                for (var k = 1; k <= pos.numKeys; k++) {
                    pos.setValueAtKey(k, shiftedPositionValue(pos.keyValue(k), dx, dy));
                }
            } else {
                pos.setValue(shiftedPositionValue(pos.value, dx, dy));
            }
        } catch (e2) {}
    }

    function offsetCompContents(comp, dx, dy) {
        for (var i = 1; i <= comp.numLayers; i++) {
            var layer = comp.layer(i);

            // 父子层只移动最上层父级，避免子层被补偿两次。
            if (layer.parent !== null) continue;

            offsetLayerPosition(layer, dx, dy);
        }
    }

    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) return;
    if (!comp.selectedLayers || comp.selectedLayers.length === 0) return;

    // A 2D bounds crop must be able to shift every root layer consistently.
    for (var pi = 1; pi <= comp.numLayers; pi++) {
        var pl = comp.layer(pi);
        if (pl.threeDLayer || pl instanceof CameraLayer || pl instanceof LightLayer) {
            alert("匹配图层大小目前支持二维合成；三维或摄像机合成未修改。"); return;
        }
        if (pl.parent) continue;
        var pp = pl.property("ADBE Transform Group").property("ADBE Position");
        if (pl.locked || hasExpression(pp) || (pp.dimensionsSeparated &&
            (hasExpression(pp.getSeparationFollower(0)) || hasExpression(pp.getSeparationFollower(1))))) {
            alert("顶层图层包含锁定或位置表达式，无法一致移动画面；合成未修改。"); return;
        }
    }
    var selLayers = comp.selectedLayers;

    // 单选 / 多选统一：合并所有选中图层在合成空间的边界（mask 优先，无 mask 用图层自身边界）。
    var union = newBounds();

    for (var li = 0; li < selLayers.length; li++) {
        var lb = getLayerBoundsInComp(comp, selLayers[li]);
        if (lb && lb.has) {
            addPoint(union, [lb.left, lb.top]);
            addPoint(union, [lb.right, lb.bottom]);
        }
    }

    if (!union.has) return;

    // 四周外扩 PADDING。
    var uLeft = Math.floor(union.left) - PADDING;
    var uTop = Math.floor(union.top) - PADDING;
    var uRight = Math.ceil(union.right) + PADDING;
    var uBottom = Math.ceil(union.bottom) + PADDING;

    var w = uRight - uLeft;
    var h = uBottom - uTop;

    var dx = -uLeft;
    var dy = -uTop;

    if (!isValidSize(w, h)) return;

    app.beginUndoGroup("Match Comp to Selected Layer(s) Bounds");

    try {
        comp.width = w;
        comp.height = h;
        offsetCompContents(comp, dx, dy);
    } finally {
        app.endUndoGroup();
    }
})();
