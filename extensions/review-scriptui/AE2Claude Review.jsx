// AE2Claude 5.5 · Run as a floating palette or dock it as a ScriptUI panel.
// Reads a user-selected report. No network, evaluation, temporary images or project writes.
(function (host) {
    var limit = 16 * 1024 * 1024;
    var title = "AE2Claude 5.5";
    var embedded = host instanceof Panel || host instanceof Window;
    var win = embedded ? host : new Window("palette", title, undefined, {resizeable: true});
    var report = null, folder = null, file = null, decoded = null;
    var bad = "无法读取这份复核报告";
    function fail() { throw Error(bad); }

    // JSON may be missing in ExtendScript. Only parse data used by report format 1.
    function readJSON(text) {
        var i = 0, n = 0;
        if (text.length > limit) fail();
        if (text.charCodeAt(0) === 65279) i++;
        function skip() {
            while (i < text.length && /[\x20\r\n\t]/.test(text.charAt(i))) i++;
        }
        function string() {
            if (text.charAt(i++) !== '"') fail();
            var start = i, out = "", next, esc;
            while (i < text.length) {
                next = text.indexOf('"',i);
                if (next < 0) fail();
                esc = text.substring(i,next).indexOf("\\");
                if (esc < 0) {
                    out += text.substring(start,next);
                    i = next + 1;
                    return out;
                }
                i += esc;
                out += text.substring(start,i++);
                var c = text.charAt(i++);
                if (c === "u") {
                    var code = text.substr(i,4);
                    if (!/^[a-fA-F0-9]{4}$/.test(code)) fail();
                    out += String.fromCharCode(parseInt(code,16));
                    i += 4;
                } else {
                    var pos = '"\\/bfnrt'.indexOf(c);
                    if (pos < 0) fail();
                    out += '"\\/\b\f\n\r\t'.charAt(pos);
                }
                start = i;
            }
            fail();
        }
        function parse(depth) {
            if (++n > 1600 || depth > 6) fail();
            skip();
            var type = text.charAt(i), value, k, end;
            if (type === '"') return string();
            if (type === "[" || type === "{") {
                var array = type === "[";
                value = array ? [] : {};
                end = array ? "]" : "}";
                i++; skip();
                if (text.charAt(i) === end) { i++; return value; }
                for (;;) {
                    skip();
                    if (array) value.push(parse(depth + 1));
                    else {
                        k = string();
                        if (!/^[A-Za-z][A-Za-z0-9]{0,36}$/.test(k) ||
                            k === "constructor" || k === "prototype" || k === "hasOwnProperty" ||
                            value.hasOwnProperty(k)) fail();
                        skip();
                        if (text.charAt(i++) !== ":") fail();
                        value[k] = parse(depth + 1);
                    }
                    skip();
                    if (text.charAt(i) === end) { i++; return value; }
                    if (text.charAt(i++) !== ",") fail();
                }
            }
            if (text.substr(i,4) === "null") { i+=4; return null; }
            // Report numbers are positive integer composition IDs.
            var digits = /^\d{1,10}/.exec(text.substr(i,11));
            if (!digits) fail();
            i += digits[0].length;
            return Number(digits[0]);
        }
        var result = parse(0);
        skip();
        if (i !== text.length || !result || result.format !== "ae2claude-review/1" ||
            result.status !== "pending" || typeof result.title !== "string" || result.title.length>160 ||
            (result.compId!=null && (typeof result.compId!=="number" || result.compId>2147483647)) ||
            typeof result.created !== "string" || result.created.length>80 || !(result.rows instanceof Array) ||
            !(result.images instanceof Array) || result.images.length>3 || result.rows.length>100) fail();
        for (var j=0;j<result.rows.length;j++) {
            var row=result.rows[j];
            if (!row || typeof row.label!=="string" || typeof row.value!=="string" ||
                row.label.length>256 || row.value.length>512 ||
                !(row.tone==="normal" || row.tone==="accent" || row.tone==="warn")) fail();
        }
        return result;
    }

    function bitmap(src) {
        var prefix = "data:image/png;base64,";
        if (typeof src !== "string" || src.indexOf(prefix+"iVBORw0KGgo") !== 0) fail();
        var b64="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        var lookup=[], j;
        for (j=0;j<b64.length;j++) lookup[b64.charCodeAt(j)]=j;
        var i=prefix.length, s="", chunks=[], a,b,c,d;
        if ((src.length-i)%4 !== 0) fail();
        while (i<src.length) {
            a=lookup[src.charCodeAt(i++)]; b=lookup[src.charCodeAt(i++)];
            c=lookup[src.charCodeAt(i++)]; d=lookup[src.charCodeAt(i++)];
            if (a==null||b==null) fail();
            if (c==null||d==null) {
                if (i!==src.length||src.charAt(i-1)!=="="||
                    (c==null && src.charAt(i-2)!=="=")) fail();
                s+=String.fromCharCode((a<<2)|(b>>4));
                if (c!=null) s+=String.fromCharCode(((b&15)<<4)|(c>>2));
            } else {
                s+=String.fromCharCode((a<<2)|(b>>4),((b&15)<<4)|(c>>2),((c&3)<<6)|d);
            }
            if (s.length>=6144) { chunks.push(s); s=""; }
        }
        chunks.push(s);
        var bytes=chunks.join("");
        function size(offset) {
            var value=0;
            for (var x=0;x<4;x++) value=value*256+bytes.charCodeAt(offset+x);
            return value;
        }
        if (bytes.length<33 || size(8)!==13 || bytes.substr(12,4)!=="IHDR" || size(16)<1 || size(16)>1100 ||
            size(20)<1 || size(20)>760) fail();
        return ScriptUI.newImage(bytes);
    }

    win.orientation="column";
    win.alignChildren=["fill","top"];
    win.spacing=8;
    win.margins=14;
    var heading=win.add("statictext",undefined,title+"   ·   镜头复核");
    var actions=win.add("group");
    var open=actions.add("button",undefined,"打开报告");
    var locate=actions.add("button",undefined,"选目录");
    var refresh=actions.add("button",undefined,"最新报告");
    var status=win.add("statictext",undefined,"选择复核报告，或查看默认目录的最新报告。",{multiline:true});
    status.preferredSize=[355,38];
    var tabs=win.add("group"), buttons=[];
    tabs.spacing=4;
    function tab(index) {
        var btn=tabs.add("button",undefined,"");
        btn.visible=false;
        btn.onClick=function () {
            try { show(index); } catch(e) { status.text=String(e); }
        };
        return btn;
    }
    for (var j=0;j<3;j++) buttons.push(tab(j));
    var canvas=win.add("image",undefined,undefined);
    canvas.alignment=["fill","fill"];
    canvas.minimumSize=[240,90];
    canvas.preferredSize=[380,228];
    tabs.visible=false;
    canvas.visible=false;
    canvas.onDraw=function () {
        if (!decoded) return;
        var w=this.size.width,h=this.size.height;
        var scale=Math.min(w/decoded.size.width,h/decoded.size.height);
        var dw=Math.round(decoded.size.width*scale),dh=Math.round(decoded.size.height*scale);
        this.graphics.drawImage(decoded,Math.floor((w-dw)/2),Math.floor((h-dh)/2),dw,dh);
    };
    var list=win.add("listbox",undefined,[],{numberOfColumns:2,showHeaders:true,
        columnTitles:["项目","结果"],columnWidths:[120,236]});
    list.preferredSize=[380,184];
    var note=win.add("statictext",undefined,"只读取本地文件。不会切换合成或改动工程。",{multiline:true});
    note.preferredSize=[380,64];
    var detail="";
    list.onChange=function(){
        var selected=list.selection;
        note.text=selected ? selected.text+"   "+selected.subItems[0].text : detail;
    };
    function show(idx) {
        if (!report || !report.images[idx]) fail();
        decoded=bitmap(report.images[idx].src);
        for(var i=0;i<buttons.length;i++) buttons[i].enabled=i!==idx;
        canvas.visible=true;
        canvas.image=decoded;
        return [decoded.size.width,decoded.size.height];
    }
    function load(f) {
        if (!(f instanceof File)||!f.exists||f.length>limit||!/\.json$/i.test(f.name)) fail();
        f.encoding="UTF-8";
        if (!f.open("r")) fail();
        var raw;
        try { raw=f.read(); } finally { f.close(); }
        var data=readJSON(raw);
        for(var i=0;i<data.images.length;i++){
            var m=data.images[i];
            if (!m || typeof m.label!=="string"||m.label.length>256||typeof m.src!=="string"||
                m.src.indexOf("data:image/png;base64,iVBORw0KGgo")!==0) fail();
        }
        report=data;
        file=f;
        decoded=null;
        refresh.text="刷新";
        var item=app.project && app.project.activeItem;
        var mismatch=data.compId && item && item instanceof CompItem && item.id!==data.compId;
        heading.text=title+"   ·   "+data.title.substr(0,80)+"   ·   待确认";
        status.text=(mismatch?"报告对应其他合成。":"")+
            (data.compId?"合成 "+data.compId+"   ·   ":"")+data.created.substr(0,19).replace("T"," ")+" UTC";
        list.removeAll();
        for (i=0;i<data.rows.length;i++) {
            var row=data.rows[i];
            var entry=list.add("item",(row.tone==="warn"?"! ":"")+row.label);
            entry.subItems[0].text=row.value;
        }
        for(i=0;i<buttons.length;i++){
            buttons[i].visible=i<data.images.length;
            if (buttons[i].visible) buttons[i].text=data.images[i].label.substr(0,16);
        }
        tabs.visible=data.images.length>0;
        canvas.visible=tabs.visible;
        detail=typeof data.note==="string"?data.note.substr(0,400):"";
        note.text=detail;
        win.layout.layout(true);
        if (tabs.visible) show(0);
        return {images:data.images.length,rows:list.items.length,title:data.title,compId:data.compId};
    }
    function latest(dir) {
        var files=dir.getFiles("review55-*.json"), newest=null;
        for (var i=0;i<files.length;i++) {
            var f=files[i];
            if (f instanceof File && /^review55-[a-f0-9]{32}\.json$/.test(f.name) && f.length<=limit &&
                (!newest || f.modified.getTime()>newest.modified.getTime())) newest=f;
        }
        if (!newest) throw Error("该目录中尚无 5.5 复核报告");
        return newest;
    }
    function refreshReport() {
        try {
            if (!file && !folder) {
                var root=$.getenv("AE2CLAUDE_PREVIEW_ROOT");
                var dir=new Folder(root || (Folder.temp.fsName+"/ae2claude_previews"));
                if (!dir.exists) throw Error("尚无复核报告。请先运行一次 5.5 分析。");
                folder=dir;
            }
            if (folder) return load(latest(folder));
            if (file) return load(file);
        } catch(e) {
            report=null;decoded=null;
            list.removeAll();canvas.visible=false;tabs.visible=false;
            heading.text=title+"   ·   镜头复核";
            status.text=String(e);
            note.text="";
        }
    }
    open.onClick=function(){
        var f=File.openDialog("选择 AE2Claude 复核报告","*.json",false);
        if(f){file=f;folder=null;refreshReport();}
    };
    locate.onClick=function(){
        var dir=Folder.selectDialog("选择 AE2Claude 复核报告目录");
        if(dir){folder=dir;file=null;refreshReport();}
    };
    refresh.onClick=refreshReport;
    win.onResizing=win.onResize=function(){this.layout.resize();};
    win.layout.layout(true);
    if (!embedded) { win.center();win.show(); }
    return {load:load,show:show,latest:latest};
})(this);
