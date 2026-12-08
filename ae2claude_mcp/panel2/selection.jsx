// Resolve every requested target before changing the timeline selection.
function resolveSelection(spec) {
    var layers=[], properties=[];
    for (var i=0; i<spec.layer_ids.length; i++) {
        var layer=app.project.layerByID(spec.layer_ids[i]);
        if (!layer || layer.containingComp.id!==comp.id) throw Error("layer_not_in_active_comp");
        layers.push(layer);
    }
    for (var j=0; j<spec.properties.length; j++) {
        var item=spec.properties[j], property=app.project.layerByID(item.layer_id);
        for (var n=0; n<item.path.length; n++) {
            var step=item.path[n];
            if (!property || property.propertyType===PropertyType.PROPERTY) throw Error("invalid_property_path");
            if (typeof step==="string" && property.propertyType===PropertyType.INDEXED_GROUP) {
                var found=0;
                for (var x=1;x<=property.numProperties;x++) if (property.property(x).matchName===step) found++;
                if (found!==1) throw Error("ambiguous_or_missing_match_name_use_index");
            }
            property=property.property(step);
            if (!property || (typeof step==="string" && property.matchName!==step)) throw Error("invalid_property_path");
        }
        for (var k=0;item.keys && k<item.keys.length;k++) {
            if (property.propertyType!==PropertyType.PROPERTY || item.keys[k]>property.numKeys) throw Error("invalid_key_index");
        }
        properties.push({property:property,keys:item.keys});
    }
    return {layers:layers,properties:properties};
}
function existingSelection() {
    var selected=comp.selectedProperties, items=[];
    for (var i=0;i<selected.length;i++) {
        var p=selected[i];
        items.push({property:p,keys:p.propertyType===PropertyType.PROPERTY ? (p.selectedKeys || []) : []});
    }
    return {layers:comp.selectedLayers,properties:items};
}
function applySelection(target) {
    var old=existingSelection();
    for (var i=old.properties.length-1;i>=0;i--) {
        var item=old.properties[i];
        for (var k=0;k<item.keys.length;k++) item.property.setSelectedAtKey(item.keys[k],false);
        item.property.selected=false;
    }
    for (var j=0;j<old.layers.length;j++) old.layers[j].selected=false;
    for (var n=0;n<target.layers.length;n++) target.layers[n].selected=true;
    for (var x=0;x<target.properties.length;x++) {
        var chosen=target.properties[x];
        chosen.property.selected=true;
        if (chosen.keys && chosen.property.propertyType===PropertyType.PROPERTY) {
            var selected=chosen.property.selectedKeys || [];
            for (var n=selected.length-1;n>=0;n--) {
                if (chosen.keys.indexOf(selected[n])<0) chosen.property.setSelectedAtKey(selected[n],false);
            }
            for (var t=0;t<chosen.keys.length;t++) chosen.property.setSelectedAtKey(chosen.keys[t],true);
            if ((chosen.property.selectedKeys || []).length!==chosen.keys.length) throw Error("key_selection_mismatch");
        }
        if (!chosen.property.selected) throw Error("property_not_selectable");
    }
}
var wanted;
try { wanted=resolveSelection(cfg); }
catch (err) {return {ok:false,error:String(err),outcome:"not_started"};}
if (cfg.planSelection) return {ok:true,validated:true};
var initial=existingSelection();
try {applySelection(wanted);}
catch (err) {applySelection(initial);throw err;}
return {selectedLayers:wanted.layers.length,requestedProperties:wanted.properties.length};
