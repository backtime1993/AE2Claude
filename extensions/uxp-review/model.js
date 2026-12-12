"use strict";
const NAME = /^review55-[0-9a-f]{32}\.json$/;
const LIMIT = 16 * 1024 * 1024;

function validPNG(src) {
    const head = "data:image/png;base64,";
    if (typeof src !== "string" || !src.startsWith(head+"iVBORw0KGgo") ||
        src.length < head.length+44 || (src.length-head.length)%4 ||
        !/^[A-Za-z0-9+/]*={0,2}$/.test(src.slice(head.length))) return false;
    // Inspect the PNG header before handing a data URL to the UI decoder.
    const table = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    const bytes = [];
    for(let i=head.length; i<head.length+32; i+=4) {
        const a=table.indexOf(src[i]), b=table.indexOf(src[i+1]);
        const c=table.indexOf(src[i+2]), d=table.indexOf(src[i+3]);
        if(Math.min(a,b,c,d)<0) return false;
        bytes.push((a<<2)|(b>>4), ((b&15)<<4)|(c>>2), ((c&3)<<6)|d);
    }
    const size = i => bytes[i]*16777216 + bytes[i+1]*65536 + bytes[i+2]*256 + bytes[i+3];
    return size(8)===13 && size(12)===0x49484452 && size(16)>0 && size(16)<=1100 &&
        size(20)>0 && size(20)<=760;
}

function parse(text) {
    if (typeof text !== "string" || text.length > LIMIT) throw Error("报告过大或无法读取");
    const r = JSON.parse(text);
    if (!r || r.format !== "ae2claude-review/1" || r.status !== "pending" ||
        typeof r.title !== "string" || r.title.length>160 || typeof r.created !== "string" ||
        r.created.length>80 || (r.compId!=null && (!Number.isInteger(r.compId) || r.compId<0 || r.compId>2147483647)) ||
        !Array.isArray(r.rows) || r.rows.length > 100 ||
        !Array.isArray(r.images) || r.images.length > 3) throw Error("不是受支持的复核报告");
    for (const image of r.images) {
        if (!image || typeof image.label !== "string" || image.label.length>256 || !validPNG(image.src))
            throw Error("报告包含不支持的图像");
    }
    for (const row of r.rows) {
        if (!row || typeof row.label !== "string" || typeof row.value !== "string" ||
            row.label.length>256 || row.value.length>512 ||
            !["warn","normal","accent"].includes(row.tone)) throw Error("无效的复核项");
    }
    return r;
}
async function reports(folder) {
    const entries = (await folder.getEntries()).filter(x => x.isFile && NAME.test(x.name));
    const ranked = [];
    for (const file of entries) {
        let meta;
        // An expired temporary report may disappear while the folder is being read.
        try { meta = await file.getMetadata(); } catch (_) { continue; }
        const value = Number(new Date(meta.dateModified));
        if (Number.isFinite(value) && meta.size <= LIMIT) ranked.push({file, value});
    }
    if (!ranked.length) throw Error("目录中还没有 5.5 复核报告");
    ranked.sort((a, b) => b.value - a.value || a.file.name.localeCompare(b.file.name));
    return ranked.map(x => x.file);
}
async function latest(folder) {
    return (await reports(folder))[0];
}
function context(ae) {
    const item = ae.app.project && ae.app.project.activeItem;
    if (!item || typeof item.numLayers !== "number") return {text:"当前没有活动合成", id:null};
    return {text:item.name + "    ·    " + item.numLayers + " 层", id:item.id};
}
module.exports = {parse,reports,latest,context,LIMIT};
