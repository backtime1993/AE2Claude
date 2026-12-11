(function () {
    var cfg = /*CONFIG*/null;
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) comp = null;
    function inspect() {
        var layers = [], props = [], keys = 0;
        if (comp) {
            var sel = comp.selectedLayers, chosen = comp.selectedProperties;
            for (var i = 0; i < sel.length; i++) layers.push(sel[i].id);
            for (var j = 0; j < chosen.length; j++) {
                var p = chosen[j], selected = p.propertyType === PropertyType.PROPERTY ? p.selectedKeys : [];
                keys += selected ? selected.length : 0;
                var path=[], current=p;
                while (current.parentProperty) {
                    var parent=current.parentProperty;
                    path.unshift(parent.propertyType===PropertyType.INDEXED_GROUP ? current.propertyIndex : current.matchName);
                    current=parent;
                }
                var frames=[];
                for(var k=0;selected && k<selected.length;k++)frames.push(p.keyTime(selected[k]));
                props.push({layer_id:current.id,path:path,name:p.name,matchName:p.matchName,selectedKeys:selected || [],keyTimes:frames});
            }
        }
        var guard=JSON.stringify([app.project.file?app.project.file.fsName:null,app.project.revision,
            comp?comp.id:null,comp?comp.time:null,layers,props]);
        return {guard:guard,compId:comp ? comp.id : null, compName:comp ? comp.name : null, layerIds:layers,
                selectedProperties:props, selectedKeyCount:keys, projectItems:app.project.numItems,
                numLayers:comp ? comp.numLayers : 0, time:comp ? comp.time : null, revision:app.project.revision};
    }
    var before=inspect();
    if (cfg.contextOnly) return JSON.stringify(before);
    function reject(reason) { return JSON.stringify({ok:false,command:cfg.id,error:reason,outcome:"not_started",context:before}); }
    if (cfg.scope !== "project" && !comp) return reject("no_active_comp");
    if (cfg.expectedGuard!=null && cfg.expectedGuard!==before.guard) return reject("selection_or_project_changed");
    if (!cfg.dryRun && !cfg.expectedGuard && (cfg.scope==="keys" || cfg.scope==="property" ||
        (cfg.scope==="wide" && before.selectedProperties.length) || cfg.id==="elastic"))
        return reject("expected_guard_required");
    if (cfg.compId !== null && cfg.compId !== before.compId) return reject("active_comp_changed");
    if (cfg.layerIds !== null && before.layerIds.slice().sort().join(",") !== cfg.layerIds.slice().sort().join(",")) return reject("layer_selection_changed");
    if ((cfg.scope === "layers" || cfg.mode === "layers") && !before.layerIds.length) return reject("select_layers");
    if (cfg.scope === "pair" && before.layerIds.length < 2) return reject("select_two_layers");
    if (cfg.scope === "property" && !before.selectedProperties.length) return reject("select_properties");
    if (cfg.scope === "keys" && !before.selectedKeyCount) return reject("select_keyframes");
    if (cfg.scope === "wide" && !before.layerIds.length && !before.selectedProperties.length && !cfg.whole) return reject("whole_comp_required");
    if (cfg.target_comp_id && !(app.project.itemByID(cfg.target_comp_id) instanceof CompItem)) return reject("invalid_destination_comp");
    if (cfg.id==="cosine-sway") {
        var chosen=comp.selectedLayers;
        cfg.useOriginal=Boolean(cfg.hasOriginal);
        for (var i=0;i<chosen.length && cfg.useOriginal;i++) {
            var fx=chosen[i].property("ADBE Effect Parade");
            var existing=fx && fx.property("AC FX [ZBH] Controls");
            cfg.useOriginal=Boolean(fx && !fx.property("AE2Claude Sway Strength") &&
                ((existing && existing.matchName==="Pseudo/MHAC PrCtrl ZBH 9") || fx.canAddProperty("Pseudo/MHAC PrCtrl ZBH 9")));
        }
        if (cfg.mode==="original" && !cfg.useOriginal) return reject("animation_composer_cosine_preset_unavailable");
    }
    var keyCommand=cfg.id==="shift-keys" || cfg.id==="align-keys" || cfg.id==="key-at-cti";
    if (cfg.dryRun && !keyCommand && (cfg.id!=="cosine-sway" || cfg.useOriginal))
        return JSON.stringify({ok:true,command:cfg.id,mode:cfg.mode,outcome:"plan",context:before,guard:before.guard,
            detail:cfg.useOriginal?{backend:"panel_preset"}:null});

    var __mode__=cfg.mode, panelKeys={ctrlKey:cfg.mode==="ctrl", altKey:cfg.mode==="alt",shiftKey:false};
    var messages=[];
    function alert(message) { messages.push(String(message)); }
    function applyExpression(expression) {
        var selected=comp.selectedProperties, targets=[];
        for (var i=0;i<selected.length;i++) if(selected[i].canSetExpression) targets.push(selected[i]);
        if(!targets.length) throw Error("select_expression_capable_properties");
        var saved=[];
        try {
            for(var j=0;j<targets.length;j++) {
                var p=targets[j];
                saved.push({expression:p.expression,enabled:p.expressionEnabled});
                p.expression=expression;
                if(p.expressionError) throw Error(p.expressionError);
            }
        } catch (err) {
            for (var k=saved.length-1;k>=0;k--) {
                targets[k].expression=saved[k].expression;
                if(saved[k].expression) targets[k].expressionEnabled=saved[k].enabled;
            }
            throw err;
        }
        return {properties:targets.length};
    }
    function addEffect(matchName) {
        var layers=comp.selectedLayers, groups=[];
        for(var i=0;i<layers.length;i++){
            var group=layers[i].property("ADBE Effect Parade");
            if(layers[i].locked || !group || !group.canAddProperty(matchName)) throw Error("effect_unavailable: "+matchName);
            groups.push(group);
        }
        for(var j=0;j<groups.length;j++) groups[j].addProperty(matchName);
        return {layers:groups.length,matchName:matchName};
    }
    function perform() {
        /*PAYLOAD*/
    }
    var undo=false;
    try {
        if(cfg.risk!=="read" && !cfg.dryRun){app.beginUndoGroup("MoBar "+cfg.id);undo=true;}
        var detail=perform();
        var after=inspect();
        var problem = messages.length ? messages.join("\n") : null;
        if(detail && detail.ok===false) problem=detail.error||detail.message||"command_failed";
        if(typeof detail==="string" && (/^(no_|invalid_|error|time_outside_comp|empty_range)/i.test(detail) ||
            (cfg.id==="white-flash" && detail!=="white_flash_created"))) problem=detail;
        var outcome="executed";
        if(cfg.planSelection || cfg.dryRun)outcome="plan";
        if(problem)outcome="inspect";
        if(detail && detail.outcome)outcome=detail.outcome;
        if(problem && (cfg.planSelection || cfg.dryRun))outcome="not_started";
        return JSON.stringify({ok:!problem,command:cfg.id,mode:cfg.mode,guard:before.guard,outcome:outcome,
            error:problem,detail:detail===undefined?null:detail,before:before,after:after});
    } catch(e) {
        return JSON.stringify({ok:false, command:cfg.id, error:String(e),outcome:"inspect",before:before});
    } finally { if(undo)app.endUndoGroup(); }
})();
