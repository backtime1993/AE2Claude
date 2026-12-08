var layer=comp.layers.addSolid([1,1,1],"Adjustment",comp.width,comp.height,comp.pixelAspect,comp.duration);
layer.adjustmentLayer=true;
return {layerId:layer.id};
