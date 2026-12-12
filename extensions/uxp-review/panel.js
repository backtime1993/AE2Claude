"use strict";
const local = require("uxp").storage.localFileSystem;
const ae = require("aftereffects");
const model = require("./model.js");
const element = id => document.getElementById(id);
let file = null;
let folder = null;
let entries = [];
let position = 0;
let generation = 0;

function status(text, warning) {
    element("status").textContent = text;
    element("status").className = warning ? "warn" : "";
}
function current() {
    try {
        const c = model.context(ae);
        element("context").textContent = c.text;
        return c.id;
    } catch (_) {
        element("context").textContent = "尚未读取到工程";
        return null;
    }
}
function clear(container) {
    while (container.firstChild) container.removeChild(container.firstChild);
}
function add(parent, tag, name, value) {
    const node = document.createElement(tag);
    node.className = name;
    node.textContent = value;
    parent.appendChild(node);
    return node;
}
function display(r) {
    const id = current();
    const mismatch = r.compId && id && r.compId !== id;
    status(mismatch ? "报告对应其他合成，当前合成没有切换。" : "本地报告 · 修改前请核对最新工程状态", mismatch);
    element("intro").className = "hide";
    element("navigation").className = entries.length > 1 ? "row" : "hide";
    element("older").disabled = position >= entries.length - 1;
    element("newer").disabled = position === 0;
    element("count").textContent = entries.length ? (entries.length - position) + " / " + entries.length : "";
    element("title").textContent = r.title;
    element("stamp").textContent = new Date(r.created).toLocaleString() +
        (r.compId ? "    ·    合成 " + r.compId : "");
    const tabs = element("tabs");
    const img = element("preview");
    clear(tabs);
    tabs.className = r.images.length > 1 ? "actions" : "hide";
    img.className = "hide";
    const caption = element("caption");
    caption.className = "hide";
    const buttons = [];
    function show(i) {
        img.src = r.images[i].src;
        img.className = "";
        caption.textContent = r.images[i].label;
        caption.className = "";
        buttons.forEach((b,k) => {
            b.className = k === i ? "selected" : "";
            b.setAttribute("uxp-variant", k === i ? "cta" : "secondary");
        });
    }
    r.images.forEach((image,i) => {
        const b = add(tabs,"button","",image.label);
        b.addEventListener("click",() => show(i));
        buttons.push(b);
    });
    if (buttons.length) show(0);
    const rows = element("rows");
    clear(rows);
    for (const row of r.rows) {
        const box = add(rows, "div", "row", "");
        add(box,"span","key",row.label);
        add(box,"span","value "+row.tone,row.value);
    }
    element("note").textContent = typeof r.note === "string" ? r.note : "";
    element("results").className = "";
    element("detail").className = "";
}
async function load(kind) {
    current();
    const id = ++generation;
    try {
        let f = file;
        let dir = folder;
        let candidates = entries;
        let index = 0;
        if (kind === "open") {
            f = await local.getFileForOpening({types:["json"]});
            if (!f) return;
            dir = null;
            candidates = [];
        }
        if (kind === "folder") {
            dir = await local.getFolder();
            if (!dir) return;
        }
        if (kind === "older" || kind === "newer") {
            index = position + (kind === "older" ? 1 : -1);
            if (!dir || !candidates[index]) return;
            f = candidates[index];
        } else if (dir) {
            candidates = await model.reports(dir);
            f = candidates[0];
        }
        if (!f) return;
        if ((await f.getMetadata()).size > model.LIMIT) throw Error("文件超过 16 MB");
        const report = model.parse(await f.read());
        if (generation !== id) return;
        file = f;
        folder = dir;
        entries = candidates;
        position = index;
        display(report);
    } catch (e) {
        if (generation !== id) return;
        element("results").className = "hide";
        element("detail").className = "hide";
        element("intro").className = "";
        status(e.message || String(e), true);
    }
}
for (const action of ["open","folder","refresh","older","newer"]) {
    element(action).addEventListener("click", () => load(action));
}
current();
