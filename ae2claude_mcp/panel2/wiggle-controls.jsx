return (function () {
    var CTRL_SUFFIX = "控制";
    var FREQ_SLIDER_NAME = "频率";
    var AMP_SLIDER_NAME = "幅度";

    app.beginUndoGroup("Wiggle 转滑块控制");

    var comp = app.project.activeItem;

    if (!(comp instanceof CompItem)) {
        alert("请先打开一个合成。");
        app.endUndoGroup();
        return;
    }

    var props = collectTargetProperties(comp);

    if (props.length === 0) {
        alert("请选中带 wiggle(频率, 幅度) 表达式的属性。");
        app.endUndoGroup();
        return;
    }

    var controllerBaseName = getPropName(props[0]) + CTRL_SUFFIX;
    var controller = comp.layers.addNull(comp.duration);
    controller.name = getUniqueLayerName(comp, controllerBaseName);
    controller.label = 10;

    var converted = 0;

    for (var i = 0; i < props.length; i++) {
        var prop = props[i];
        var parsed = parseWiggle(prop.expression);
        if (!parsed) continue;

        var suffix = converted === 0 ? "" : " " + (converted + 1);
        var freqSliderName = FREQ_SLIDER_NAME + suffix;
        var ampSliderName = AMP_SLIDER_NAME + suffix;

        addSlider(controller, freqSliderName, parsed.frequency);
        addSlider(controller, ampSliderName, parsed.amplitude);

        var freqRef = 'thisComp.layer("' + escExpr(controller.name) + '").effect("' + escExpr(freqSliderName) + '")(1)';
        var ampRef = 'thisComp.layer("' + escExpr(controller.name) + '").effect("' + escExpr(ampSliderName) + '")(1)';

        var newArgs = [freqRef, ampRef];

        for (var a = 2; a < parsed.args.length; a++) {
            newArgs.push(trim(parsed.args[a]));
        }

        prop.expression =
            prop.expression.substring(0, parsed.start) +
            "wiggle(" + newArgs.join(", ") + ")" +
            prop.expression.substring(parsed.end);

        prop.expressionEnabled = true;
        converted++;
    }

    if (converted === 0) {
        controller.remove();
        alert("没有找到可转换的 wiggle(数字, 数字) 表达式。");
    }

    app.endUndoGroup();

    function collectTargetProperties(comp) {
        var result = [];
        var selectedProps = comp.selectedProperties;

        for (var i = 0; i < selectedProps.length; i++) {
            collectFromPropertyGroup(selectedProps[i], result);
        }

        if (result.length === 0) {
            var layers = comp.selectedLayers;
            for (var l = 0; l < layers.length; l++) {
                collectFromPropertyGroup(layers[l], result);
            }
        }

        return result;
    }

    function collectFromPropertyGroup(item, result) {
        if (!item) return;

        if (item.propertyType === PropertyType.PROPERTY) {
            if (item.canSetExpression && item.expression !== "" && parseWiggle(item.expression)) {
                addUnique(result, item);
            }
            return;
        }

        if (!item.numProperties) return;

        for (var i = 1; i <= item.numProperties; i++) {
            collectFromPropertyGroup(item.property(i), result);
        }
    }

    function addUnique(arr, prop) {
        for (var i = 0; i < arr.length; i++) {
            if (arr[i] === prop) return;
        }
        arr.push(prop);
    }

    function parseWiggle(expressionText) {
        // Search only executable code: comments/strings may contain examples.
        var quote = null, lineComment = false, blockComment = false, match = null, previous = "";
        for (var scan = 0; scan < expressionText.length; scan++) {
            var ch = expressionText.charAt(scan), next = expressionText.charAt(scan + 1);
            if (lineComment) { if (ch === "\n" || ch === "\r") lineComment = false; continue; }
            if (blockComment) { if (ch === "*" && next === "/") { blockComment = false; scan++; } continue; }
            if (quote) { if (ch === "\\") scan++; else if (ch === quote) quote = null; continue; }
            if (ch === "/" && next === "/") { lineComment = true; scan++; continue; }
            if (ch === "/" && next === "*") { blockComment = true; scan++; continue; }
            // A slash may start a regexp literal or mean division. This small
            // converter deliberately leaves ambiguous expressions unchanged.
            if (ch === "/" || ch === "`") return null;
            if (ch === '"' || ch === "'") { quote = ch; previous = "string"; continue; }
            if (expressionText.substr(scan, 6) === "wiggle" &&
                previous !== "." &&
                (scan === 0 || !/[A-Za-z0-9_$]/.test(expressionText.charAt(scan - 1))) &&
                /^wiggle\s*\(/.test(expressionText.substring(scan))) { match = {index: scan}; break; }
            if (!/\s/.test(ch)) previous = ch;
        }
        if (!match) return null;

        var openIndex = expressionText.indexOf("(", match.index);
        var closeIndex = findMatchingParen(expressionText, openIndex);
        if (closeIndex < 0) return null;

        var args = splitArgs(expressionText.substring(openIndex + 1, closeIndex));
        if (!args || args.length < 2) return null;

        var freqText = trim(args[0]);
        var ampText = trim(args[1]);

        if (!isNumberLiteral(freqText) || !isNumberLiteral(ampText)) return null;

        return {
            start: match.index,
            end: closeIndex + 1,
            args: args,
            frequency: parseFloat(freqText),
            amplitude: parseFloat(ampText)
        };
    }

    function findMatchingParen(text, openIndex) {
        var depth = 0;
        var quote = null;

        for (var i = openIndex; i < text.length; i++) {
            var ch = text.charAt(i);
            var prev = i > 0 ? text.charAt(i - 1) : "";

            if (quote) {
                if (ch === "\\") i++; else if (ch === quote) quote = null;
                continue;
            }

            if (ch === '"' || ch === "'") {
                quote = ch;
                continue;
            }

            // Leave ambiguous comments/regexp/template syntax untouched.
            if (ch === "/" || ch === "`") return -1;
            if (ch === "(") depth++;
            if (ch === ")") depth--;

            if (depth === 0) return i;
        }

        return -1;
    }

    function splitArgs(text) {
        var args = [];
        var start = 0;
        var depth = 0;
        var quote = null;

        for (var i = 0; i < text.length; i++) {
            var ch = text.charAt(i);
            var prev = i > 0 ? text.charAt(i - 1) : "";

            if (quote) {
                if (ch === "\\") i++; else if (ch === quote) quote = null;
                continue;
            }

            if (ch === '"' || ch === "'") {
                quote = ch;
                continue;
            }

            if (ch === "/" || ch === "`") return null;
            if (ch === "(" || ch === "[" || ch === "{") depth++;
            if (ch === ")" || ch === "]" || ch === "}") depth--;

            if (ch === "," && depth === 0) {
                args.push(text.substring(start, i));
                start = i + 1;
            }
        }

        args.push(text.substring(start));
        return args;
    }

    function addSlider(layer, effectName, value) {
        var effects = layer.property("ADBE Effect Parade");
        var slider = effects.addProperty("ADBE Slider Control");

        slider.name = effectName;
        slider.property("ADBE Slider Control-0001").setValue(value);
    }

    function getUniqueLayerName(comp, baseName) {
        var name = baseName;
        var index = 2;

        while (layerNameExists(comp, name)) {
            name = baseName + " " + index;
            index++;
        }

        return name;
    }

    function layerNameExists(comp, name) {
        for (var i = 1; i <= comp.numLayers; i++) {
            if (comp.layer(i).name === name) return true;
        }
        return false;
    }

    function isNumberLiteral(text) {
        return /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$/.test(text);
    }

    function escExpr(text) {
        return String(text).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
    }

    function trim(text) {
        return String(text).replace(/^\s+|\s+$/g, "");
    }

    function getPropName(prop) {
        try {
            return prop.name;
        } catch (e) {
            return "属性";
        }
    }
})();
