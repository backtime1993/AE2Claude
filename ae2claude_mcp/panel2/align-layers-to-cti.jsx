return (function () {
  var comp = app.project.activeItem;
  if (!(comp instanceof CompItem) || comp.selectedLayers.length === 0) return;
  app.beginUndoGroup("Shift to CTI (Smart)");
  try {

  var selectedLayers = comp.selectedLayers;
  // __mode__: "default" = 左对齐(最小inPoint→CTI), "ctrl" = 右对齐(最大outPoint→CTI)
  var mode = (typeof __mode__ !== "undefined") ? __mode__ : "default";
    var ks = panelKeys;
    if (mode === "default") mode = ks.altKey ? "alt" : (ks.ctrlKey ? "ctrl" : "default");
  var isCtrl = (mode === "ctrl");

  // 如果按 Ctrl 找最大 outPoint (右对齐)，否则找最小 inPoint (左对齐)
  var refTime = isCtrl ? -Infinity : Infinity;

  for (var i = 0; i < selectedLayers.length; i++) {
    var layer = selectedLayers[i];
    if (layer.locked) return; // Preserve the group's relative layout.
    var first = Math.min(layer.inPoint, layer.outPoint);
    var last = Math.max(layer.inPoint, layer.outPoint);
    if (isCtrl) {
      if (last > refTime) refTime = last;
    } else {
      if (first < refTime) refTime = first;
    }
  }

  // 计算移动差值
  var diff = comp.time - refTime;

  // 应用位移
  for (var i = 0; i < selectedLayers.length; i++) {
    selectedLayers[i].startTime += diff;
  }

  } finally { app.endUndoGroup(); }
})();
