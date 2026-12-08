return (function () {
    var SCRIPT_NAME = "Align Keys to Current Time - Preserve Interpolation";

    app.beginUndoGroup(SCRIPT_NAME);

    try {
        var comp = app.project.activeItem;

        if (!(comp instanceof CompItem)) {
            alert("请先打开一个合成。");
            return;
        }

        var targetTime = comp.time;
        var props = comp.selectedProperties;
        var jobs = [];

        if (!props || props.length === 0) {
            alert("请先选中关键帧。");
            return;
        }

        for (var i = 0; i < props.length; i++) {
            var prop = props[i];

            if (!isKeyedProperty(prop)) {
                continue;
            }

            var selectedKeys = prop.selectedKeys.slice(0);

            if (selectedKeys.length === 0) {
                continue;
            }

            selectedKeys.sort(function (a, b) {
                return a - b;
            });

            var captured = [];

            for (var k = 0; k < selectedKeys.length; k++) {
                captured.push(captureKey(prop, selectedKeys[k]));
            }

            jobs.push({
                prop: prop,
                indexes: selectedKeys,
                keys: captured
            });
        }

        if (jobs.length === 0) {
            alert("没有找到已选中的关键帧。请选中关键帧本身，再运行脚本。");
            return;
        }

        if (cfg.id === "shift-keys" || ctrlRequested()) {
            shiftKeysAsGroup(jobs, targetTime);
            return;
        }

        var finalSelection = [];

        for (var j = 0; j < jobs.length; j++) {
            var movedIndex = moveKeysToTime(jobs[j].prop, jobs[j].indexes, jobs[j].keys, targetTime);

            if (movedIndex > 0) {
                finalSelection.push({
                    prop: jobs[j].prop,
                    index: movedIndex
                });
            }
        }

        for (var s = 0; s < finalSelection.length; s++) {
            safeRun(function () {
                finalSelection[s].prop.setSelectedAtKey(finalSelection[s].index, true);
            });
        }
    } catch (err) {
        alert("脚本运行失败：\n" + err.toString());
    } finally {
        app.endUndoGroup();
    }

    function ctrlRequested() {
        if (typeof __mode__ !== "undefined") return __mode__ === "ctrl";
        try { return !!panelKeys.ctrlKey; }
        catch (e) { return false; }
    }

    // One delta across all layers/properties. Earliest selected key is the anchor.
    function shiftKeysAsGroup(jobs, targetTime) {
        var first = Infinity, j, k, q;
        for (j = 0; j < jobs.length; j++) {
            for (k = 0; k < jobs[j].keys.length; k++) first = Math.min(first, jobs[j].keys[k].time);
        }
        var delta = cfg.id === "shift-keys" ? cfg.frames * comp.frameDuration : targetTime - first;
        if (Math.abs(delta) < 0.0000001) return;

        // Preflight every property before any mutation.
        for (j = 0; j < jobs.length; j++) {
            var job = jobs[j], p = job.prop;
            job.original = [];
            for (k = 1; k <= p.numKeys; k++) {
                var key = captureKey(p, k);
                key.wasSelected = containsIndex(job.indexes, k);
                job.original.push(key);
                if (key.roving === true && job.indexes.length !== p.numKeys) {
                    alert("Ctrl 对齐已取消：属性包含游动关键帧，请选中该属性的全部关键帧，以免自动重算间隔。");
                    return;
                }
                if (!key.wasSelected) {
                    for (q = 0; q < job.keys.length; q++) {
                        if (Math.abs(key.time - (job.keys[q].time + delta)) <= 0.0000001) {
                            alert("Ctrl 对齐已取消：目标位置已有未选中的关键帧。没有移动或覆盖任何关键帧。");
                            return;
                        }
                    }
                }
            }
        }

        var touched = [];
        try {
            for (j = 0; j < jobs.length; j++) {
                var job = jobs[j], p = job.prop;
                touched.push(job);
                // Disable roving until all destination keys and their styles exist.
                if (isSpatialProperty(p)) {
                    for (k = 1; k <= p.numKeys; k++) if (p.keyRoving(k)) p.setRovingAtKey(k, false);
                }
                for (k = job.indexes.length - 1; k >= 0; k--) p.removeKey(job.indexes[k]);
                for (k = 0; k < job.keys.length; k++) {
                    p.setValueAtTime(job.keys[k].time + delta, job.keys[k].value);
                }
                // Removing keys can change neighbouring easing, so restore every original key's style.
                for (k = 0; k < job.original.length; k++) {
                    var original = job.original[k];
                    var destination = original.time + (original.wasSelected ? delta : 0);
                    applyShiftStyle(p, findKeyAtTime(p, destination), original);
                }
                for (k = 0; k < job.keys.length; k++) {
                    var idx = findKeyAtTime(p, job.keys[k].time + delta);
                    if (job.keys[k].roving === true) p.setRovingAtKey(idx, true);
                }
                for (k = 1; k <= p.numKeys; k++) p.setSelectedAtKey(k, false);
                if (p.numKeys !== job.original.length) throw new Error("关键帧数量发生变化");
                for (k = 0; k < job.keys.length; k++) {
                    var idx = findKeyAtTime(p, job.keys[k].time + delta);
                    if (!idx) throw new Error("关键帧时间间隔发生变化");
                    p.setSelectedAtKey(idx, true);
                }
            }
            // AE can clear another property's selection while rebuilding keys.
            // Re-select all moved keys only after every property is finished.
            for (j = 0; j < jobs.length; j++) {
                var job = jobs[j], p = job.prop;
                p.propertyGroup(p.propertyDepth).selected = true;
                p.selected = true;
                for (k = 0; k < job.original.length; k++) {
                    if (!job.original[k].wasSelected) p.setSelectedAtKey(findKeyAtTime(p, job.original[k].time), false);
                }
                for (k = 0; k < job.keys.length; k++) {
                    p.setSelectedAtKey(findKeyAtTime(p, job.keys[k].time + delta), true);
                }
            }
        } catch (err) {
            var rollbackError = "";
            for (j = touched.length - 1; j >= 0; j--) {
                try { restoreOriginal(touched[j]); }
                catch (restoreErr) { rollbackError += "\n" + String(restoreErr); }
            }
            throw new Error(String(err) + (rollbackError ? "\n自动恢复未完成，请撤销：" + rollbackError : "\n已恢复原关键帧。"));
        }
    }

    function containsIndex(indexes, index) {
        for (var i = 0; i < indexes.length; i++) if (indexes[i] === index) return true;
        return false;
    }

    function applyShiftStyle(p, index, d) {
        p.setInterpolationTypeAtKey(index, d.inInterp, d.outInterp);
        if (d.restoreEase) {
            if (d.temporalAutoBezier !== null) p.setTemporalAutoBezierAtKey(index, false);
            if (d.temporalContinuous !== null) p.setTemporalContinuousAtKey(index, d.temporalContinuous);
            if (d.inEase !== null && d.outEase !== null) p.setTemporalEaseAtKey(index, d.inEase, d.outEase);
            if (d.temporalAutoBezier !== null) p.setTemporalAutoBezierAtKey(index, d.temporalAutoBezier);
        }
        if (d.isSpatial) {
            if (d.spatialAutoBezier !== null) p.setSpatialAutoBezierAtKey(index, false);
            if (d.spatialContinuous !== null) p.setSpatialContinuousAtKey(index, d.spatialContinuous);
            if (d.inSpatialTangent !== null && d.outSpatialTangent !== null) p.setSpatialTangentsAtKey(index, d.inSpatialTangent, d.outSpatialTangent);
            if (d.spatialAutoBezier !== null) p.setSpatialAutoBezierAtKey(index, d.spatialAutoBezier);
        }
        if (d.label !== null && p.setLabelAtKey) p.setLabelAtKey(index, d.label);
    }

    function restoreOriginal(job) {
        var p = job.prop, keys = job.original, k;
        while (p.numKeys) p.removeKey(p.numKeys);
        for (k = 0; k < keys.length; k++) p.setValueAtTime(keys[k].time, keys[k].value);
        for (k = 0; k < keys.length; k++) applyShiftStyle(p, k + 1, keys[k]);
        for (k = 0; k < keys.length; k++) {
            if (keys[k].roving === true) p.setRovingAtKey(k + 1, true);
            p.setSelectedAtKey(k + 1, keys[k].wasSelected);
        }
    }










    function moveKeysToTime(prop, selectedIndexes, keyData, targetTime) {
        var keyToKeep = chooseKeyClosestToTime(keyData, targetTime);

        selectedIndexes.sort(function (a, b) {
            return b - a;
        });

        for (var i = 0; i < selectedIndexes.length; i++) {
            prop.removeKey(selectedIndexes[i]);
        }

        var newIndex = findKeyAtTime(prop, targetTime);

        if (newIndex === 0) {
            newIndex = prop.addKey(targetTime);
        }

        applyKey(prop, newIndex, keyToKeep);

        return newIndex;
    }

    function captureKey(prop, keyIndex) {
        var data = {};

        data.time = prop.keyTime(keyIndex);
        data.value = cloneValue(prop.keyValue(keyIndex));

        data.inInterp = prop.keyInInterpolationType(keyIndex);
        data.outInterp = prop.keyOutInterpolationType(keyIndex);

        data.restoreEase = isBezier(data.inInterp) || isBezier(data.outInterp);

        if (data.restoreEase) {
            data.inEase = safeCall(function () {
                return cloneEaseArray(prop.keyInTemporalEase(keyIndex));
            }, null);

            data.outEase = safeCall(function () {
                return cloneEaseArray(prop.keyOutTemporalEase(keyIndex));
            }, null);

            data.temporalContinuous = safeCall(function () {
                return prop.keyTemporalContinuous(keyIndex);
            }, null);

            data.temporalAutoBezier = safeCall(function () {
                return prop.keyTemporalAutoBezier(keyIndex);
            }, null);
        }

        data.isSpatial = isSpatialProperty(prop);

        if (data.isSpatial) {
            data.inSpatialTangent = safeCall(function () {
                return cloneValue(prop.keyInSpatialTangent(keyIndex));
            }, null);

            data.outSpatialTangent = safeCall(function () {
                return cloneValue(prop.keyOutSpatialTangent(keyIndex));
            }, null);

            data.spatialContinuous = safeCall(function () {
                return prop.keySpatialContinuous(keyIndex);
            }, null);

            data.spatialAutoBezier = safeCall(function () {
                return prop.keySpatialAutoBezier(keyIndex);
            }, null);

            data.roving = safeCall(function () {
                return prop.keyRoving(keyIndex);
            }, null);
        }

        data.label = safeCall(function () {
            return prop.keyLabel(keyIndex);
        }, null);

        return data;
    }

    function applyKey(prop, keyIndex, data) {
        prop.setValueAtKey(keyIndex, data.value);

        safeRun(function () {
            prop.setInterpolationTypeAtKey(keyIndex, data.inInterp, data.outInterp);
        });

        if (data.restoreEase) {
            if (data.inEase !== null && data.outEase !== null) {
                safeRun(function () {
                    prop.setTemporalEaseAtKey(keyIndex, data.inEase, data.outEase);
                });
            }

            if (data.temporalContinuous !== null) {
                safeRun(function () {
                    prop.setTemporalContinuousAtKey(keyIndex, data.temporalContinuous);
                });
            }

            if (data.temporalAutoBezier !== null) {
                safeRun(function () {
                    prop.setTemporalAutoBezierAtKey(keyIndex, data.temporalAutoBezier);
                });
            }
        }

        if (data.isSpatial) {
            if (data.inSpatialTangent !== null && data.outSpatialTangent !== null) {
                safeRun(function () {
                    prop.setSpatialTangentsAtKey(keyIndex, data.inSpatialTangent, data.outSpatialTangent);
                });
            }

            if (data.spatialContinuous !== null) {
                safeRun(function () {
                    prop.setSpatialContinuousAtKey(keyIndex, data.spatialContinuous);
                });
            }

            if (data.spatialAutoBezier !== null) {
                safeRun(function () {
                    prop.setSpatialAutoBezierAtKey(keyIndex, data.spatialAutoBezier);
                });
            }

            if (data.roving !== null) {
                safeRun(function () {
                    prop.setRovingAtKey(keyIndex, data.roving);
                });
            }
        }

        if (data.label !== null && prop.setLabelAtKey) {
            safeRun(function () {
                prop.setLabelAtKey(keyIndex, data.label);
            });
        }
    }

    function chooseKeyClosestToTime(keys, targetTime) {
        var best = keys[0];
        var bestDistance = Math.abs(best.time - targetTime);

        for (var i = 1; i < keys.length; i++) {
            var distance = Math.abs(keys[i].time - targetTime);

            if (distance < bestDistance) {
                best = keys[i];
                bestDistance = distance;
            }
        }

        return best;
    }

    function findKeyAtTime(prop, time) {
        if (!prop.numKeys || prop.numKeys < 1) {
            return 0;
        }

        var nearest = prop.nearestKeyIndex(time);
        var epsilon = 0.0000001;

        if (Math.abs(prop.keyTime(nearest) - time) <= epsilon) {
            return nearest;
        }

        return 0;
    }

    function isKeyedProperty(prop) {
        try {
            return prop &&
                prop.propertyType === PropertyType.PROPERTY &&
                prop.numKeys > 0 &&
                prop.selectedKeys &&
                prop.selectedKeys.length > 0;
        } catch (e) {
            return false;
        }
    }

    function isBezier(interp) {
        return interp === KeyframeInterpolationType.BEZIER;
    }

    function isSpatialProperty(prop) {
        return prop.propertyValueType === PropertyValueType.TwoD_SPATIAL ||
            prop.propertyValueType === PropertyValueType.ThreeD_SPATIAL;
    }

    function cloneEaseArray(arr) {
        if (!arr) {
            return null;
        }

        var out = [];

        for (var i = 0; i < arr.length; i++) {
            out.push(new KeyframeEase(arr[i].speed, arr[i].influence));
        }

        return out;
    }

    function cloneValue(value) {
        if (value instanceof Array) {
            var out = [];

            for (var i = 0; i < value.length; i++) {
                out.push(cloneValue(value[i]));
            }

            return out;
        }

        return value;
    }

    function safeCall(fn, fallback) {
        try {
            return fn();
        } catch (e) {
            return fallback;
        }
    }

    function safeRun(fn) {
        try {
            fn();
        } catch (e) {
        }
    }
})();
