"""Rasterize, resample, convert, crop and dispatch."""
from __future__ import annotations

from .bitmap_models import (
    BitmapColorMode, ConvertBitmapMode, CropBitmap, MODE_ENUM_TO_NAME, MODE_NAME_TO_ENUM, RasterizeVector,
    ResampleBitmap,
)
from core.contract_base import Model
from core.geometry import native_curve
from pathlib import Path
from typing import Any


def apply_rasterize_vector(op: RasterizeVector | dict,doc: Any=None,shape: Any=None) -> dict[str,Any]:
    """Rasterize the resolved vector, retaining it by default."""
    if isinstance(op,dict):op=RasterizeVector(**op)
    if shape is None:
        if doc is None or not hasattr(doc,'resolve'):raise ValueError('Pass the resolved source shape')
        shape=doc.resolve(op.shape_id or op.target)
    source_id,source_name=str(shape.StaticID),str(shape.Name)
    target=shape.Duplicate() if op.retain_source else shape
    converted=target.ConvertToBitmapEx(int(MODE_NAME_TO_ENUM[op.mode]),op.dithered,op.transparent,
        op.resolution,{'none':0,'normal':1,'supersampling':2}[op.anti_aliasing],
        op.use_color_profile,op.always_overprint_black,op.overprint_black_limit)
    result_id=str(converted.StaticID)
    converted.Name=op.name or ('agent_bitmap_'+result_id if op.retain_source else source_name)
    if doc is not None and hasattr(doc,'add_shape'):doc.add_shape(converted)
    return {'source_shape_id':source_id,'created_shape_id':result_id,
        'created_ids':[result_id] if result_id!=source_id else [],
        'deleted_ids':[source_id] if not op.retain_source and result_id!=source_id else [],
        'retained_source':op.retain_source,'mode':op.mode,'resolution':op.resolution}


def apply_resample_bitmap(op: ResampleBitmap | dict, shape: Any) -> dict[str, Any]:
    """Resamples an existing bitmap shape to new pixel dimensions and/or DPI.

    Rejects no-ops when target dimensions and resolutions already match current values.
    """
    if isinstance(op, dict):
        op = ResampleBitmap(**op)

    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    curr_w = int(getattr(bm, "SizeWidth", 0))
    curr_h = int(getattr(bm, "SizeHeight", 0))
    curr_rx = float(getattr(bm, "ResolutionX", 0.0))
    curr_ry = float(getattr(bm, "ResolutionY", 0.0))

    target_w = op.width_px if op.width_px > 0 else curr_w
    target_h = op.height_px if op.height_px > 0 else curr_h
    target_rx = op.resolution_x if op.resolution_x > 0.0 else curr_rx
    target_ry = op.resolution_y if op.resolution_y > 0.0 else curr_ry

    if (
        target_w == curr_w
        and target_h == curr_h
        and abs(target_rx - curr_rx) < 1e-4
        and abs(target_ry - curr_ry) < 1e-4
    ):
        raise ValueError(
            f"NO_OP_RESAMPLE: Bitmap already has width={curr_w}, height={curr_h}, res_x={curr_rx}, res_y={curr_ry}"
        )

    bm.Resample(
        target_w,
        target_h,
        bool(op.anti_alias),
        float(target_rx),
        float(target_ry),
    )

    return {
        "shape_id": str(getattr(shape, "StaticID", op.shape_id or op.target)),
        "width_px": target_w,
        "height_px": target_h,
        "resolution_x": target_rx,
        "resolution_y": target_ry,
        "anti_alias": op.anti_alias,
    }


def apply_convert_mode(op: ConvertBitmapMode | dict, shape: Any) -> dict[str, Any]:
    """Converts a bitmap to a target color mode using native v21 methods.

    Rejects no-ops when the bitmap is already in the requested mode.
    Dispatches to ConvertToBW for black_white, ConvertToPaletted for paletted, or ConvertTo for other modes.
    """
    if isinstance(op, dict):
        op = ConvertBitmapMode(**op)

    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    target_mode = MODE_NAME_TO_ENUM[op.mode.lower().strip()]
    curr_mode = int(getattr(bm, "Mode", -1))

    if int(target_mode) == curr_mode:
        raise ValueError(
            f"NO_OP_MODE_CONVERSION: Bitmap shape '{getattr(shape, 'StaticID', op.shape_id)}' "
            f"is already in mode '{op.mode}' ({target_mode})"
        )

    if target_mode == BitmapColorMode.BLACK_WHITE:
        bm.ConvertToBW(
            int(op.render_type),
            int(op.intensity),
            int(op.threshold),
            int(op.halftone),
            int(op.halftone_angle),
            int(op.halftone_size),
        )
    elif target_mode == BitmapColorMode.PALETTED:
        bm.ConvertToPaletted(
            int(op.palette_type),
            int(op.dither_type),
            int(op.dither_intensity),
            int(op.smoothing),
            int(op.num_colors),
            bool(op.color_sensitive),
            int(op.target_color),
            int(op.importance),
            int(op.lightness),
            int(op.tolerance_a),
            int(op.tolerance_b),
        )
    else:
        bm.ConvertTo(int(target_mode))

    return {
        "shape_id": str(getattr(shape, "StaticID", op.shape_id or op.target)),
        "mode": op.mode,
        "mode_code": int(target_mode),
        "previous_mode": MODE_ENUM_TO_NAME.get(curr_mode, str(curr_mode)),
    }




def apply_curve_crop(shape: Any, curve_source: Any) -> dict[str, Any]:
    """Applies an explicit native or prepared IVGCurve to shape.Bitmap.CropEnvelope via CopyAssign."""
    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")
    envelope = getattr(bm, "CropEnvelope", None)
    if envelope is None or not hasattr(envelope, "CopyAssign"):
        raise AttributeError(f"Bitmap shape '{getattr(shape, 'StaticID', shape)}' has no CropEnvelope supporting CopyAssign")
    envelope.CopyAssign(curve_source)
    return {
        "shape_id": str(getattr(shape, "StaticID", "")),
        "cropped": bool(getattr(bm, "Cropped", False)),
        "crop_envelope_modified": bool(getattr(bm, "CropEnvelopeModified", False)),
        "reset": False,
        "destructive": False,
    }


def apply_crop_bitmap(op: CropBitmap | dict,shape: Any,doc: Any=None,geo: Any=None,read_curve:Any=None) -> dict[str,Any]:
    """Modify the native clipping curve, commit its crop, or reset it."""
    if isinstance(op,dict):op=CropBitmap(**op)
    bm=shape.Bitmap
    expected=None
    if op.reset:bm.ResetCropEnvelope()
    else:
        if op.rect is not None or op.paths is not None:
            if doc is None or geo is None:raise ValueError('Crop coordinates require the bound document and page geometry')
            if op.paths is not None:paths=[p.model_dump() for p in op.paths]
            else:
                r=op.rect;x,y,w,h=r.x,r.y,r.width,r.height
                paths=[{'start':[x,y],'closed':True,'segments':[
                    {'kind':'line','end':[x+w,y]},{'kind':'line','end':[x+w,y+h]},{'kind':'line','end':[x,y+h]}]}]
            curve=native_curve(doc,geo,paths)
            if read_curve is not None:expected=read_curve(curve)
            apply_curve_crop(shape,curve)
        if op.destructive:bm.Crop()
    return {'shape_id':str(shape.StaticID),'cropped':bool(bm.Cropped),
            'crop_envelope_modified':bool(bm.CropEnvelopeModified),'reset':op.reset,'destructive':op.destructive,
            **({'expected_crop_curve':expected} if expected is not None else {})}


def apply_bitmap_operation(
    op: dict | Model,
    doc: Any,
    geo: Any = None,
    export_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Unified dispatcher for bitmap operations in CorelDRAW batches."""
    op_name = op.get("op") if isinstance(op, dict) else getattr(op, "op", "")

    if op_name not in ("bitmap.rasterize_vector", "bitmap.resample", "bitmap.convert_mode", "bitmap.crop"):
        raise ValueError(f"Unsupported bitmap operation: '{op_name}'")

    if op_name == "bitmap.rasterize_vector":
        validated_rv = op if isinstance(op, RasterizeVector) else RasterizeVector(**op)
        return apply_rasterize_vector(validated_rv, doc)

    target_id = op.get("shape_id") or op.get("target") if isinstance(op, dict) else (op.shape_id or op.target)
    if not target_id:
        raise ValueError(f"Operation {op_name} requires a shape_id or target")

    if hasattr(doc, "resolve"):
        shape = doc.resolve(target_id)
    elif hasattr(doc, "Shapes"):
        shape = doc.Shapes.Item(target_id)
    else:
        raise AttributeError(f"Document object {doc} has neither 'resolve' nor 'Shapes'")

    if op_name == "bitmap.resample":
        validated_rs = op if isinstance(op, ResampleBitmap) else ResampleBitmap(**op)
        return apply_resample_bitmap(validated_rs, shape)
    elif op_name == "bitmap.convert_mode":
        validated_cm = op if isinstance(op, ConvertBitmapMode) else ConvertBitmapMode(**op)
        return apply_convert_mode(validated_cm, shape)
    elif op_name == "bitmap.crop":
        validated_cr = op if isinstance(op, CropBitmap) else CropBitmap(**op)
        return apply_crop_bitmap(validated_cr, shape, doc=doc, geo=geo)
