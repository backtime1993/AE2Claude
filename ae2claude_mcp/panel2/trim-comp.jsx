/* Comp Trimmer MoBar adapter. Original six actions retained in one shared file.
   Origin: installed Comp Trimmer.jsx, SHA256: 9c9d56306c2e4fc9dfbae3bcea2e82b839f9c8e1b3c11f2fabaccd83edfb64d5
   Changes: remove panel UI; one undo group; supported selection/viewer APIs; ordinary layer trims. */
var MoBarCompTrimmer = (function () {
    function clearPropertySelection(comp) {
        var properties = comp.selectedProperties;
        for (var i = 0; i < properties.length; i++) properties[i].selected = false;
    }


    // ===== 共用工具函数 =====
    function saveKeyInterpolation(prop, keyIndex) {
        var keyInfo = {
            inInterpolationType: prop.keyInInterpolationType(keyIndex),
            inSpatialTangent: null,
            inTemporalEase: prop.keyInTemporalEase(keyIndex),
            isSpatialContinuous: false,
            label: 0,
            outInterpolationType: prop.keyOutInterpolationType(keyIndex),
            outSpatialTangent: null,
            outTemporalEase: prop.keyOutTemporalEase(keyIndex),
            roving: false
        };
        if (prop.isSpatial) {
            try {
                keyInfo.inSpatialTangent = prop.keyInSpatialTangent(keyIndex);
                keyInfo.outSpatialTangent = prop.keyOutSpatialTangent(keyIndex);
                keyInfo.isSpatialContinuous = prop.keySpatialContinuous(keyIndex);
                try { keyInfo.roving = prop.keyRoving(keyIndex); } catch (e) {}
            } catch (e) {}
        }
        try {
            if (typeof prop.keyLabel === "function") {
                keyInfo.label = prop.keyLabel(keyIndex);
            }
        } catch (e) {}
        return keyInfo;
    }

    function applyKeyInterpolation(prop, keyIndex, keyInfo) {
        try {
            prop.setInterpolationTypeAtKey(keyIndex, keyInfo.inInterpolationType, keyInfo.outInterpolationType);
            if (keyInfo.inInterpolationType === KeyframeInterpolationType.BEZIER || keyInfo.outInterpolationType === KeyframeInterpolationType.BEZIER) {
                try { prop.setTemporalEaseAtKey(keyIndex, keyInfo.inTemporalEase, keyInfo.outTemporalEase); } catch (e) {}
            }
            if (prop.isSpatial) {
                try {
                    if (keyInfo.inSpatialTangent && keyInfo.outSpatialTangent) {
                        prop.setSpatialTangentsAtKey(keyIndex, keyInfo.inSpatialTangent, keyInfo.outSpatialTangent);
                    }
                    if (keyInfo.isSpatialContinuous) {
                        try { prop.setSpatialContinuousAtKey(keyIndex, keyInfo.isSpatialContinuous); } catch (e) {}
                    }
                    if (keyInfo.roving && typeof prop.setRovingAtKey === "function") {
                        try { prop.setRovingAtKey(keyIndex, keyInfo.roving); } catch (e) {}
                    }
                } catch (e) {}
            }
            try {
                if (keyInfo.label && typeof prop.setLabelAtKey === "function") {
                    prop.setLabelAtKey(keyIndex, keyInfo.label);
                }
            } catch (e) {}
        } catch (e) {}
    }

    function compensateKeyframes(prop, offset) {
        if (prop.numKeys > 0) {
            var keyData = [];
            for (var k = 1; k <= prop.numKeys; k += 1) {
                keyData.push({
                    interpolation: saveKeyInterpolation(prop, k),
                    time: prop.keyTime(k),
                    value: prop.keyValue(k)
                });
            }
            for (var k = prop.numKeys; k >= 1; k--) {
                prop.removeKey(k);
            }
            for (var k = 0; k < keyData.length; k += 1) {
                var newTime = keyData[k].time - offset;
                var newKeyIndex = prop.addKey(newTime);
                prop.setValueAtKey(newKeyIndex, keyData[k].value);
                applyKeyInterpolation(prop, newKeyIndex, keyData[k].interpolation);
            }
        }
    }

    function shiftCompMarkers(markers, offset) {
        var saved = [], k;
        // Snapshot all values before destination times can overwrite old markers.
        for (k = 1; k <= markers.numKeys; k++)
            saved.push({time: markers.keyTime(k), value: markers.keyValue(k)});
        while (markers.numKeys) markers.removeKey(markers.numKeys);
        for (k = 0; k < saved.length; k++)
            markers.setValueAtTime(saved[k].time - offset, saved[k].value);
    }

    function compensateLayerMarkers(layer, offset) {
        try {
            var markerProp = layer.property("Marker");
            if (markerProp && markerProp.numKeys > 0) {
                var markerData = [];
                for (var k = 1; k <= markerProp.numKeys; k += 1) {
                    markerData.push({ time: markerProp.keyTime(k), value: markerProp.keyValue(k) });
                }
                for (var k = markerProp.numKeys; k >= 1; k--) {
                    markerProp.removeKey(k);
                }
                for (var k = 0; k < markerData.length; k += 1) {
                    markerProp.setValueAtTime(markerData[k].time - offset, markerData[k].value);
                }
            }
        } catch (e) {}
    }

    function processPropertyGroup(propGroup, offset) {
        for (var p = 1; p <= propGroup.numProperties; p += 1) {
            var prop = propGroup.property(p);
            if (prop.propertyType === PropertyType.PROPERTY && prop.canSetExpression) {
                compensateKeyframes(prop, offset);
            } else if (prop.propertyType === PropertyType.INDEXED_GROUP || prop.propertyType === PropertyType.NAMED_GROUP) {
                processPropertyGroup(prop, offset);
            }
        }
    }

    function clearAllKeyframeSelection(propGroup) {
        for (var p = 1; p <= propGroup.numProperties; p += 1) {
            var prop = propGroup.property(p);
            if (prop.propertyType === PropertyType.PROPERTY) {
                if (prop.numKeys > 0) {
                    for (var k = 1; k <= prop.numKeys; k += 1) {
                        try { prop.setSelectedAtKey(k, false); } catch (e) {}
                    }
                }
            } else if (prop.propertyType === PropertyType.INDEXED_GROUP || prop.propertyType === PropertyType.NAMED_GROUP) {
                clearAllKeyframeSelection(prop);
            }
        }
    }

    // ===== 按钮1: 将合成结束点设置到时间指示器位置 (+1帧) =====

    function setEndPoint_Plain() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time + comp.frameDuration;
        var selectedLayers = comp.selectedLayers;
        if (selectedLayers.length === 0) {
            if (comp.time > 0) {
                comp.duration = currentTime;
            }
            return;
        }
        var allAreCompLayers = true;
        for (var i = 0; i < selectedLayers.length; i += 1) {
            if (!(selectedLayers[i].source instanceof CompItem)) {
                allAreCompLayers = false;
                break;
            }
        }
        if (!allAreCompLayers) return;

        try {
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                var layerStartTime = layer.startTime;
                if (currentTime <= layerStartTime) continue;
                var layerOutPoint = layer.outPoint;
                var oriEndTime = layerStartTime + layer.source.duration;
                layer.source.duration = currentTime - layerStartTime;
                if (Math.abs(layerOutPoint - oriEndTime) < 0.001) {
                    layer.outPoint = currentTime;
                }
            }
        } catch (e) {}

    }

    function setEndPoint_Ctrl() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time + comp.frameDuration;
        var selectedLayers = comp.selectedLayers;
        if (selectedLayers.length === 0) {
            if (comp.time > 0) {
                comp.duration = currentTime;
            }
            return;
        }
        var allAreCompLayers = true;
        for (var i = 0; i < selectedLayers.length; i += 1) {
            if (!(selectedLayers[i].source instanceof CompItem)) {
                allAreCompLayers = false;
                break;
            }
        }
        if (!allAreCompLayers) return;

        try {
            function recurProc(targetComp, newDuration, oldDuration) {
                var compId = targetComp.id;
                if (processedComps[compId]) return;
                processedComps[compId] = true;
                if (newDuration <= oldDuration) return;
                var processedSources = {};
                for (var i = 1; i <= targetComp.numLayers; i += 1) {
                    var layer = targetComp.layer(i);
                    if (!(layer.source instanceof CompItem)) continue;
                    var sourceComp = layer.source;
                    var sourceId = sourceComp.id;
                    if (processedSources[sourceId]) continue;
                    processedSources[sourceId] = true;
                    var layerStartTime = layer.startTime;
                    var layerEndTime = layerStartTime + sourceComp.duration;
                    var layerOutPoint = layer.outPoint;
                    if (layerEndTime <= (oldDuration - (1 / targetComp.frameRate))) continue;
                    if (layerEndTime >= newDuration) {
                        if (((oldDuration - (1 / targetComp.frameRate)) < layerOutPoint) && (layerOutPoint < newDuration)) {
                            layer.outPoint = newDuration;
                        }
                        continue;
                    }
                    if (((oldDuration - (1 / targetComp.frameRate)) < layerEndTime) && (layerEndTime < newDuration)) {
                        var sourceOldDuration = sourceComp.duration;
                        var sourceNewDuration = newDuration - layerStartTime;
                        sourceComp.duration = sourceNewDuration;
                        var newLayerOutPoint = layer.outPoint;
                        if (((oldDuration - (1 / targetComp.frameRate)) < newLayerOutPoint) && (newLayerOutPoint < newDuration)) {
                            layer.outPoint = newDuration;
                        }
                        recurProc(sourceComp, sourceNewDuration, sourceOldDuration);
                    }
                }
            }
            var processedComps = {};
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                var layerStartTime = layer.startTime;
                if (currentTime <= layerStartTime) continue;
                var layerOutPoint = layer.outPoint;
                var sourceComp = layer.source;
                var oldDuration = sourceComp.duration;
                var oriEndTime = layerStartTime + oldDuration;
                var newDuration = currentTime - layerStartTime;
                sourceComp.duration = newDuration;
                if (Math.abs(layerOutPoint - oriEndTime) < 0.001) {
                    layer.outPoint = currentTime;
                }
                recurProc(sourceComp, newDuration, oldDuration);
            }
        } catch (e) {}

    }

    function setEndPoint_Alt() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time + comp.frameDuration;
        var selectedLayers = comp.selectedLayers;
        if (selectedLayers.length === 0) {
            if (comp.time > 0) {
                comp.duration = currentTime;
            }
            return;
        }
        var allAreCompLayers = true;
        for (var i = 0; i < selectedLayers.length; i += 1) {
            if (!(selectedLayers[i].source instanceof CompItem)) {
                allAreCompLayers = false;
                break;
            }
        }
        if (!allAreCompLayers) return;

        try {
            function recurProc(targetComp, newDuration, oldDuration) {
                var compId = targetComp.id;
                if (processedComps[compId]) return;
                processedComps[compId] = true;
                if (newDuration <= oldDuration) return;
                for (var j = 1; j <= targetComp.numLayers; j += 1) {
                    var nonCompLayer = targetComp.layer(j);
                    if (nonCompLayer.source instanceof CompItem) continue;
                    var layerOutPoint = nonCompLayer.outPoint;
                    if (layerOutPoint <= (oldDuration - (1 / targetComp.frameRate)) || layerOutPoint >= newDuration) continue;
                    if (((oldDuration - (1 / targetComp.frameRate)) < layerOutPoint) && (layerOutPoint < newDuration)) {
                        nonCompLayer.outPoint = newDuration;
                    }
                }
                var processedSources = {};
                for (var i = 1; i <= targetComp.numLayers; i += 1) {
                    var layer = targetComp.layer(i);
                    if (!(layer.source instanceof CompItem)) continue;
                    var sourceComp = layer.source;
                    var sourceId = sourceComp.id;
                    if (processedSources[sourceId]) continue;
                    processedSources[sourceId] = true;
                    var layerStartTime = layer.startTime;
                    var layerEndTime = layerStartTime + sourceComp.duration;
                    var layerOutPoint = layer.outPoint;
                    if (layerEndTime <= (oldDuration - (1 / targetComp.frameRate))) continue;
                    if (layerEndTime >= newDuration) {
                        if (((oldDuration - (1 / targetComp.frameRate)) < layerOutPoint) && (layerOutPoint < newDuration)) {
                            layer.outPoint = newDuration;
                        }
                        continue;
                    }
                    if (((oldDuration - (1 / targetComp.frameRate)) < layerEndTime) && (layerEndTime < newDuration)) {
                        var sourceOldDuration = sourceComp.duration;
                        var sourceNewDuration = newDuration - layerStartTime;
                        sourceComp.duration = sourceNewDuration;
                        var newLayerOutPoint = layer.outPoint;
                        if (((oldDuration - (1 / targetComp.frameRate)) < newLayerOutPoint) && (newLayerOutPoint < newDuration)) {
                            layer.outPoint = newDuration;
                        }
                        recurProc(sourceComp, sourceNewDuration, sourceOldDuration);
                    }
                }
            }
            var processedComps = {};
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                var layerStartTime = layer.startTime;
                if (currentTime <= layerStartTime) continue;
                var layerOutPoint = layer.outPoint;
                var sourceComp = layer.source;
                var oldDuration = sourceComp.duration;
                var oriEndTime = layerStartTime + oldDuration;
                var newDuration = currentTime - layerStartTime;
                sourceComp.duration = newDuration;
                if (Math.abs(layerOutPoint - oriEndTime) < 0.001) {
                    layer.outPoint = currentTime;
                }
                recurProc(sourceComp, newDuration, oldDuration);
            }
        } catch (e) {}

    }

    // ===== 按钮2: 将合成起始点设置到时间指示器位置 =====

    function setStartPoint_Plain() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time;
        var selectedLayers = comp.selectedLayers;

        if (selectedLayers.length > 0) {
            var layerTiming = [];
            var processedSourceComps = [];
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var alreadyProcessed = false;
                    for (var p = 0; p < processedSourceComps.length; p += 1) {
                        if (processedSourceComps[p] === sourceComp) { alreadyProcessed = true; break; }
                    }
                    if (!alreadyProcessed) {
                        processedSourceComps.push(sourceComp);
                        layerTiming.push({ layer: layer, oriInPoint: layer.inPoint, oriOutPoint: layer.outPoint, oriStartTime: layer.startTime });
                    }
                }
            }
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var shouldProcess = false;
                    for (var t = 0; t < layerTiming.length; t += 1) {
                        if (layerTiming[t].layer === layer) { shouldProcess = true; break; }
                    }
                    if (!shouldProcess) continue;
                    var layerStartTime = layer.startTime;
                    var layerEndTime = layerStartTime + sourceComp.duration;
                    if (currentTime >= layerEndTime) continue;
                    var timeOffset = currentTime - layerStartTime;
                    layer.startTime = currentTime;
                    processPropertyGroup(layer, timeOffset);
                    compensateLayerMarkers(layer, timeOffset);
                    for (var j = 1; j <= sourceComp.numLayers; j += 1) {
                        sourceComp.layer(j).startTime -= timeOffset;
                    }
                    shiftCompMarkers(sourceComp.markerProperty, timeOffset);
                    if (timeOffset > 0) {
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                        sourceComp.duration = Math.max(0.001, sourceComp.duration - timeOffset);
                    } else {
                        sourceComp.duration = sourceComp.duration - timeOffset;
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                    }
                }
            }
            for (var i = 0; i < layerTiming.length; i += 1) {
                var data = layerTiming[i];
                if (data.oriStartTime !== data.oriInPoint) {
                    data.layer.inPoint = data.oriInPoint;
                }
                data.layer.outPoint = data.oriOutPoint;
            }
        } else {
            var parentComp = null;
            var targetLayer = null;
            var oriInPoint, oriOutPoint, oriStartTime;
            for (var k = 1; k <= app.project.numItems; k += 1) {
                var item = app.project.item(k);
                if (item instanceof CompItem && item !== comp) {
                    for (var l = 1; l <= item.numLayers; l += 1) {
                        var layer = item.layer(l);
                        if (layer.source === comp) {
                            parentComp = item;
                            targetLayer = layer;
                            oriInPoint = layer.inPoint;
                            oriOutPoint = layer.outPoint;
                            oriStartTime = layer.startTime;
                            break;
                        }
                    }
                    if (parentComp) break;
                }
            }
            if (parentComp && targetLayer) {
                var layerStartTime = targetLayer.startTime;
                if (currentTime >= layerStartTime + comp.duration) {

                    return;
                }
                var trimAmount = currentTime;
                targetLayer.startTime = layerStartTime + trimAmount;
                processPropertyGroup(targetLayer, trimAmount);
                compensateLayerMarkers(targetLayer, trimAmount);
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
                if (oriStartTime !== oriInPoint) {
                    targetLayer.inPoint = oriInPoint;
                }
                targetLayer.outPoint = oriOutPoint;
            } else {
                var trimAmount = currentTime;
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
            }
        }
        for (var i = 1; i <= comp.numLayers; i += 1) {
            clearAllKeyframeSelection(comp.layer(i));
        }
        clearPropertySelection(comp);

    }

    function setStartPoint_Ctrl() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time;
        var selectedLayers = comp.selectedLayers;

        var oriComp = comp;
        var oriTime = currentTime;
        var shouldRecurse = false;
        var recurTimeOffset = 0;
        var processedCompsInRecur = [];
        if (selectedLayers.length > 0) {
            var layerTiming = [];
            var processedSourceComps = [];
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var alreadyProcessed = false;
                    for (var p = 0; p < processedSourceComps.length; p += 1) {
                        if (processedSourceComps[p] === sourceComp) { alreadyProcessed = true; break; }
                    }
                    if (!alreadyProcessed) {
                        processedSourceComps.push(sourceComp);
                        layerTiming.push({ layer: layer, oriInPoint: layer.inPoint, oriOutPoint: layer.outPoint, oriStartTime: layer.startTime });
                    }
                }
            }
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var shouldProcess = false;
                    for (var t = 0; t < layerTiming.length; t += 1) {
                        if (layerTiming[t].layer === layer) { shouldProcess = true; break; }
                    }
                    if (!shouldProcess) continue;
                    var layerStartTime = layer.startTime;
                    var layerEndTime = layerStartTime + sourceComp.duration;
                    if (currentTime >= layerEndTime) continue;
                    var timeOffset = currentTime - layerStartTime;
                    if (timeOffset < 0 && !shouldRecurse) {
                        shouldRecurse = true;
                        recurTimeOffset = timeOffset;
                        processedCompsInRecur.push(sourceComp);
                    }
                    layer.startTime = currentTime;
                    processPropertyGroup(layer, timeOffset);
                    compensateLayerMarkers(layer, timeOffset);
                    for (var j = 1; j <= sourceComp.numLayers; j += 1) {
                        sourceComp.layer(j).startTime -= timeOffset;
                    }
                    shiftCompMarkers(sourceComp.markerProperty, timeOffset);
                    if (timeOffset > 0) {
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                        sourceComp.duration = Math.max(0.001, sourceComp.duration - timeOffset);
                    } else {
                        sourceComp.duration = sourceComp.duration - timeOffset;
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                    }
                }
            }
            for (var i = 0; i < layerTiming.length; i += 1) {
                var data = layerTiming[i];
                if (data.oriStartTime !== data.oriInPoint) {
                    data.layer.inPoint = data.oriInPoint;
                }
                data.layer.outPoint = data.oriOutPoint;
            }
        } else {
            var parentComp = null;
            var targetLayer = null;
            var oriInPoint, oriOutPoint, oriStartTime;
            for (var k = 1; k <= app.project.numItems; k += 1) {
                var item = app.project.item(k);
                if (item instanceof CompItem && item !== comp) {
                    for (var l = 1; l <= item.numLayers; l += 1) {
                        var layer = item.layer(l);
                        if (layer.source === comp) {
                            parentComp = item;
                            targetLayer = layer;
                            oriInPoint = layer.inPoint;
                            oriOutPoint = layer.outPoint;
                            oriStartTime = layer.startTime;
                            break;
                        }
                    }
                    if (parentComp) break;
                }
            }
            if (parentComp && targetLayer) {
                var layerStartTime = targetLayer.startTime;
                if (currentTime >= layerStartTime + comp.duration) {

                    return;
                }
                var trimAmount = currentTime;
                targetLayer.startTime = layerStartTime + trimAmount;
                processPropertyGroup(targetLayer, trimAmount);
                compensateLayerMarkers(targetLayer, trimAmount);
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
                if (oriStartTime !== oriInPoint) {
                    targetLayer.inPoint = oriInPoint;
                }
                targetLayer.outPoint = oriOutPoint;
            } else {
                var trimAmount = currentTime;
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
            }
        }
        if (shouldRecurse && processedCompsInRecur.length > 0) {
            var currentRecurComps = processedCompsInRecur.slice();
            var currentTimeOffset = -recurTimeOffset;
            while (currentRecurComps.length > 0) {
                var nextRecurComps = [];
                var nextTimeOffset = 0;
                var foundNextOffset = false;
                for (var r = 0; r < currentRecurComps.length; r += 1) {
                    var recurComp = currentRecurComps[r];
                    var layersToSelect = [];
                    var processedSources = [];
                    for (var s = 1; s <= recurComp.numLayers; s += 1) {
                        var recurLayer = recurComp.layer(s);
                        if (recurLayer.source && recurLayer.source instanceof CompItem) {
                            if (recurLayer.startTime <= currentTimeOffset) {
                                var alreadyProcessedSource = false;
                                for (var ps = 0; ps < processedSources.length; ps += 1) {
                                    if (processedSources[ps] === recurLayer.source) { alreadyProcessedSource = true; break; }
                                }
                                if (!alreadyProcessedSource) {
                                    processedSources.push(recurLayer.source);
                                    layersToSelect.push(recurLayer);
                                }
                            }
                        }
                    }
                    if (layersToSelect.length > 0) {
                        var layerTiming = [];
                        var processedSourceComps = [];
                        for (var i = 0; i < layersToSelect.length; i += 1) {
                            var layer = layersToSelect[i];
                            var sourceComp = layer.source;
                            var alreadyProcessed = false;
                            for (var p = 0; p < processedSourceComps.length; p += 1) {
                                if (processedSourceComps[p] === sourceComp) { alreadyProcessed = true; break; }
                            }
                            if (!alreadyProcessed) {
                                processedSourceComps.push(sourceComp);
                                layerTiming.push({ layer: layer, oriInPoint: layer.inPoint, oriOutPoint: layer.outPoint, oriStartTime: layer.startTime });
                            }
                        }
                        for (var i = 0; i < layersToSelect.length; i += 1) {
                            var layer = layersToSelect[i];
                            var sourceComp = layer.source;
                            var shouldProcess = false;
                            for (var t = 0; t < layerTiming.length; t += 1) {
                                if (layerTiming[t].layer === layer) { shouldProcess = true; break; }
                            }
                            if (!shouldProcess) continue;
                            var layerStartTime = layer.startTime;
                            var layerEndTime = layerStartTime + sourceComp.duration;
                            if (0 >= layerEndTime) continue;
                            var timeOffset = 0 - layerStartTime;
                            if (timeOffset < 0 && !foundNextOffset) {
                                nextTimeOffset = -timeOffset;
                                foundNextOffset = true;
                            }
                            layer.startTime = 0;
                            processPropertyGroup(layer, timeOffset);
                            compensateLayerMarkers(layer, timeOffset);
                            for (var j = 1; j <= sourceComp.numLayers; j += 1) {
                                sourceComp.layer(j).startTime -= timeOffset;
                            }
                            shiftCompMarkers(sourceComp.markerProperty, timeOffset);
                            if (timeOffset > 0) {
                                sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                                sourceComp.duration = Math.max(0.001, sourceComp.duration - timeOffset);
                            } else {
                                sourceComp.duration = sourceComp.duration - timeOffset;
                                sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                                nextRecurComps.push(sourceComp);
                            }
                        }
                        for (var i = 0; i < layerTiming.length; i += 1) {
                            var data = layerTiming[i];
                            if (data.oriStartTime !== data.oriInPoint) {
                                data.layer.inPoint = data.oriInPoint;
                            }
                            data.layer.outPoint = data.oriOutPoint;
                        }
                    }
                }
                currentRecurComps = nextRecurComps;
                currentTimeOffset = nextTimeOffset;
                if (!foundNextOffset) break;
            }
        }
        for (var i = 1; i <= comp.numLayers; i += 1) {
            clearAllKeyframeSelection(comp.layer(i));
        }
        clearPropertySelection(comp);
        oriComp.openInViewer();
        oriComp.time = oriTime;

    }

    function setStartPoint_Alt() {
        var comp = app.project.activeItem;
        if (!comp || !(comp instanceof CompItem)) return;
        var currentTime = comp.time;
        var selectedLayers = comp.selectedLayers;

        var oriComp = comp;
        var oriTime = currentTime;
        var shouldRecurse = false;
        var recurTimeOffset = 0;
        var processedCompsInRecur = [];
        if (selectedLayers.length > 0) {
            var layerTiming = [];
            var processedSourceComps = [];
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var alreadyProcessed = false;
                    for (var p = 0; p < processedSourceComps.length; p += 1) {
                        if (processedSourceComps[p] === sourceComp) { alreadyProcessed = true; break; }
                    }
                    if (!alreadyProcessed) {
                        processedSourceComps.push(sourceComp);
                        layerTiming.push({ layer: layer, oriInPoint: layer.inPoint, oriOutPoint: layer.outPoint, oriStartTime: layer.startTime });
                    }
                }
            }
            for (var i = 0; i < selectedLayers.length; i += 1) {
                var layer = selectedLayers[i];
                if (layer.source && layer.source instanceof CompItem) {
                    var sourceComp = layer.source;
                    var shouldProcess = false;
                    for (var t = 0; t < layerTiming.length; t += 1) {
                        if (layerTiming[t].layer === layer) { shouldProcess = true; break; }
                    }
                    if (!shouldProcess) continue;
                    var layerStartTime = layer.startTime;
                    var layerEndTime = layerStartTime + sourceComp.duration;
                    if (currentTime >= layerEndTime) continue;
                    var timeOffset = currentTime - layerStartTime;
                    if (timeOffset < 0 && !shouldRecurse) {
                        shouldRecurse = true;
                        recurTimeOffset = timeOffset;
                        processedCompsInRecur.push(sourceComp);
                    }
                    layer.startTime = currentTime;
                    processPropertyGroup(layer, timeOffset);
                    compensateLayerMarkers(layer, timeOffset);
                    for (var j = 1; j <= sourceComp.numLayers; j += 1) {
                        sourceComp.layer(j).startTime -= timeOffset;
                    }
                    shiftCompMarkers(sourceComp.markerProperty, timeOffset);
                    if (timeOffset > 0) {
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                        sourceComp.duration = Math.max(0.001, sourceComp.duration - timeOffset);
                    } else {
                        sourceComp.duration = sourceComp.duration - timeOffset;
                        sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                    }
                }
            }
            for (var i = 0; i < layerTiming.length; i += 1) {
                var data = layerTiming[i];
                if (data.oriStartTime !== data.oriInPoint) {
                    data.layer.inPoint = data.oriInPoint;
                }
                data.layer.outPoint = data.oriOutPoint;
            }
        } else {
            var parentComp = null;
            var targetLayer = null;
            var oriInPoint, oriOutPoint, oriStartTime;
            for (var k = 1; k <= app.project.numItems; k += 1) {
                var item = app.project.item(k);
                if (item instanceof CompItem && item !== comp) {
                    for (var l = 1; l <= item.numLayers; l += 1) {
                        var layer = item.layer(l);
                        if (layer.source === comp) {
                            parentComp = item;
                            targetLayer = layer;
                            oriInPoint = layer.inPoint;
                            oriOutPoint = layer.outPoint;
                            oriStartTime = layer.startTime;
                            break;
                        }
                    }
                    if (parentComp) break;
                }
            }
            if (parentComp && targetLayer) {
                var layerStartTime = targetLayer.startTime;
                if (currentTime >= layerStartTime + comp.duration) {

                    return;
                }
                var trimAmount = currentTime;
                processPropertyGroup(targetLayer, trimAmount);
                compensateLayerMarkers(targetLayer, trimAmount);
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                targetLayer.startTime = layerStartTime + trimAmount;
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
                if (oriStartTime !== oriInPoint) {
                    targetLayer.inPoint = oriInPoint;
                }
                targetLayer.outPoint = oriOutPoint;
            } else {
                var trimAmount = currentTime;
                for (var m = 1; m <= comp.numLayers; m += 1) {
                    comp.layer(m).startTime -= trimAmount;
                }
                shiftCompMarkers(comp.markerProperty, trimAmount);
                comp.workAreaStart = Math.max(0, comp.workAreaStart - trimAmount);
                comp.duration = Math.max(0.001, comp.duration - trimAmount);
                comp.time = 0;
            }
        }
        if (shouldRecurse && processedCompsInRecur.length > 0) {
            var currentRecurComps = processedCompsInRecur.slice();
            var currentTimeOffset = -recurTimeOffset;
            while (currentRecurComps.length > 0) {
                var nextRecurComps = [];
                var nextTimeOffset = 0;
                var foundNextOffset = false;
                var normalLayersToProcess = [];
                for (var r = 0; r < currentRecurComps.length; r += 1) {
                    var recurComp = currentRecurComps[r];
                    var layersToSelect = [];
                    var processedSources = [];
                    for (var s = 1; s <= recurComp.numLayers; s += 1) {
                        var recurLayer = recurComp.layer(s);
                        if (recurLayer.source && recurLayer.source instanceof CompItem) {
                            if (recurLayer.startTime <= currentTimeOffset) {
                                var alreadyProcessedSource = false;
                                for (var ps = 0; ps < processedSources.length; ps += 1) {
                                    if (processedSources[ps] === recurLayer.source) { alreadyProcessedSource = true; break; }
                                }
                                if (!alreadyProcessedSource) {
                                    processedSources.push(recurLayer.source);
                                    layersToSelect.push(recurLayer);
                                }
                            }
                        } else {
                            var timeOffset = 0 - recurLayer.startTime;
                            if (timeOffset < 0 && recurLayer.inPoint <= currentTimeOffset) {
                                normalLayersToProcess.push({ layer: recurLayer, originalOutPoint: recurLayer.outPoint });
                            }
                        }
                    }
                    if (layersToSelect.length > 0) {
                        var layerTiming = [];
                        var processedSourceComps = [];
                        for (var i = 0; i < layersToSelect.length; i += 1) {
                            var layer = layersToSelect[i];
                            var sourceComp = layer.source;
                            var alreadyProcessed = false;
                            for (var p = 0; p < processedSourceComps.length; p += 1) {
                                if (processedSourceComps[p] === sourceComp) { alreadyProcessed = true; break; }
                            }
                            if (!alreadyProcessed) {
                                processedSourceComps.push(sourceComp);
                                layerTiming.push({ layer: layer, oriInPoint: layer.inPoint, oriOutPoint: layer.outPoint, oriStartTime: layer.startTime });
                            }
                        }
                        for (var i = 0; i < layersToSelect.length; i += 1) {
                            var layer = layersToSelect[i];
                            var sourceComp = layer.source;
                            var shouldProcess = false;
                            for (var t = 0; t < layerTiming.length; t += 1) {
                                if (layerTiming[t].layer === layer) { shouldProcess = true; break; }
                            }
                            if (!shouldProcess) continue;
                            var layerStartTime = layer.startTime;
                            var layerEndTime = layerStartTime + sourceComp.duration;
                            if (0 >= layerEndTime) continue;
                            var timeOffset = 0 - layerStartTime;
                            if (timeOffset < 0 && !foundNextOffset) {
                                nextTimeOffset = -timeOffset;
                                foundNextOffset = true;
                            }
                            layer.startTime = 0;
                            processPropertyGroup(layer, timeOffset);
                            compensateLayerMarkers(layer, timeOffset);
                            for (var j = 1; j <= sourceComp.numLayers; j += 1) {
                                sourceComp.layer(j).startTime -= timeOffset;
                            }
                            shiftCompMarkers(sourceComp.markerProperty, timeOffset);
                            if (timeOffset > 0) {
                                sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                                sourceComp.duration = Math.max(0.001, sourceComp.duration - timeOffset);
                            } else {
                                sourceComp.duration = sourceComp.duration - timeOffset;
                                sourceComp.workAreaStart = Math.max(0, sourceComp.workAreaStart - timeOffset);
                                nextRecurComps.push(sourceComp);
                            }
                        }
                        for (var i = 0; i < layerTiming.length; i += 1) {
                            var data = layerTiming[i];
                            if (data.oriStartTime !== data.oriInPoint) {
                                data.layer.inPoint = data.oriInPoint;
                            }
                            data.layer.outPoint = data.oriOutPoint;
                        }
                    }
                }
                for (var nl = 0; nl < normalLayersToProcess.length; nl += 1) {
                    var layerData = normalLayersToProcess[nl];
                    layerData.layer.inPoint = 0;
                    layerData.layer.outPoint = layerData.originalOutPoint;
                }
                currentRecurComps = nextRecurComps;
                currentTimeOffset = nextTimeOffset;
                if (!foundNextOffset) break;
            }
        }
        for (var i = 1; i <= comp.numLayers; i += 1) {
            clearAllKeyframeSelection(comp.layer(i));
        }
        clearPropertySelection(comp);
        oriComp.openInViewer();
        oriComp.time = oriTime;

    }


    function trimOrdinaryLayer(layer, action, time, frameDuration) {
        if (layer.locked) return;
        var reversed = layer.inPoint > layer.outPoint;
        var first = Math.min(layer.inPoint, layer.outPoint);
        var last = Math.max(layer.inPoint, layer.outPoint);
        // Trim only: do not extend a layer or create an empty interval.
        if (time < first - 0.000001 || time >= last - 0.000001) return;
        if (action === "end") {
            var end = Math.min(last, time + frameDuration);
            if (end < last - 0.000001) {
                layer[reversed ? "inPoint" : "outPoint"] = end;
                // Assigning inPoint can also move outPoint on still/generated layers.
                if (reversed) layer.outPoint = first;
            }
        } else if (time > first + 0.000001) {
            layer[reversed ? "outPoint" : "inPoint"] = time;
            if (!reversed) layer.outPoint = last;
        }
    }

    return function (action, keys) {
        if (action !== "end" && action !== "start") throw new Error("Unknown trim action");
        var comp = app.project.activeItem;
        if (!(comp instanceof CompItem)) return "no_active_comp";
        var selected = comp.selectedLayers, ordinary = [], deselected = false;
        for (var i = 0; i < selected.length; i++) {
            if (!(selected[i].source instanceof CompItem)) ordinary.push(selected[i]);
        }
        keys = keys || ScriptUI.environment.keyboardState;
        app.beginUndoGroup(action === "end" ? "Comp Trimmer - End" : "Comp Trimmer - Start");
        try {
            for (var i = 0; i < ordinary.length; i++) {
                trimOrdinaryLayer(ordinary[i], action, comp.time, comp.frameDuration);
            }
            if (selected.length > 0 && ordinary.length === selected.length) return "ok";
            // The existing source-comp actions expect a precomp-only selection.
            deselected = true;
            for (var i = 0; i < ordinary.length; i++) ordinary[i].selected = false;
            if (action === "end") {
                if (keys.ctrlKey) setEndPoint_Ctrl();
                else if (keys.altKey) setEndPoint_Alt();
                else setEndPoint_Plain();
            } else {
                if (keys.ctrlKey) setStartPoint_Ctrl();
                else if (keys.altKey) setStartPoint_Alt();
                else setStartPoint_Plain();
            }
            return "ok";
        } finally {
            try {
                if (deselected) {
                    for (var i = 0; i < ordinary.length; i++) ordinary[i].selected = true;
                }
            } finally { app.endUndoGroup(); }
        }
    };
})();

return MoBarCompTrimmer(cfg.action,panelKeys);
