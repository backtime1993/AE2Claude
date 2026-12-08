/* MoBar: copy frame range directly; never edits the AE project. */
return (function () {
    function snap(value) {
        var n = Math.round(value);
        return Math.abs(value - n) < 0.00001 ? n : value;
    }
    function boundary(time, fd) { return snap(time / fd); }
    function number(value) {
        return String(Math.round(value * 1000000) / 1000000);
    }
    function range(start, end, comp, offset) {
        var fd = comp.frameDuration;
        var first = Math.ceil(boundary(Math.max(0, start), fd));
        var after = Math.ceil(boundary(Math.min(comp.duration, end), fd));
        var empty = end <= start || end <= 0 || start >= comp.duration || after <= first;
        return {
            inFrame: boundary(start, fd) + offset,
            outFrame: boundary(end, fd) + offset,
            first: first + offset,
            last: after - 1 + offset,
            count: empty ? 0 : after - first,
            empty: empty,
            clipped: start < 0 || end > comp.duration
        };
    }
    function read(comp, mode, useStart) {
        if (!comp) return {ok:false, message:"请先打开一个合成。"};
        var offset = 0;
        if (useStart) {
            offset = typeof comp.displayStartFrame === "number" ? comp.displayStartFrame : Math.round(comp.displayStartTime / comp.frameDuration);
        }
        var rows = [], layers = comp.selectedLayers, i;
        if (mode === "auto") mode = layers.length ? "layers" : "work";
        if (mode === "layers") {
            if (!layers.length) return {ok:false, message:"请先在当前合成中选择图层。"};
            for (i = 0; i < layers.length; i++) {
                rows.push({name:"#" + layers[i].index + " " + layers[i].name,
                    value:range(layers[i].inPoint, layers[i].outPoint, comp, offset)});
            }
        } else {
            rows.push({name:"工作区", value:range(comp.workAreaStart, comp.workAreaStart + comp.workAreaDuration, comp, offset)});
        }
        var lines = [], detail = [], r;
        for (i = 0; i < rows.length; i++) {
            r = rows[i].value;
            lines.push(r.empty ? "无有效帧" : number(r.first) + " - " + number(r.last));
            detail.push(rows[i].name + "\n入点 " + number(r.inFrame) + "  |  出点 " + number(r.outFrame) + "（不含）\n" +
                (r.empty ? "当前合成内无有效帧" : "有效范围 " + number(r.first) + " - " + number(r.last) + "  |  " + r.count + " 帧") +
                (r.clipped ? "（已裁至合成内）" : ""));
        }
        return {ok:true, mode:mode, compName:comp.name, fps:comp.frameRate, offset:offset,
            ranges:lines.join("\n"), details:detail.join("\n\n"), rows:rows};
    }
    return read(comp, __mode__, false);
})();
