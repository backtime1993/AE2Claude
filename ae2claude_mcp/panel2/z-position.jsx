var TEMP_EFFECT_NAME = "__TEMP_VISUAL_ALIGN_POINT__";
        var tempEffects = [];

        function getComp() {
            var comp = app.project.activeItem;
            if (!(comp instanceof CompItem)) {
                alert("请先打开一个合成。");
                return null;
            }
            return comp;
        }

        function getSelectedLayers(comp) {
            var layers = comp.selectedLayers;
            if (!layers || layers.length === 0) {
                alert("请先选择图层。");
                return null;
            }
            return layers;
        }

        function make3D(layer) {
            if (!layer.threeDLayer) {
                layer.threeDLayer = true;
            }
        }

        function getZValue() {
            var value = cfg.value;
            if (!isFinite(value)) { alert("请输入有限的 Z 轴数值。"); return null; }
            return value;
        }

        function setZPosition() {
            var comp = getComp();
            if (!comp) return;

            var layers = getSelectedLayers(comp);
            if (!layers) return;

            var z = getZValue();
            if (z === null) return;
            var time = comp.time;

            if (!preflight(layers, false)) return;
            app.beginUndoGroup("设置 Z 轴位置");
            try {

            for (var i = 0; i < layers.length; i++) {
                var layer = layers[i];
                make3D(layer);

                setLayerZ(layer, time, z);
            }

            } catch (err) { alert(String(err)); } finally { app.endUndoGroup(); }
        }

        function offsetZPosition(direction) {
            var comp = getComp();
            if (!comp) return;

            var layers = getSelectedLayers(comp);
            if (!layers) return;

            var amount = cfg.value;
            if (panelKeys.ctrlKey) {
                amount *= 3;
            }

            amount *= direction;

            if (!preflight(layers, false)) return;
            app.beginUndoGroup(direction > 0 ? "Z轴偏移 +" : "Z轴偏移 -");
            try {

            for (var i = 0; i < layers.length; i++) {
                var layer = layers[i];
                make3D(layer);

                var pos = getLayerPosition(layer, comp.time);
                setLayerZ(layer, comp.time, pos[2] + amount);
            }

            } catch (err) { alert(String(err)); } finally { app.endUndoGroup(); }
        }

        function setZKeepOwnVisual() {
            var comp = getComp();
            if (!comp) return;

            var layers = getSelectedLayers(comp);
            if (!layers) return;

            var z = getZValue();
            if (z === null) return;
            var time = comp.time;

            if (!preflight(layers, true)) return;
            tempEffects = [];

            app.beginUndoGroup("设置Z并保持大小XY");

            try {
                for (var i = 0; i < layers.length; i++) {
                    var layer = layers[i];

                    if (layer.locked) {
                        throw new Error("请先解锁选中的图层：" + layer.name);
                    }

                    make3D(layer);
                    checkTransformEditable(layer);

                    var rect = getLayerRect(layer, time);
                    var point = addTempPointControl(layer);
                    var originalBounds = getVisualBounds(layer, rect, point, time);
                    var pos = getLayerPosition(layer, time);

                    setLayerPositionFull(layer, time, [pos[0], pos[1], z]);
                    matchVisualScale(layer, rect, point, originalBounds, time);
                    matchVisualXYKeepZ(layer, rect, point, originalBounds, time);
                }
            } catch (err) {
                alert("脚本出错：\n" + err.toString());
            } finally {
                removeTempEffects();
                app.endUndoGroup();
            }
        }

        function preflight(layers, visual) {
            try {
                for (var i = 0; i < layers.length; i++) {
                    if (layers[i].locked) throw new Error("请先解锁图层：" + layers[i].name);
                    checkTransformEditable(layers[i], visual);
                    if (visual) getLayerRect(layers[i], getComp().time);
                }
                return true;
            } catch (err) { alert(String(err)); return false; }
        }
        function checkTransformEditable(layer, visual) {
            var tr = layer.property("ADBE Transform Group");
            var scale = tr.property("ADBE Scale");
            var pos = tr.property("ADBE Position");

            if (visual !== false && scale && scale.canSetExpression && scale.expressionEnabled) {
                throw new Error("被调整图层的缩放有表达式，请先关闭表达式。");
            }

            if (pos.dimensionsSeparated) {
                var x = tr.property("ADBE Position_0");
                var y = tr.property("ADBE Position_1");
                var z = tr.property("ADBE Position_2");
                if (z && z.expressionEnabled) throw new Error("被调整图层的 Z 位置有表达式，请先关闭表达式。");
                if (visual === false) return; // Pure Z edits do not write X/Y followers.

                if (x && x.canSetExpression && x.expressionEnabled) {
                    throw new Error("被调整图层的 X 位置有表达式，请先关闭表达式。");
                }

                if (y && y.canSetExpression && y.expressionEnabled) {
                    throw new Error("被调整图层的 Y 位置有表达式，请先关闭表达式。");
                }
            } else {
                if (pos.canSetExpression && pos.expressionEnabled) {
                    throw new Error("被调整图层的位置有表达式，请先关闭表达式。");
                }
            }
        }

        function matchVisualScale(layer, rect, pointProp, targetBounds, time) {
            var scaleProp = layer.property("ADBE Transform Group").property("ADBE Scale");

            for (var i = 0; i < 4; i++) {
                var b = getVisualBounds(layer, rect, pointProp, time);

                if (b.width === 0 || b.height === 0) {
                    throw new Error("被调整图层的画面尺寸为 0，无法缩放。");
                }

                var oldScale = scaleProp.valueAtTime(time, false);
                var newScale = oldScale.slice(0);

                newScale[0] = oldScale[0] * (targetBounds.width / b.width);
                newScale[1] = oldScale[1] * (targetBounds.height / b.height);

                setPropertyValue(scaleProp, time, newScale);

                var next = getVisualBounds(layer, rect, pointProp, time);
                if (
                    Math.abs(next.width - targetBounds.width) < 0.5 &&
                    Math.abs(next.height - targetBounds.height) < 0.5
                ) {
                    break;
                }
            }
        }

        function matchVisualXYKeepZ(layer, rect, pointProp, targetBounds, time) {
            for (var i = 0; i < 5; i++) {
                var currentBounds = getVisualBounds(layer, rect, pointProp, time);

                var screenDX = targetBounds.centerX - currentBounds.centerX;
                var screenDY = targetBounds.centerY - currentBounds.centerY;

                if (Math.abs(screenDX) < 0.25 && Math.abs(screenDY) < 0.25) {
                    break;
                }

                var originalPos = getLayerPosition(layer, time);
                var step = 10;

                setLayerXYKeepZ(layer, time, originalPos[0] + step, originalPos[1]);
                var bx = getVisualBounds(layer, rect, pointProp, time);

                setLayerXYKeepZ(layer, time, originalPos[0], originalPos[1] + step);
                var by = getVisualBounds(layer, rect, pointProp, time);

                setLayerPositionXYOnly(layer, time, originalPos);

                var vxX = (bx.centerX - currentBounds.centerX) / step;
                var vxY = (bx.centerY - currentBounds.centerY) / step;
                var vyX = (by.centerX - currentBounds.centerX) / step;
                var vyY = (by.centerY - currentBounds.centerY) / step;

                var det = vxX * vyY - vxY * vyX;

                var moveX;
                var moveY;

                if (Math.abs(det) < 0.000001) {
                    moveX = screenDX;
                    moveY = screenDY;
                } else {
                    moveX = (screenDX * vyY - screenDY * vyX) / det;
                    moveY = (vxX * screenDY - vxY * screenDX) / det;
                }

                setLayerXYKeepZ(layer, time, originalPos[0] + moveX, originalPos[1] + moveY);
            }
        }

        function getLayerRect(layer, time) {
            var rect = null;

            try {
                rect = layer.sourceRectAtTime(time, true);
            } catch (e) {
                rect = null;
            }

            if (!rect || rect.width === 0 || rect.height === 0) {
                if (layer.source && layer.source.width && layer.source.height) {
                    rect = {
                        left: 0,
                        top: 0,
                        width: layer.source.width,
                        height: layer.source.height
                    };
                }
            }

            if (!rect || rect.width === 0 || rect.height === 0) {
                throw new Error("图层没有可用画面尺寸：" + layer.name);
            }

            return rect;
        }

        function addTempPointControl(layer) {
            var effects = layer.property("ADBE Effect Parade");
            if (!effects || !effects.canAddProperty("ADBE Point Control")) {
                throw new Error("无法给图层添加临时测量控件：" + layer.name);
            }

            var fx = effects.addProperty("ADBE Point Control");
            fx.name = TEMP_EFFECT_NAME;
            tempEffects.push(fx);

            return fx.property("ADBE Point Control-0001");
        }

        function getVisualBounds(layer, rect, pointProp, time) {
            var p1 = readCompPoint(layer, pointProp, rect.left, rect.top, time);
            var p2 = readCompPoint(layer, pointProp, rect.left + rect.width, rect.top, time);
            var p3 = readCompPoint(layer, pointProp, rect.left + rect.width, rect.top + rect.height, time);
            var p4 = readCompPoint(layer, pointProp, rect.left, rect.top + rect.height, time);

            var minX = Math.min(p1[0], p2[0], p3[0], p4[0]);
            var maxX = Math.max(p1[0], p2[0], p3[0], p4[0]);
            var minY = Math.min(p1[1], p2[1], p3[1], p4[1]);
            var maxY = Math.max(p1[1], p2[1], p3[1], p4[1]);

            return {
                left: minX,
                top: minY,
                width: maxX - minX,
                height: maxY - minY,
                centerX: (minX + maxX) / 2,
                centerY: (minY + maxY) / 2
            };
        }

        function readCompPoint(layer, pointProp, x, y, time) {
            var pointText = layer.threeDLayer
                ? "[" + num(x) + "," + num(y) + ",0]"
                : "[" + num(x) + "," + num(y) + "]";

            pointProp.expression =
                "var p = thisLayer.toComp(" + pointText + ");\n" +
                "[p[0], p[1]];";

            var v = pointProp.valueAtTime(time, false);
            return [v[0], v[1]];
        }

        function getLayerPosition(layer, time) {
            var tr = layer.property("ADBE Transform Group");
            var pos = tr.property("ADBE Position");

            if (pos.dimensionsSeparated) {
                var x = tr.property("ADBE Position_0").valueAtTime(time, false);
                var y = tr.property("ADBE Position_1").valueAtTime(time, false);
                var zProp = tr.property("ADBE Position_2");

                if (zProp) {
                    return [x, y, zProp.valueAtTime(time, false)];
                }

                return [x, y, 0];
            }

            var v = pos.valueAtTime(time, false);
            if (v.length === 2) {
                return [v[0], v[1], 0];
            }

            return v;
        }

        function setLayerXYKeepZ(layer, time, x, y) {
            var oldPos = getLayerPosition(layer, time);
            var newPos = oldPos.slice(0);

            newPos[0] = x;
            newPos[1] = y;

            setLayerPositionXYOnly(layer, time, newPos);
        }

        function setLayerPositionXYOnly(layer, time, value) {
            var tr = layer.property("ADBE Transform Group");
            var pos = tr.property("ADBE Position");

            if (pos.dimensionsSeparated) {
                setPropertyValue(tr.property("ADBE Position_0"), time, value[0]);
                setPropertyValue(tr.property("ADBE Position_1"), time, value[1]);
                return;
            }

            var oldValue = pos.valueAtTime(time, false);
            var newValue = oldValue.slice(0);

            newValue[0] = value[0];
            newValue[1] = value[1];

            setPropertyValue(pos, time, newValue);
        }

        function setLayerZ(layer, time, z) {
            var tr = layer.property("ADBE Transform Group");
            var pos = tr.property("ADBE Position");
            if (pos.dimensionsSeparated) {
                var zProp = tr.property("ADBE Position_2");
                if (!zProp) throw new Error("图层没有可编辑的 Z 位置。");
                setPropertyValue(zProp, time, z);
            } else {
                var value = getLayerPosition(layer, time).slice(0);
                value[2] = z;
                setPropertyValue(pos, time, value);
            }
        }

        function setLayerPositionFull(layer, time, value) {
            var tr = layer.property("ADBE Transform Group");
            var pos = tr.property("ADBE Position");

            if (pos.dimensionsSeparated) {
                setPropertyValue(tr.property("ADBE Position_0"), time, value[0]);
                setPropertyValue(tr.property("ADBE Position_1"), time, value[1]);

                var zProp = tr.property("ADBE Position_2");
                if (zProp) {
                    setPropertyValue(zProp, time, value[2]);
                }

                return;
            }

            setPropertyValue(pos, time, value);
        }

        function setPropertyValue(prop, time, value) {
            if (prop.numKeys && prop.numKeys > 0) {
                prop.setValueAtTime(time, value);
            } else {
                prop.setValue(value);
            }
        }

        function removeTempEffects() {
            for (var i = tempEffects.length - 1; i >= 0; i--) {
                try {
                    tempEffects[i].remove();
                } catch (e) {
                }
            }
            tempEffects = [];
        }

        function num(v) {
            if (Math.abs(v) < 0.000001) {
                return "0";
            }
            return String(Math.round(v * 1000000) / 1000000);
        }


if (__mode__==="set") setZPosition(); else if (__mode__==="keep-visual") setZKeepOwnVisual(); else offsetZPosition(1);
