var targetComp=app.project.itemByID(cfg.target_comp_id);if(!(targetComp instanceof CompItem))throw Error("invalid_destination_comp");var buf={_layerBuffer:comp.selectedLayers,_layerSourceComp:comp};
                buf._layerParentMap = {};
                buf._layerSelectedIndices = {};
                for (var i = 0; i < buf._layerBuffer.length; i++) {
                    var ly = buf._layerBuffer[i];
                    buf._layerSelectedIndices[ly.id] = true;
                    if (ly.parent !== null) {
                        buf._layerParentMap[ly.id] = ly.parent.id;
                    }
                }

                var minIn = Infinity;
                for (var i = 0; i < buf._layerBuffer.length; i++) {
                    if (buf._layerBuffer[i].inPoint < minIn) minIn = buf._layerBuffer[i].inPoint;
                }
                buf._layerRefTime = minIn;

            var diff = targetComp.time - buf._layerRefTime;
            var pasted = [];
            var sourceToNew = {};

            for (var i = buf._layerBuffer.length - 1; i >= 0; i--) {
                var src = buf._layerBuffer[i], donor = null, newLayer;
                var sourceId = src.id, parentId = buf._layerParentMap[sourceId];
                if (targetComp === buf._layerSourceComp) {
                    newLayer = src.duplicate();
                } else {
                    donor = src.duplicate();
                    try {
                        if (parentId && buf._layerSelectedIndices[parentId]) donor.setParentWithJump(null);
                        else donor.parent = null;
                        donor.copyToComp(targetComp);
                        newLayer = targetComp.layer(1);
                    } finally { donor.remove(); }
                }
                if (parentId && buf._layerSelectedIndices[parentId]) newLayer.setParentWithJump(null);
                else newLayer.parent = null;
                sourceToNew[sourceId] = newLayer;
                pasted.push(newLayer);
            }
            for (var sourceId in buf._layerParentMap) {
                var parentId = buf._layerParentMap[sourceId];
                if (sourceToNew[sourceId] && sourceToNew[parentId]) {
                    sourceToNew[sourceId].setParentWithJump(sourceToNew[parentId]);
                }
            }

            // 第三轮：偏移时间（先根层，再子层）
            for (var k = 0; k < pasted.length; k++) {
                if (pasted[k].parent === null) {
                    pasted[k].startTime += diff;
                }
            }
            for (var k = 0; k < pasted.length; k++) {
                if (pasted[k].parent !== null) {
                    pasted[k].startTime += diff;
                }
            }

            // 选中新图层
            for (var j = 1; j <= targetComp.numLayers; j++)
                targetComp.layer(j).selected = false;
            for (var k = 0; k < pasted.length; k++)
                pasted[k].selected = true;

return {layerIds:(function(){var a=[];for(var i=0;i<pasted.length;i++)a.push(pasted[i].id);return a;})()};
