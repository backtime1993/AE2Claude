// Editable layer-space motion using AE's standard expression controls.
var positionCode = [
    "// AE2Claude Cosine position",
    'function control(label) { return effect("AE2Claude Sway " + label)(1).value; }',
    'var t = time - inPoint, scale = control("Strength") / 100;',
    'var range = control("XY range");',
    'var x = range[0] * scale * Math.cos(t * control("X frequency") + control("X phase"));',
    'var y = range[1] * scale * Math.cos(t * control("Y frequency") + control("Y phase"));',
    'value.length === 3 ? [value[0] + x, value[1] + y, value[2]] : [value[0] + x, value[1] + y];'
].join("\n");
var rotationCode = [
    "// AE2Claude Cosine rotation",
    'function control(label) { return effect("AE2Claude Sway " + label)(1).value; }',
    'var phase = (time - inPoint - control("Rotation delay")) * control("Rotation frequency");',
    'value + control("Angle") * control("Strength") / 100 * Math.cos(phase);'
].join("\n");
var slider = "ADBE Slider Control";
var specs = [
    ["Strength", slider, 100], ["XY range", "ADBE Point Control", [150, 50]],
    ["X frequency", slider, 2], ["Y frequency", slider, 3],
    ["X phase", slider, 0], ["Y phase", slider, 1.5],
    ["Rotation frequency", slider, 2], ["Angle", "ADBE Angle Control", -10],
    ["Rotation delay", slider, 1]
];

var layers = comp.selectedLayers, jobs = [], reused = 0;
function sameExpression(a, b) {return a.replace(/\r\n?/g,"\n") === b;}
for (var i = 0; i < layers.length; i++) {
    var layer = layers[i], group = layer.property("ADBE Effect Parade");
    var tr = layer.property("ADBE Transform Group");
    var pos = tr && tr.property("ADBE Position"), rot = tr && tr.property("ADBE Rotate Z");
    if (layer.locked || !group || !pos || !rot || pos.dimensionsSeparated ||
        !pos.canSetExpression || !rot.canSetExpression)
        return {ok:false, outcome:"not_started", error:"unsupported_layer", layerId:layer.id};

    var own = sameExpression(pos.expression, positionCode) && sameExpression(rot.expression, rotationCode);
    if (!own && (pos.expression || rot.expression || group.property("AC FX [ZBH] Controls")))
        return {ok:false, outcome:"not_started", error:"existing_animation_controls", layerId:layer.id};
    for (var j = 0; j < specs.length; j++) {
        var name = "AE2Claude Sway " + specs[j][0], fx = group.property(name);
        if (own ? (!fx || fx.matchName !== specs[j][1]) : (fx || !group.canAddProperty(specs[j][1])))
            return {ok:false, outcome:"not_started", error:"control_conflict", control:name, layerId:layer.id};
    }
    if (own) reused++;
    else jobs.push({group:group, position:pos, rotation:rot, added:0});
}
if (cfg.dryRun) return {ok:true, outcome:"plan", backend:"ae_controls", planned:jobs.length, reused:reused};
try {
    for (var i = 0; i < jobs.length; i++) {
        var job = jobs[i];
        for (var j = 0; j < specs.length; j++) {
            var control = job.group.addProperty(specs[j][1]);
            job.added++;
            control.name = "AE2Claude Sway " + specs[j][0];
            control.property(1).setValue(specs[j][2]);
        }
        job.position.expression = positionCode;
        job.rotation.expression = rotationCode;
        if (job.position.expressionError || job.rotation.expressionError)
            throw Error(job.position.expressionError || job.rotation.expressionError);
    }
} catch (err) {
    for (var i = jobs.length - 1; i >= 0; i--) {
        var job = jobs[i];
        if (!job.added) continue;
        job.position.expression = "";
        job.rotation.expression = "";
        for (var j = 0; j < job.added; j++) job.group.property(job.group.numProperties).remove();
    }
    throw err;
}
return {ok:true, backend:"ae_controls", applied:jobs.length, reused:reused};
