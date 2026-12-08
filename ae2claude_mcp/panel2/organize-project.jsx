/*
    工程整理 - 无 UI 版
    适用：After Effects 多版本，包括 AE 2023

    整理规则参考《麒麟组工作规范》：
    - 1.主要_Main：最外层主合成，也就是没有被其他合成引用的合成
    - 2.合成_Comps：所有预合成，也就是被其他合成引用的合成
    - 3.素材_Footage：常规导入素材、视频、图片等
    - 4.图绘导入_Import：JPG/PSD/PSB 图绘素材；PSD/PSB 直接所在导入文件夹会保留
    - 5.音频_Voice：音频素材
    - 6.预览_Preview：layout、demo、拍屏、白模等预览素材
    - 7.渲染_Render：序列帧、EXR、DPX、AEC、预渲染等
    - 【纯色】：AE 固态层素材
    - 上述整理文件夹统一放入“工程整理”总文件夹
    - “总合成”：保持在工程根目录，不放进任何整理文件夹

    注意：
    - 点击 MoBar “工程整理”后直接执行，不再打开二级面板。
    - 导入其他 AEP 产生的杂文件夹会被拆开，里面的项目重新归类。
    - 归类后删除非规范空文件夹。
    - 所有操作都在撤销组内，可以 Ctrl+Z 撤销。
*/

return (function qilinProjectOrganizerNoUI() {
    var project = app.project;

    var FOLDER_NAMES = {
        main: "1.主要_Main",
        comps: "2.合成_Comps",
        footage: "3.素材_Footage",
        importArt: "4.图绘导入_Import",
        voice: "5.音频_Voice",
        preview: "6.预览_Preview",
        render: "7.渲染_Render",
        solid: "【纯色】"
    };

    var AUDIO_EXT = {
        mp3: true, wav: true, aif: true, aiff: true, m4a: true,
        ogg: true, flac: true, wma: true, aac: true, caf: true
    };

    var VIDEO_EXT = {
        mp4: true, mov: true, avi: true, mxf: true, mpg: true,
        mpeg: true, mts: true, m2ts: true, mkv: true, webm: true,
        wmv: true, flv: true, r3d: true, braw: true
    };

    var IMAGE_EXT = {
        png: true, jpg: true, jpeg: true, tif: true, tiff: true,
        tga: true, exr: true, dpx: true, cin: true, bmp: true,
        gif: true, hdr: true, iff: true, sgi: true, webp: true
    };

    var ART_IMPORT_EXT = {
        psd: true, psb: true, jpg: true, jpeg: true
    };

    var RENDER_EXT = {
        exr: true, dpx: true, cin: true, aec: true
    };

    var folders = {};
    var managedFolderIds = {};
    var psdContainerFolderIds = {};
    var organizedRootFolder = null;
    var ORGANIZED_ROOT_NAME = "工程整理";
    var ROOT_COMP_NAME = "总合成";

    function resetRunState() {
        folders = {};
        managedFolderIds = {};
        psdContainerFolderIds = {};
        organizedRootFolder = null;
    }

    function getOrCreateRootFolder(name) {
        var i;
        var item;

        for (i = 1; i <= project.numItems; i++) {
            item = project.item(i);
            if (item instanceof FolderItem && item.name === name && item.parentFolder === project.rootFolder) {
                return item;
            }
        }

        return project.items.addFolder(name);
    }

    function getOrCreateChildFolder(name, parentFolder) {
        var i;
        var item;
        var rootMatch = null;
        var newFolder;

        for (i = 1; i <= project.numItems; i++) {
            item = project.item(i);
            if (!(item instanceof FolderItem) || item.name !== name) {
                continue;
            }

            if (item.parentFolder === parentFolder) {
                return item;
            }

            if (!rootMatch && item.parentFolder === project.rootFolder) {
                rootMatch = item;
            }
        }

        if (rootMatch) {
            rootMatch.parentFolder = parentFolder;
            return rootMatch;
        }

        newFolder = project.items.addFolder(name);
        if (newFolder.parentFolder !== parentFolder) {
            newFolder.parentFolder = parentFolder;
        }

        return newFolder;
    }

    function setupFolders() {
        var key;

        organizedRootFolder = getOrCreateRootFolder(ORGANIZED_ROOT_NAME);
        managedFolderIds[organizedRootFolder.id] = true;

        for (key in FOLDER_NAMES) {
            if (FOLDER_NAMES.hasOwnProperty(key)) {
                folders[key] = getOrCreateChildFolder(FOLDER_NAMES[key], organizedRootFolder);
                managedFolderIds[folders[key].id] = true;
            }
        }
    }

    function isManagedFolder(item) {
        return item && item.id && managedFolderIds[item.id] === true;
    }

    function isAllowedFolder(item) {
        return isManagedFolder(item) || (item && item.id && psdContainerFolderIds[item.id] === true);
    }

    function getExtensionFromName(name) {
        var dot;

        if (!name) {
            return "";
        }

        dot = name.lastIndexOf(".");
        if (dot < 0 || dot === name.length - 1) {
            return "";
        }

        return name.substring(dot + 1).toLowerCase();
    }

    function getFootageExtension(item) {
        var ext = "";

        try {
            if (item.mainSource instanceof FileSource && item.mainSource.file) {
                ext = getExtensionFromName(item.mainSource.file.name);
            }
        } catch (err) {
            ext = "";
        }

        if (!ext) {
            ext = getExtensionFromName(item.name);
        }

        return ext;
    }

    function itemNameLower(item) {
        return item && item.name ? item.name.toLowerCase() : "";
    }

    function nameContainsAny(item, words) {
        var name = itemNameLower(item);
        var i;

        for (i = 0; i < words.length; i++) {
            if (name.indexOf(words[i].toLowerCase()) !== -1) {
                return true;
            }
        }

        return false;
    }

    function isImageSequence(item, ext) {
        if (!IMAGE_EXT[ext]) {
            return false;
        }

        try {
            if (item.mainSource && item.mainSource.isStill === false) {
                return true;
            }
        } catch (err) {
        }

        return false;
    }

    function isSolid(item) {
        try {
            return item.mainSource instanceof SolidSource;
        } catch (err) {
            return false;
        }
    }

    function moveItem(item, targetFolder) {
        if (!item || !targetFolder || item === targetFolder) {
            return;
        }

        if (item.parentFolder !== targetFolder) {
            item.parentFolder = targetFolder;
        }
    }

    function collectItemsSnapshot() {
        var list = [];
        var i;

        for (i = 1; i <= project.numItems; i++) {
            list.push(project.item(i));
        }

        return list;
    }

    function collectReferencedComps() {
        var referenced = {};
        var i;
        var layerIndex;
        var comp;
        var layer;

        for (i = 1; i <= project.numItems; i++) {
            comp = project.item(i);
            if (!(comp instanceof CompItem)) {
                continue;
            }

            for (layerIndex = 1; layerIndex <= comp.numLayers; layerIndex++) {
                layer = comp.layer(layerIndex);
                if (layer && layer.source && layer.source instanceof CompItem) {
                    referenced[layer.source.id] = true;
                }
            }
        }

        return referenced;
    }

    function getTargetFolderForComp(item, referencedComps) {
        if (referencedComps[item.id]) {
            return folders.comps;
        }

        return folders.main;
    }

    function getTargetFolderForFootage(item) {
        var ext = getFootageExtension(item);

        if (isSolid(item)) {
            return folders.solid;
        }

        if (ext === "psd" || ext === "psb") {
            return folders.importArt;
        }

        if (AUDIO_EXT[ext]) {
            return folders.voice;
        }

        if (
            RENDER_EXT[ext] ||
            isImageSequence(item, ext) ||
            nameContainsAny(item, ["render", "渲染", "prerender", "预渲染", "序列帧", "sequence", "seq", "aov", "z通道", "p通道", "n通道"])
        ) {
            return folders.render;
        }

        if (
            VIDEO_EXT[ext] &&
            nameContainsAny(item, ["preview", "预览", "layout", "拍屏", "白模", "demo", "prev"])
        ) {
            return folders.preview;
        }

        if (ART_IMPORT_EXT[ext]) {
            return folders.importArt;
        }

        return folders.footage;
    }

    function movePsdContainerOrItem(item) {
        var parent = item.parentFolder;

        if (parent && parent !== project.rootFolder && !isManagedFolder(parent)) {
            psdContainerFolderIds[parent.id] = true;
            moveItem(parent, folders.importArt);
            return;
        }

        moveItem(item, folders.importArt);
    }

    function classifyPsdFootageFirst() {
        var items = collectItemsSnapshot();
        var i;
        var item;
        var ext;

        for (i = 0; i < items.length; i++) {
            item = items[i];
            if (!(item instanceof FootageItem)) {
                continue;
            }

            ext = getFootageExtension(item);
            if (ext === "psd" || ext === "psb") {
                movePsdContainerOrItem(item);
            }
        }
    }

    function classifyAllComps(referencedComps) {
        var items = collectItemsSnapshot();
        var i;
        var item;

        for (i = 0; i < items.length; i++) {
            item = items[i];
            if (item instanceof CompItem) {
                if (item.name === ROOT_COMP_NAME) {
                    moveItem(item, project.rootFolder);
                    continue;
                }

                moveItem(item, getTargetFolderForComp(item, referencedComps));
            }
        }
    }

    function classifyAllFootage() {
        var items = collectItemsSnapshot();
        var i;
        var item;
        var ext;

        for (i = 0; i < items.length; i++) {
            item = items[i];
            if (!(item instanceof FootageItem)) {
                continue;
            }

            ext = getFootageExtension(item);

            if ((ext === "psd" || ext === "psb") && item.parentFolder && psdContainerFolderIds[item.parentFolder.id] === true) {
                continue;
            }

            if (item.parentFolder && psdContainerFolderIds[item.parentFolder.id] === true && !isSolid(item)) {
                continue;
            }

            moveItem(item, getTargetFolderForFootage(item));
        }
    }

    function folderDepth(folder) {
        var depth = 0;
        var current = folder;

        while (current && current !== project.rootFolder) {
            depth++;
            current = current.parentFolder;
        }

        return depth;
    }

    function folderIsEmpty(folder) {
        var i;

        for (i = 1; i <= project.numItems; i++) {
            if (project.item(i).parentFolder === folder) {
                return false;
            }
        }

        return true;
    }

    function removeNonAllowedEmptyFolders() {
        var foldersToCheck = [];
        var i;
        var j;
        var item;
        var folder;

        for (i = 1; i <= project.numItems; i++) {
            item = project.item(i);
            if (item instanceof FolderItem && !isAllowedFolder(item)) {
                foldersToCheck.push(item);
            }
        }

        foldersToCheck.sort(function (a, b) {
            return folderDepth(b) - folderDepth(a);
        });

        for (j = 0; j < foldersToCheck.length; j++) {
            folder = foldersToCheck[j];
            if (folder && !isAllowedFolder(folder) && folderIsEmpty(folder)) {
                try {
                    folder.remove();
                } catch (err) {
                }
            }
        }
    }

    function organizeProject(shouldDeleteEmptyFolders) {
        var referencedComps;
        var pass;

        project = app.project;
        if (!project || project.numItems === 0) {
            return;
        }

        app.beginUndoGroup(shouldDeleteEmptyFolders ? "整理并删除空文件夹" : "整理工程");

        try {
            resetRunState();
            setupFolders();

            referencedComps = collectReferencedComps();

            classifyPsdFootageFirst();

            // 所有合成都统一抽离，保证 4.图绘导入_Import 中不出现预合成。
            classifyAllComps(referencedComps);

            classifyAllFootage();

            if (shouldDeleteEmptyFolders) {
                for (pass = 0; pass < 10; pass++) {
                    removeNonAllowedEmptyFolders();
                }
            }
        } finally {
            app.endUndoGroup();
        }
    }

    organizeProject(true);
}());
