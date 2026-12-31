"""Optional engines, quadrilateral IoU and matching."""
from __future__ import annotations

import math
from .image_source import _points_mm
from pathlib import Path
from PIL import Image
from typing import Any, Sequence


def _import_rasterio():
    try:
        import rasterio
        import rasterio.features
        return rasterio
    except ImportError as exc:
        raise ImportError("Image reconstruction needs rasterio; reinstall the tested dependencies.") from exc


def _import_modern_rapidocr():
    try:
        from rapidocr import RapidOCR
        import rapidocr
        return RapidOCR, rapidocr
    except ImportError as exc:
        raise ImportError(
            'Reading text in pictures needs the optional picture components. Install them with: uv tool install --python 3.12 '
            '"coreldraw-live-mcp[reconstruction] @ https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip" '
            'and restart the AI app. Without them, use engine "none".') from exc


def _import_legacy_rapidocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
        import rapidocr_onnxruntime
        return RapidOCR, rapidocr_onnxruntime
    except ImportError as exc:
        raise ImportError(
            "rapidocr_onnxruntime is required for rapidocr-v4 engine. "
            "Ensure rapidocr-onnxruntime 1.4.4 is installed."
        ) from exc


def _signed_area(pts: Sequence[Sequence[float]]) -> float:
    """Compute signed area using shoelace formula for a ring.

    In top-left coordinates (+x right, +y down):
    Winding sign determines clockwise vs counter-clockwise orientation.
    """
    if len(pts) < 3:
        return 0.0
    return sum(pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1] for i in range(len(pts) - 1)) / 2.0


def _polygon_iou(quad1: Sequence[Sequence[float]], quad2: Sequence[Sequence[float]]) -> float:
    """Compute spatial IoU between two quadrilaterals."""
    try:
        import shapely.geometry
        p1 = shapely.geometry.Polygon(quad1)
        p2 = shapely.geometry.Polygon(quad2)
        if not p1.is_valid:
            p1 = p1.buffer(0)
        if not p2.is_valid:
            p2 = p2.buffer(0)
        inter = p1.intersection(p2).area
        union = p1.union(p2).area
        return float(inter / union) if union > 0 else 0.0
    except Exception:
        min_x1, max_x1 = min(p[0] for p in quad1), max(p[0] for p in quad1)
        min_y1, max_y1 = min(p[1] for p in quad1), max(p[1] for p in quad1)
        min_x2, max_x2 = min(p[0] for p in quad2), max(p[0] for p in quad2)
        min_y2, max_y2 = min(p[1] for p in quad2), max(p[1] for p in quad2)
        ix = max(0.0, min(max_x1, max_x2) - max(min_x1, min_x2))
        iy = max(0.0, min(max_y1, max_y2) - max(min_y1, min_y2))
        inter = ix * iy
        area1 = (max_x1 - min_x1) * (max_y1 - min_y1)
        area2 = (max_x2 - min_x2) * (max_y2 - min_y2)
        union = area1 + area2 - inter
        return float(inter / union) if union > 0 else 0.0


def _build_ocr_engine(engine_name: str, model_paths: dict[str, str] | None = None):
    """Construct configured OCR engine with CPU thread isolation and bundled models."""
    norm = engine_name.strip().lower()
    if norm in ("rapidocr-v6", "rapidocr3.10.0", "v6", "rapidocr"):
        ModernOCR, rapidocr_mod = _import_modern_rapidocr()
        modern_root = Path(rapidocr_mod.__file__).parent
        default_models = {
            "Det": "PP-OCRv6_det_small.onnx",
            "Rec": "PP-OCRv6_rec_small.onnx",
            "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        }
        params: dict[str, Any] = {
            "Global.text_score": 0.0,
            "Global.log_level": "warning",
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        for sec, filename in default_models.items():
            if model_paths and sec in model_paths:
                target = Path(model_paths[sec])
            else:
                target = modern_root / "models" / filename
            if not target.exists():
                raise FileNotFoundError(f"Modern RapidOCR model file not found: {target}")
            params[f"{sec}.model_path"] = str(target)
        return "rapidocr-v6", ModernOCR(params=params), True

    if norm in ("rapidocr-v4", "rapidocr-onnxruntime", "rapidocr-onnxruntime1.4.4", "v4"):
        LegacyOCR, legacy_mod = _import_legacy_rapidocr()
        legacy_root = Path(legacy_mod.__file__).parent
        default_models = {
            "Det": "ch_PP-OCRv4_det_infer.onnx",
            "Rec": "ch_PP-OCRv4_rec_infer.onnx",
            "Cls": "ch_ppocr_mobile_v2.0_cls_infer.onnx",
        }
        resolved: dict[str, str] = {}
        for sec, filename in default_models.items():
            if model_paths and sec in model_paths:
                target = Path(model_paths[sec])
            else:
                target = legacy_root / "models" / filename
            if not target.exists():
                raise FileNotFoundError(f"Legacy RapidOCR model file not found: {target}")
            resolved[sec] = str(target)
        engine = LegacyOCR(
            text_score=0.0,
            intra_op_num_threads=2,
            inter_op_num_threads=1,
            det_model_path=resolved["Det"],
            rec_model_path=resolved["Rec"],
            cls_model_path=resolved["Cls"],
        )
        return "rapidocr-v4", engine, False

    raise ValueError(
        f"Unsupported OCR engine: {engine_name!r}. "
        "Supported options are 'none', 'rapidocr-v6', 'rapidocr-v4'."
    )


def _run_single_ocr(engine, is_modern: bool, bgr_array: Any, scale_mm: float) -> list[dict[str, Any]]:
    """Execute OCR engine and extract standardized label dictionaries."""
    out = engine(bgr_array)
    if is_modern:
        boxes, texts, scores = out.boxes, out.txts, out.scores
        if boxes is None or texts is None:
            raw = []
        else:
            scores_list = scores if scores is not None else [None] * len(boxes)
            if len(boxes)!=len(texts) or len(boxes)!=len(scores_list):
                raise RuntimeError('OCR_OUTPUT_INVALID: box, text and score counts differ')
            raw = list(zip(boxes, texts, scores_list))
    else:
        values, _ = out
        raw = values or []

    labels: list[dict[str, Any]] = []
    for box, text, score in raw:
        if len(box)!=4 or any(len(p)!=2 for p in box):
            raise RuntimeError('OCR_OUTPUT_INVALID: expected a four-point text quadrilateral')
        quad_px = [[float(p[0]), float(p[1])] for p in box]
        if not all(math.isfinite(v) for p in quad_px for v in p):
            raise RuntimeError('OCR_OUTPUT_INVALID: nonfinite text coordinates')
        quad_mm = _points_mm(quad_px, scale_mm)

        # Strictly observe confidence: never fabricate 1.0 or 0.0 fallback
        if score is None:
            confidence = None
        else:
            try:
                val = float(score)
                confidence = val if math.isfinite(val) and 0<=val<=1 else None
            except (TypeError, ValueError):
                confidence = None

        angle_deg = math.degrees(math.atan2(quad_px[1][1] - quad_px[0][1], quad_px[1][0] - quad_px[0][0]))
        min_x = min(p[0] for p in quad_mm)
        max_x = max(p[0] for p in quad_mm)
        min_y = min(p[1] for p in quad_mm)
        max_y = max(p[1] for p in quad_mm)

        if not math.isfinite(max_x - min_x) or not math.isfinite(max_y - min_y):
            raise ValueError("Physical OCR dimensions must be finite")
        is_low = (confidence is None) or (confidence < 0.80)
        labels.append({
            "text": str(text),
            "confidence": confidence,
            "quad_pixel": quad_px,
            "quad_mm": quad_mm,
            "angle_degrees": angle_deg,
            "bounds_mm": {
                "x": min_x,
                "y": min_y,
                "width": max_x - min_x,
                "height": max_y - min_y,
            },
            "is_low_confidence": is_low,
        })
    return labels


def _match_boxes(primary, secondary):
    """Greedily consume the highest-IoU pair first, with stable index tie breaks."""
    if not primary or not secondary:
        return {}, set()
    # Sweep both sources together. Enter before leaving at the same X so
    # even boxes touching on an edge use the original exact IoU semantics.
    events = []
    for side, rows in enumerate((primary, secondary)):
        for i, row in enumerate(rows):
            xs, ys = zip(*row["quad_mm"])
            events.append((min(xs), 0, side, i, min(ys), max(ys)))
            events.append((max(xs), 1, side, i, 0, 0))
    active = ({}, {})
    candidates = []
    for _, leaving, side, index, top, bottom in sorted(events):
        if leaving:
            del active[side][index]
            continue
        for other, (y0, y1) in active[1 - side].items():
            if bottom < y0 or y1 < top:
                continue
            i, j = (other, index) if side else (index, other)
            iou = _polygon_iou(primary[i]["quad_mm"], secondary[j]["quad_mm"])
            if iou >= 0.30:
                candidates.append((-iou, i, j))
        active[side][index] = (top, bottom)
    matches, used = {}, set()
    for negative_iou, i, j in sorted(candidates):
        if i not in matches and j not in used:
            matches[i] = (j, -negative_iou)
            used.add(j)
    return matches, used
