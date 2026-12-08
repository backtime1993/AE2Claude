var CTRL_PREFIX = "Time_Ctrl";
    var CTRL_EFFECT = "Progress";
    var START_MARKER_COMMENT = "Time_Ctrl 0";

function keys(){
            app.beginUndoGroup("给木偶点和蒙版路径添加关键帧");
            try {
                var comp = getActiveComp();
                if (!comp) return;

                var times = [
                    0,
                    6 * comp.frameDuration,
                    12 * comp.frameDuration
                ];

                for (var i = 1; i <= comp.numLayers; i++) {
                    var layer = comp.layer(i);
                    var wasLocked = layer.locked;

                    try {
                        if (wasLocked) layer.locked = false;
                        addMaskPathKeys(layer, times);
                        addPuppetPinKeys(layer, times);
                    } catch (e) {
                    } finally {
                        if (wasLocked) layer.locked = true;
                    }
                }
            } finally {
                app.endUndoGroup();
            }
}
function bind(){
            app.beginUndoGroup("选中关键帧并绑定空对象");
            try {
                var comp = getActiveComp();
                if (!comp) return;

                selectAllKeysInComp(comp);

                var props = [];
                collectBindableProps(comp, props);

                if (!props.length) {
                    alert("当前合成没有可绑定的关键帧属性。");
                    return;
                }

                var minTime = Infinity;
                var maxTime = -Infinity;

                for (var i = 0; i < props.length; i++) {
                    minTime = Math.min(minTime, props[i].keyTime(1));
                    maxTime = Math.max(maxTime, props[i].keyTime(props[i].numKeys));
                }

                if (minTime >= maxTime) return;

                var targetLayer = comp.numLayers > 0 ? comp.layer(1) : null;
                var ctrlLayer = createTimeController(comp, targetLayer, minTime, maxTime);

                var tS = minTime.toFixed(6);
                var tE = maxTime.toFixed(6);
                var ctrlName = ctrlLayer.name;

                for (var j = 0; j < props.length; j++) {
                    props[j].expression =
                        'var p = thisComp.layer("' + ctrlName + '").effect("' + CTRL_EFFECT + '")(1);\n' +
                        'var tS = ' + tS + ', tE = ' + tE + ';\n' +
                        'valueAtTime(tS + (p / 100) * (tE - tS));';
                }

                ctrlLayer.selected = true;
            } finally {
                app.endUndoGroup();
            }
}
function repeat(){
            app.beginUndoGroup("复制空对象关键帧");
            try {
                var comp = getActiveComp();
                if (!comp) return;

                var ctrlLayer = getControllerLayer(comp);
                if (!ctrlLayer) {
                    alert("没有找到 Time_Ctrl 空对象。");
                    return;
                }

                var slider = getProgressSlider(ctrlLayer);
                if (!slider || slider.numKeys < 2) {
                    alert("Time_Ctrl 上至少需要两个 Progress 关键帧。");
                    return;
                }

                var srcTime1 = slider.keyTime(1);
                var srcTime2 = slider.keyTime(2);
                var span = srcTime2 - srcTime1;

                if (span <= 0) span = comp.frameDuration;

                var now = comp.time;
                var t0 = now - comp.frameDuration;
                var t1 = now;
                var t2 = now + span;

                // Snapshot values before inserting keys: insertion changes key indices.
                var firstValue = slider.keyValue(1), secondValue = slider.keyValue(2);
                slider.setValueAtTime(t0, secondValue); makeKeyAtTimeLinear(slider, t0);
                slider.setValueAtTime(t1, firstValue); makeKeyAtTimeLinear(slider, t1);
                slider.setValueAtTime(t2, secondValue); makeKeyAtTimeLinear(slider, t2);

                deselectAllKeys(slider);
                selectKeyAtTime(slider, t0);
                selectKeyAtTime(slider, t1);
                selectKeyAtTime(slider, t2);

                addStartMarkerOnCurrentComp(comp, t1);

                ctrlLayer.selected = true;
            } finally {
                app.endUndoGroup();
            }
}    function getActiveComp() {
        var comp = app.project.activeItem;

        if (!(comp instanceof CompItem)) {
            alert("请先打开一个合成。");
            return null;
        }

        return comp;
    }

    function addMaskPathKeys(layer, times) {
        var masks = layer.property("ADBE Mask Parade");
        if (!masks) return;

        for (var i = 1; i <= masks.numProperties; i++) {
            var mask = masks.property(i);
            var maskPath = mask.property("ADBE Mask Shape");

            if (maskPath && maskPath.canVaryOverTime) {
                addKeys(maskPath, times);
            }
        }
    }

    function addPuppetPinKeys(layer, times) {
        var effects = layer.property("ADBE Effect Parade");
        if (!effects) return;

        function walk(group, insidePuppet) {
            if (!group || !group.numProperties) return;

            for (var i = 1; i <= group.numProperties; i++) {
                var p = group.property(i);
                if (!p) continue;

                var matchName = safeText(p.matchName);
                var name = safeText(p.name);

                var nowInsidePuppet =
                    insidePuppet ||
                    matchName.indexOf("ADBE FreePin") === 0 ||
                    matchName.indexOf("Puppet") >= 0 ||
                    name === "Puppet" ||
                    name === "木偶";

                if (p.propertyType === PropertyType.PROPERTY) {
                    if (nowInsidePuppet && isPuppetPinPosition(p)) {
                        addKeys(p, times);
                    }
                } else {
                    walk(p, nowInsidePuppet);
                }
            }
        }

        walk(effects, false);
    }

    function isPuppetPinPosition(prop) {
        if (!prop || !prop.canVaryOverTime) return false;

        var matchName = safeText(prop.matchName);
        var name = safeText(prop.name);

        if (matchName.indexOf("PosPin") >= 0 && matchName.indexOf("Position") >= 0) return true;
        if (matchName.indexOf("FreePin") >= 0 && matchName.indexOf("Position") >= 0) return true;
        if (matchName.indexOf("Puppet") >= 0 && matchName.indexOf("Position") >= 0) return true;

        return (
            (prop.propertyValueType === PropertyValueType.TwoD_SPATIAL ||
                prop.propertyValueType === PropertyValueType.TwoD) &&
            (name === "Position" || name === "位置")
        );
    }

    function addKeys(prop, times) {
        // Snapshot base values before any insert; never bake an enabled
        // expression back into its own input or overwrite existing animation.
        var pending = [];
        var expressionWasEnabled = prop.expressionEnabled === true;
        try {
            // AE Shape properties can ignore preExpression=true while enabled.
            // Disable only for sampling and restore before any key is written.
            if (expressionWasEnabled) prop.expressionEnabled = false;
            for (var i = 0; i < times.length; i++) {
                if (findKeyAtTime(prop, times[i]) > 0) continue;
                pending.push({time: times[i], value: prop.valueAtTime(times[i], true)});
            }
        } finally {
            if (expressionWasEnabled) prop.expressionEnabled = true;
        }
        for (var j = 0; j < pending.length; j++) {
            prop.setValueAtTime(pending[j].time, pending[j].value);
        }
    }

    function selectAllKeysInComp(comp) {
        for (var i = 1; i <= comp.numLayers; i++) {
            if (!isControllerLayer(comp.layer(i))) {
                selectKeysInGroup(comp.layer(i));
            }
        }
    }

    function selectKeysInGroup(group) {
        if (!group) return;

        try {
            if (group.propertyType === PropertyType.PROPERTY) {
                selectAllKeys(group);
            }
        } catch (e) {
        }

        try {
            if (group.numProperties && group.numProperties > 0) {
                for (var i = 1; i <= group.numProperties; i++) {
                    selectKeysInGroup(group.property(i));
                }
            }
        } catch (e2) {
        }
    }

    function selectAllKeys(prop) {
        try {
            if (prop.numKeys && prop.numKeys > 0) {
                for (var k = 1; k <= prop.numKeys; k++) {
                    prop.setSelectedAtKey(k, true);
                }
            }
        } catch (e) {
        }
    }

    function deselectAllKeys(prop) {
        try {
            for (var k = 1; k <= prop.numKeys; k++) {
                prop.setSelectedAtKey(k, false);
            }
        } catch (e) {
        }
    }

    function collectBindableProps(comp, list) {
        for (var i = 1; i <= comp.numLayers; i++) {
            var layer = comp.layer(i);

            if (!isControllerLayer(layer)) {
                collectBindablePropsInGroup(layer, list);
            }
        }
    }

    function collectBindablePropsInGroup(group, list) {
        if (!group) return;

        try {
            if (group.propertyType === PropertyType.PROPERTY) {
                if (group.numKeys >= 2 && group.canSetExpression) {
                    list.push(group);
                }
                return;
            }
        } catch (e) {
        }

        try {
            if (group.numProperties && group.numProperties > 0) {
                for (var i = 1; i <= group.numProperties; i++) {
                    collectBindablePropsInGroup(group.property(i), list);
                }
            }
        } catch (e2) {
        }
    }

    function createTimeController(comp, targetLayer, minTime, maxTime) {
        var name = getUniqueControllerName(comp);
        var ctrlLayer = comp.layers.addNull(comp.duration);

        ctrlLayer.name = name;
        ctrlLayer.startTime = 0;
        ctrlLayer.inPoint = 0;
        ctrlLayer.outPoint = comp.duration;

        if (targetLayer && targetLayer !== ctrlLayer) {
            try {
                ctrlLayer.moveBefore(targetLayer);
            } catch (e) {
            }
        }

        ctrlLayer.guideLayer = true;
        ctrlLayer.shy = true;
        ctrlLayer.label = 14;

        var fx = ctrlLayer.Effects.addProperty("ADBE Slider Control");
        fx.name = CTRL_EFFECT;

        var slider = fx.property(1);
        slider.setValueAtTime(minTime, 0);
        slider.setValueAtTime(maxTime, 100);

        makeKeyAtTimeLinear(slider, minTime);
        makeKeyAtTimeLinear(slider, maxTime);

        return ctrlLayer;
    }

    function getUniqueControllerName(comp) {
        var name = CTRL_PREFIX;
        var n = 0;

        while (layerByName(comp, name)) {
            n++;
            name = CTRL_PREFIX + "_" + n;
        }

        return name;
    }

    function getControllerLayer(comp) {
        if (comp.selectedLayers && comp.selectedLayers.length) {
            for (var i = 0; i < comp.selectedLayers.length; i++) {
                if (isControllerLayer(comp.selectedLayers[i]) && getProgressSlider(comp.selectedLayers[i])) {
                    return comp.selectedLayers[i];
                }
            }
        }

        for (var j = 1; j <= comp.numLayers; j++) {
            var layer = comp.layer(j);
            if (isControllerLayer(layer) && getProgressSlider(layer)) {
                return layer;
            }
        }

        return null;
    }

    function isControllerLayer(layer) {
        return layer && safeText(layer.name).indexOf(CTRL_PREFIX) === 0;
    }

    function getProgressSlider(layer) {
        try {
            return layer.effect(CTRL_EFFECT)(1);
        } catch (e) {
            return null;
        }
    }

    function layerByName(comp, name) {
        try {
            for (var i = 1; i <= comp.numLayers; i++) {
                if (comp.layer(i).name === name) return comp.layer(i);
            }
        } catch (e) {
        }

        return null;
    }

    function setLinearKeyFromKey(prop, dstTime, srcKeyIndex) {
        var value = prop.keyValue(srcKeyIndex);
        prop.setValueAtTime(dstTime, value);
        makeKeyAtTimeLinear(prop, dstTime);
    }

    function makeKeyAtTimeLinear(prop, time) {
        var keyIndex = findKeyAtTime(prop, time);

        if (keyIndex > 0) {
            makeKeyLinear(prop, keyIndex);
        }
    }

    function makeKeyLinear(prop, keyIndex) {
        try {
            prop.setInterpolationTypeAtKey(
                keyIndex,
                KeyframeInterpolationType.LINEAR,
                KeyframeInterpolationType.LINEAR
            );
        } catch (e) {
        }

        try {
            prop.setTemporalAutoBezierAtKey(keyIndex, false);
        } catch (e2) {
        }

        try {
            prop.setTemporalContinuousAtKey(keyIndex, false);
        } catch (e3) {
        }
    }

    function addStartMarkerOnCurrentComp(comp, time) {
        var markerProp = getCompMarkerProperty(comp);
        if (!markerProp) return;
        var existing = findKeyAtTime(markerProp, time);
        // A blink marker must not replace editorial comments or cue metadata.
        if (existing > 0) return;

        try {
            deselectAllKeys(markerProp);
        } catch (e) {
        }

        var marker = new MarkerValue(START_MARKER_COMMENT);
        marker.duration = 0;

        try {
            markerProp.setValueAtTime(time, marker);
        } catch (e2) {
            return;
        }

        var index = findKeyAtTime(markerProp, time);
        if (index > 0) {
            try {
                markerProp.setSelectedAtKey(index, true);
            } catch (e3) {
            }
        }
    }

    function getCompMarkerProperty(comp) {
        try {
            if (comp.markerProperty) return comp.markerProperty;
        } catch (e) {
        }

        try {
            return comp.property("Marker");
        } catch (e2) {
            return null;
        }
    }

    function selectKeyAtTime(prop, time) {
        var index = findKeyAtTime(prop, time);

        if (index > 0) {
            try {
                prop.setSelectedAtKey(index, true);
            } catch (e) {
            }
        }
    }

    function findKeyAtTime(prop, time) {
        try {
            var index = prop.nearestKeyIndex(time);

            if (index > 0 && Math.abs(prop.keyTime(index) - time) < 0.0001) {
                return index;
            }
        } catch (e) {
        }

        return -1;
    }

    function safeText(value) {
        try {
            return value === undefined || value === null ? "" : String(value);
        } catch (e) {
            return "";
        }
    }


if(__mode__==="keys")keys();else if(__mode__==="bind")bind();else repeat();
