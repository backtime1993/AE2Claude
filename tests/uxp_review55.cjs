"use strict";
// No host or package installation required. Run with node or bun.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const root = path.resolve(__dirname, "../extensions/uxp-review");
const model = require(path.join(root, "model.js"));
const manifest = require(path.join(root, "manifest.json"));
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const readPanel = fs.readFileSync(path.join(root, "panel.js"), "utf8");
const bytes = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=";
function fake(tag) {
    return {
        tag, children: [], listeners: {}, attrs: {},
        setAttribute(name, value) { this.attrs[name] = value; },
        get firstChild() { return this.children[0]; },
        appendChild(n) { this.children.push(n); },
        removeChild(n) { assert.equal(n,this.children.shift()); },
        addEventListener(kind,fn) { this.listeners[kind]=fn; },
        click() { return this.listeners.click(); },
        set innerHTML(value) { throw Error("Never interpret report values as markup"); }
    };
}
function report(overrides={}) {
    return JSON.stringify({format:"ae2claude-review/1",status:"pending",created:"2026-12-10T01:23:00Z",
        title:"测试",compId:7,rows:[{label:"参数",value:"<script>test</script>",tone:"warn"}],
        images:[{label:"A",src:bytes},{label:"B",src:bytes}],...overrides});
}
function file(num, text, size=2048) {
    return {name:"review55-"+String(num).padStart(32,"0")+".json", isFile:true,
        async getMetadata(){return {size, dateModified:new Date(num*1000)};},
        async read(){return text;}};
}
async function main() {
    assert.equal(manifest.manifestVersion,5);
    assert.deepEqual(manifest.requiredPermissions,{localFileSystem:"request"});
    assert.equal(manifest.main,"index.html");
    assert.equal(manifest.entrypoints[0].type,"panel");
    assert.deepEqual(manifest.entrypoints[0].label,{default:"AE2Claude 镜头复核"});
    assert.equal(manifest.host.app,"aftereffects");
    assert.equal(manifest.host.minVersion,"27.1.0");
    for(const arg of [report({format:"bad"}),report({status:"approved"}),report({rows:Array(101).fill({})}),
        report({compId:{}}),report({images:[{label:"X",src:"data:image/png;base64,iVBORw0KGgo="}]}),
        report({images:[{label:"X",src:bytes.replace("AAAAEAAAAB","AAA////B")}]}),
        report({images:[{src:"https://example.invalid/p.png",label:"X"}]}),report({images:[{src:"data:text/html,",label:"X"}]}),
        report({rows:[{label:"",value:1,tone:"warn"}]}),"null","x".repeat(model.LIMIT+1)]) {
        assert.throws(()=>model.parse(arg));
    }
    assert.equal(model.context({app:{project:null}}).id,null);
    const a=file(1,report()),b=file(2,report({title:"最新",compId:9,images:[]}));
    const big=file(3,"bad",model.LIMIT+1);
    const folder={getEntries:async()=>[a,b,big,{name:"project.json",isFile:true}]};
    assert.equal(await model.latest(folder),b);
    await assert.rejects(()=>model.latest({getEntries:async()=>[big]}));
    const nodes = Object.fromEntries(Array.from(html.matchAll(/id="([^"]+)"/g),m=>[m[1],fake(m[1])]));
    const document={getElementById:id=>nodes[id],createElement:fake};
    const ae={app:{project:{activeItem:{name:"合成",numLayers:2,id:7}}}};
    let pick=a;
    const localFileSystem={getFileForOpening:async()=>pick,getFolder:async()=>folder};
    const modules={"uxp":{storage:{localFileSystem}},"aftereffects":ae,"./model.js":model};
    vm.runInNewContext(readPanel,{document,require:id=>modules[id]});
    assert.match(nodes.context.textContent,/合成/);
    await nodes.open.click();
    assert.equal(nodes.title.textContent,"测试");
    assert.equal(nodes.preview.src,bytes);
    assert.equal(nodes.rows.firstChild.children[1].textContent,"<script>test</script>");
    assert.equal(nodes.tabs.children.length,2);
    nodes.tabs.children[1].click();
    assert.equal(nodes.tabs.children[1].className,"selected");
    assert.equal(nodes.tabs.children[1].attrs["uxp-variant"],"cta");
    assert.equal(nodes.caption.textContent,"B");
    await nodes.folder.click();
    assert.equal(nodes.title.textContent,"最新");
    assert.equal(nodes.status.className,"warn");
    assert.equal(ae.app.project.activeItem.id,7);
    assert.equal(nodes.preview.className,"hide");
    assert.equal(nodes.count.textContent,"2 / 2");
    assert.equal(nodes.newer.disabled,true);
    await nodes.older.click();
    assert.equal(nodes.title.textContent,"测试");
    assert.equal(nodes.count.textContent,"1 / 2");
    assert.equal(nodes.older.disabled,true);
    await nodes.newer.click();
    assert.equal(nodes.title.textContent,"最新");
    assert.equal(nodes.caption.className,"hide");
    ae.app.project.activeItem.id=9;
    await nodes.refresh.click();
    assert.equal(nodes.status.className,"");
    pick=null;
    await nodes.open.click();
    assert.equal(nodes.title.textContent,"最新");
    pick=big;
    await nodes.open.click();
    assert.equal(nodes.results.className,"hide");
    assert.equal(nodes.status.className,"warn");
    // A slow earlier selection must never replace the latest displayed report.
    let finish,ready;
    const started=new Promise(resolve=>{ready=resolve;});
    pick={...a,read:()=>new Promise(resolve=>{finish=resolve;ready();})};
    const slow=nodes.open.click();
    await started;
    pick=b;
    await nodes.open.click();
    finish(report());
    await slow;
    assert.equal(nodes.title.textContent,"最新");
    const files=process.argv.slice(2);
    for(const entry of files) {
        const raw=fs.readFileSync(entry,"utf8");
        const r=model.parse(raw);
        pick=file(4,raw);
        await nodes.open.click();
        assert.equal(nodes.title.textContent,r.title);
        assert.equal(nodes.tabs.children.length,r.images.length);
        assert.equal(nodes.rows.children.length,r.rows.length);
    }
    console.log(JSON.stringify({ok:true,fixtures:files.length,realHost:false}));
}
main().catch(error=>{console.error(error);process.exitCode=1;});
