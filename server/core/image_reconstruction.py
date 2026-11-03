"""Image-only vectorization and OCR analysis backend for CorelDRAW Agent.

Pure analysis module: extracts pixel-cell polygons via rasterio.features.shapes,
preserves 1-pixel features/islands/holes, handles EXIF orientation, supports
deterministic color quantization and exact RGBA palette, and integrates
RapidOCR v6/v4 with nullable confidence and cross-engine comparison.
No Corel mutations, COM calls, network downloads, or global environment changes.
"""
from __future__ import annotations

import hashlib
import io
import math
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageOps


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
        raise ImportError("rapidocr-v6 needs optional dependencies and models; see docs/TROUBLESHOOTING.md.") from exc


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
        quad_mm = [[float(p[0]) * scale_mm, float(p[1]) * scale_mm] for p in quad_px]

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


def analyze_image(
    source_path: str | Path,
    page_width_mm: float = 210.0,
    palette_colors: int | None = None,
    include_regions: bool = True,
    engine: str = "none",
    compare_engine: str | None = None,
    text_exclusions: list[Any] | None = None,
    simplify_mm: float = 0.0,
    max_regions: int = 20000,
    model_paths: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Analyze an image file for pure vector reconstruction and OCR.

    Parameters:
        source_path: absolute or relative path to image. Supports Unicode Windows paths.
        page_width_mm: target document width in millimeters (default A4 width: 210.0 mm).
        palette_colors: 1..256 for deterministic quantization, or None for exact RGBA palette.
        include_regions: whether to run rasterio shape extraction.
        engine: 'none' | 'rapidocr-v6' | 'rapidocr-v4'.
        compare_engine: optional second engine for cross-validation.
        text_exclusions: list of approved pixel quads to exclude from vectorization.
        simplify_mm: tolerance in mm for geometry simplification (0.0 = no simplification).
        max_regions: maximum region count before truncation.
        model_paths: optional custom local ONNX model paths dict.
    """
    try:
        import numpy as np
    except ImportError as exc:
        raise ImportError('Image reconstruction needs NumPy; install .[reconstruction].') from exc
    if not math.isfinite(page_width_mm) or page_width_mm <= 0:
        raise ValueError(f"page_width_mm must be positive, got {page_width_mm}")
    if not isinstance(max_regions,int) or isinstance(max_regions,bool) or max_regions < 1:
        raise ValueError(f"max_regions must be at least 1, got {max_regions}")
    if not math.isfinite(simplify_mm) or simplify_mm < 0:
        raise ValueError(f"simplify_mm must be non-negative, got {simplify_mm}")
    if palette_colors is not None and (not isinstance(palette_colors,int) or isinstance(palette_colors,bool) or not 1 <= palette_colors <= 256):
        raise ValueError(f"palette_colors must be in 1..256 or None, got {palette_colors}")

    path_obj = Path(source_path).resolve()
    if not path_obj.exists() or not path_obj.is_file():
        raise FileNotFoundError(f"Source image not found: {path_obj}")

    # Read raw bytes: preserves Windows Unicode paths and protects original file from writes
    source_bytes = path_obj.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()

    limitations: list[str] = []

    # Load PIL image via memory stream to prevent file locking
    with Image.open(io.BytesIO(source_bytes)) as pil_img:
        orig_w, orig_h = pil_img.size

        # Read EXIF orientation
        exif_orientation = 1
        try:
            exif = pil_img.getexif()
            if exif and 0x0112 in exif:
                exif_orientation = int(exif[0x0112])
        except Exception:
            exif_orientation = 1

        oriented_img = ImageOps.exif_transpose(pil_img)
        oriented_w, oriented_h = oriented_img.size
        rgba_img = oriented_img.convert("RGBA")

    scale_mm_per_pixel = page_width_mm / float(oriented_w)
    page_height_mm = float(oriented_h) * scale_mm_per_pixel

    np_rgba = np.array(rgba_img)

    # 1. Deterministic Palette & int32 Label Construction
    flat_rgba = np_rgba.reshape(-1, 4)
    unique_colors, label_indices = np.unique(flat_rgba, axis=0, return_inverse=True)

    if palette_colors is None or len(unique_colors) <= palette_colors:
        palette = [tuple(int(c) for c in color) for color in unique_colors]
        labels = label_indices.reshape(oriented_h, oriented_w).astype(np.int32)
    else:
        # Deterministic Fast Octree quantization without dithering
        q_img = rgba_img.quantize(colors=palette_colors, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        q_rgba = np.array(q_img.convert("RGBA"))
        flat_q = q_rgba.reshape(-1, 4)
        q_unique, q_indices = np.unique(flat_q, axis=0, return_inverse=True)
        palette = [tuple(int(c) for c in color) for color in q_unique]
        labels = q_indices.reshape(oriented_h, oriented_w).astype(np.int32)
        limitations.append(
            f"Image quantized to {len(palette)} colors using deterministic FASTOCTREE (requested {palette_colors})."
        )

    # 2. Text Exclusions Mask
    mask = None
    valid_exclusions: list[list[list[float]]] = []
    if text_exclusions:
        mask_img = Image.new("1", (oriented_w, oriented_h), 1)
        draw = ImageDraw.Draw(mask_img)
        for item in text_exclusions:
            if len(item) == 4 and all(len(pt) == 2 for pt in item):
                quad_pts = [(float(pt[0]), float(pt[1])) for pt in item]
                draw.polygon(quad_pts, fill=0)
                valid_exclusions.append([[p[0], p[1]] for p in quad_pts])
            else:
                limitations.append(f"Ignored malformed text exclusion quad: {item}")
        if valid_exclusions:
            mask = np.array(mask_img, dtype=bool)
            limitations.append(f"Excluded {len(valid_exclusions)} approved text exclusion quad(s) from vectorization.")

    # 3. Vector Region Extraction via rasterio.features.shapes
    regions: list[dict[str, Any]] = []
    total_regions_found = 0
    is_truncated = False

    if include_regions:
        rasterio = _import_rasterio()
        shapes_gen = rasterio.features.shapes(labels, mask=mask, connectivity=4)

        raw_regions: list[dict[str, Any]] = []
        simplified_count = 0

        for geom, val in shapes_gen:
            if len(raw_regions)==max_regions:
                # Read one additional feature to prove truncation, without
                # materializing every polygon of a photograph in memory.
                is_truncated=True
                total_regions_found=max_regions+1
                break
            color_idx = int(val)
            color_rgba = list(palette[color_idx])

            exterior_px = geom["coordinates"][0]
            holes_px = geom["coordinates"][1:]

            # Counter-oriented ring paths verification
            ext_area_px = _signed_area(exterior_px)
            oriented_holes_px: list[list[list[float]]] = []
            for hole in holes_px:
                h_area = _signed_area(hole)
                if ext_area_px != 0 and h_area != 0 and (ext_area_px * h_area > 0):
                    oriented_holes_px.append([list(p) for p in reversed(hole)])
                else:
                    oriented_holes_px.append([list(p) for p in hole])

            source_area_px=abs(ext_area_px)-sum(abs(_signed_area(h)) for h in oriented_holes_px)
            # Optional simplification
            if simplify_mm > 0:
                tol_px = simplify_mm / scale_mm_per_pixel
                try:
                    import shapely.geometry
                    poly = shapely.geometry.Polygon(exterior_px, oriented_holes_px)
                    poly_s = poly.simplify(tol_px, preserve_topology=True)
                    if isinstance(poly_s, shapely.geometry.Polygon) and not poly_s.is_empty:
                        exterior_px = [list(c) for c in poly_s.exterior.coords]
                        oriented_holes_px = [[list(c) for c in h.coords] for h in poly_s.interiors]
                        simplified_count += 1
                except ImportError as exc:
                    raise ImportError('Polygon simplification needs Shapely; reinstall the tested dependencies.') from exc
                except Exception as exc:
                    raise RuntimeError('POLYGON_SIMPLIFICATION_FAILED: '+str(exc)) from exc

            # Coordinate conversion to mm
            exterior_mm = [[p[0] * scale_mm_per_pixel, p[1] * scale_mm_per_pixel] for p in exterior_px]
            holes_mm = [[[p[0] * scale_mm_per_pixel, p[1] * scale_mm_per_pixel] for p in h] for h in oriented_holes_px]

            # Native closed line-path proposal matching Subpath contract
            subpaths: list[dict[str, Any]] = []
            if len(exterior_mm) >= 2:
                subpaths.append({
                    "start": (exterior_mm[0][0], exterior_mm[0][1]),
                    "segments": [{"kind": "line", "end": (p[0], p[1])} for p in exterior_mm[1:]],
                    "closed": True,
                })
            for h_mm in holes_mm:
                if len(h_mm) >= 2:
                    subpaths.append({
                        "start": (h_mm[0][0], h_mm[0][1]),
                        "segments": [{"kind": "line", "end": (p[0], p[1])} for p in h_mm[1:]],
                        "closed": True,
                    })

            min_x_mm = min(p[0] for p in exterior_mm)
            max_x_mm = max(p[0] for p in exterior_mm)
            min_y_mm = min(p[1] for p in exterior_mm)
            max_y_mm = max(p[1] for p in exterior_mm)

            area_px = abs(_signed_area(exterior_px)) - sum(abs(_signed_area(h)) for h in oriented_holes_px)
            area_mm2 = area_px * (scale_mm_per_pixel ** 2)

            raw_regions.append({
                "region_id": len(raw_regions),
                "color_index": color_idx,
                "color_rgba": color_rgba,
                "area_pixels": float(area_px),
                "source_area_pixels": float(source_area_px),
                "area_mm2": float(area_mm2),
                "bounds_mm": {
                    "x": min_x_mm,
                    "y": min_y_mm,
                    "width": max_x_mm - min_x_mm,
                    "height": max_y_mm - min_y_mm,
                },
                "polygon_pixels": {
                    "exterior": exterior_px,
                    "holes": oriented_holes_px,
                },
                "polygon_mm": {
                    "exterior": exterior_mm,
                    "holes": holes_mm,
                },
                "subpaths": subpaths,
            })

        if not is_truncated:total_regions_found = len(raw_regions)
        if simplified_count > 0:
            limitations.append(
                f"Polygon rings simplified with tolerance {simplify_mm} mm ({simplify_mm / scale_mm_per_pixel:.2f} px)."
            )

        if is_truncated:
            regions = raw_regions
            limitations.append(
                f"At least {total_regions_found} regions exceed max_regions={max_regions}; output truncated and remaining count unknown."
            )
        else:
            regions = raw_regions

    # 4. OCR Analysis
    ocr_data: dict[str, Any] | None = None
    clean_engine = engine.strip().lower()
    if clean_engine != "none":
        canonical_name, ocr_inst, is_modern = _build_ocr_engine(clean_engine, model_paths)
        bgr_array = np.asarray(oriented_img.convert("RGB"))[:, :, ::-1].copy()
        primary_labels = _run_single_ocr(ocr_inst, is_modern, bgr_array, scale_mm_per_pixel)

        review_candidates = [lbl for lbl in primary_labels if lbl["is_low_confidence"]]
        if any(lbl["confidence"] is None for lbl in primary_labels):
            limitations.append("Observed OCR confidence was missing for one or more labels and retained as null.")
        if review_candidates:
            limitations.append(f"{len(review_candidates)} OCR label(s) flagged for review (low or missing confidence).")

        comparison_data = None
        if compare_engine and compare_engine.strip().lower() != "none":
            cmp_canon, cmp_inst, cmp_is_modern = _build_ocr_engine(compare_engine, model_paths)
            cmp_labels = _run_single_ocr(cmp_inst, cmp_is_modern, bgr_array, scale_mm_per_pixel)

            disagreements: list[dict[str, Any]] = []
            matched_cmp = set()
            spatial_agreement = 0
            text_agreement = 0

            for p_lbl in primary_labels:
                best_iou = 0.0
                best_idx = -1
                for idx, c_lbl in enumerate(cmp_labels):
                    iou = _polygon_iou(p_lbl["quad_mm"], c_lbl["quad_mm"])
                    if iou > best_iou:
                        best_iou = iou
                        best_idx = idx

                if best_iou >= 0.30 and best_idx >= 0:
                    spatial_agreement += 1
                    matched_cmp.add(best_idx)
                    c_match = cmp_labels[best_idx]
                    if p_lbl["text"].strip() == c_match["text"].strip():
                        text_agreement += 1
                    else:
                        disagreements.append({
                            "type": "text_mismatch",
                            "spatial_iou": best_iou,
                            "primary": {
                                "text": p_lbl["text"],
                                "confidence": p_lbl["confidence"],
                                "quad_mm": p_lbl["quad_mm"],
                            },
                            "compare": {
                                "text": c_match["text"],
                                "confidence": c_match["confidence"],
                                "quad_mm": c_match["quad_mm"],
                            },
                        })
                else:
                    disagreements.append({
                        "type": "primary_only",
                        "primary": {
                            "text": p_lbl["text"],
                            "confidence": p_lbl["confidence"],
                            "quad_mm": p_lbl["quad_mm"],
                        },
                    })

            for idx, c_lbl in enumerate(cmp_labels):
                if idx not in matched_cmp:
                    disagreements.append({
                        "type": "compare_only",
                        "compare": {
                            "text": c_lbl["text"],
                            "confidence": c_lbl["confidence"],
                            "quad_mm": c_lbl["quad_mm"],
                        },
                    })

            comparison_data = {
                "primary_engine": canonical_name,
                "compare_engine": cmp_canon,
                "primary_label_count": len(primary_labels),
                "compare_label_count": len(cmp_labels),
                "spatial_agreement_count": spatial_agreement,
                "text_agreement_count": text_agreement,
                "disagreements": disagreements,
                "labels": cmp_labels,
                "note": (
                    "Spatial agreement between OCR engines does not establish truth; "
                    "semantic geological interpretation is not supplied by OCR."
                ),
            }
            limitations.append(
                "Spatial comparison performed between OCR engines; note that agreement does not guarantee ground truth."
            )
            review_candidates.extend(d for d in disagreements)

        ocr_data = {
            "engine": canonical_name,
            "labels": primary_labels,
            "review_candidates": review_candidates,
            "comparison": comparison_data,
        }

    # Final check: ensure source image on disk was not modified
    final_bytes = path_obj.read_bytes()
    final_sha256 = hashlib.sha256(final_bytes).hexdigest()
    source_unchanged = (final_sha256 == source_sha256)
    if not source_unchanged:raise RuntimeError("Integrity check failed: source file was modified during analysis")

    return {
        "source": {
            "path": str(path_obj),
            "sha256": source_sha256,
            "unchanged": source_unchanged,
            "original_dimensions": {"width": orig_w, "height": orig_h},
            "exif_orientation": exif_orientation,
            "oriented_dimensions": {"width": oriented_w, "height": oriented_h},
        },
        "coordinates": {
            "contract": "top-left +y down, pixel boundary to mm",
            "origin": [0.0, 0.0],
            "page_width_mm": float(page_width_mm),
            "page_height_mm": float(page_height_mm),
            "scale_mm_per_pixel": float(scale_mm_per_pixel),
            "pixel_size_mm": [float(scale_mm_per_pixel), float(scale_mm_per_pixel)],
        },
        "palette": [list(c) for c in palette],
        "regions": regions,
        "ocr": ocr_data,
        "limitations": limitations,
        "is_truncated": is_truncated,
        "total_regions_found": total_regions_found,
        "region_count_complete": not is_truncated,
        "returned_regions_count": len(regions),
    }
