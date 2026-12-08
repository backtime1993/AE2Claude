function strongClearSelection(comp) {
        for (var round = 0; round < 4; round++) {
            var props = comp.selectedProperties;
            if (!props || props.length === 0) {
                break;
            }

            for (var i = props.length - 1; i >= 0; i--) {
                try {
                    props[i].selected = false;
                } catch (e) {}
            }
        }
    }

    function getPosPinsGroupsFromLayer(layer) {
        var result = [];
        var effects = layer.property("ADBE Effect Parade");

        if (!effects) {
            return result;
        }

        for (var i = 1; i <= effects.numProperties; i++) {
            var effect = effects.property(i);
            if (effect && effect.matchName === "ADBE FreePin3") {
                collectByMatchName(effect, "ADBE FreePin3 PosPins", result);
            }
        }

        return result;
    }

    function collectByMatchName(root, matchName, out) {
        if (!root) {
            return;
        }

        if (root.matchName === matchName) {
            out.push(root);
            return;
        }

        if (!root.numProperties) {
            return;
        }

        for (var i = 1; i <= root.numProperties; i++) {
            try {
                collectByMatchName(root.property(i), matchName, out);
            } catch (e) {}
        }
    }

    function addTargetsFromGroup(posPinsGroup, layer, firstCreatedIsLast, count, mode, targets) {
        var total = posPinsGroup.numProperties;

        if (total <= 0) {
            return {
                selected: 0,
                excluded: 0,
                tooLarge: 0
            };
        }

        var order = [];

        if (firstCreatedIsLast) {
            for (var i = total; i >= 1; i--) {
                order.push(i);
            }
        } else {
            for (var j = 1; j <= total; j++) {
                order.push(j);
            }
        }

        var safeCount = count;
        var tooLarge = 0;

        if (safeCount > total) {
            safeCount = total;
            tooLarge = 1;
        }

        var start;
        var end;
        var excluded = 0;

        if (mode === "remaining") {
            start = safeCount;
            end = order.length;
            excluded = safeCount;
        } else if (mode === "last") {
            start = order.length - safeCount;
            end = order.length;
        } else {
            start = 0;
            end = safeCount;
        }

        for (var k = start; k < end; k++) {
            var pin = posPinsGroup.property(order[k]);
            var pos = findFirstByMatchName(pin, "ADBE FreePin3 PosPin Position");

            if (pos) {
                targets.push({
                    layer: layer,
                    pin: pin,
                    position: pos
                });
            }
        }

        return {
            selected: end - start,
            excluded: excluded,
            tooLarge: tooLarge
        };
    }

    function findFirstByMatchName(root, matchName) {
        if (!root) {
            return null;
        }

        if (root.matchName === matchName) {
            return root;
        }

        if (!root.numProperties) {
            return null;
        }

        for (var i = 1; i <= root.numProperties; i++) {
            try {
                var found = findFirstByMatchName(root.property(i), matchName);
                if (found) {
                    return found;
                }
            } catch (e) {}
        }

        return null;
    }

    function countSelectedPuppetPositions(comp) {
        var props = comp.selectedProperties;
        var count = 0;

        for (var i = 0; i < props.length; i++) {
            try {
                if (props[i].matchName === "ADBE FreePin3 PosPin Position") {
                    count++;
                }
            } catch (e) {}
        }

        return count;
    }


var targets = [], layers = comp.selectedLayers;
for (var i=0; i<layers.length; i++) {
    var groups=getPosPinsGroupsFromLayer(layers[i]);
    for (var j=0; j<groups.length; j++)
        addTargetsFromGroup(groups[j],layers[i],true,cfg.count,__mode__,targets);
}
if (!targets.length) throw Error("no_matching_pins");
strongClearSelection(comp);
for (var i=0; i<targets.length; i++) {
    targets[i].pin.selected=true;
    targets[i].position.selected=true;
}
var count=0;
for (var i=0; i<targets.length; i++) if (targets[i].position.selected) count++;
if (count!==targets.length) throw Error("pin_selection_incomplete "+count+"/"+targets.length);
return {selected:count};
