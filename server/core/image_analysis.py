"""OCR comparison, provenance and final report."""
from __future__ import annotations

import math
import hashlib
from .image_ocr import _build_ocr_engine, _match_boxes, _run_single_ocr
from .image_regions import _trace_regions
from .image_source import _exclusion_mask, _load_source, _physical_scale
from pathlib import Path
from PIL import Image
from typing import Any


def _compare_labels(primary_labels, cmp_labels, canonical_name, cmp_canon):
    disagreements: list[dict[str, Any]] = []
    matches, matched_cmp = _match_boxes(primary_labels, cmp_labels)
    spatial_agreement = len(matches)
    text_agreement = 0

    for i, p_lbl in enumerate(primary_labels):
        if i in matches:
            best_idx, best_iou = matches[i]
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

    return {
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


def _analyze_ocr(oriented_img, engine, model_paths, compare_engine, scale_mm_per_pixel, limitations):
    import numpy as np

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

            comparison_data = _compare_labels(primary_labels, cmp_labels, canonical_name, cmp_canon)
            limitations.append(
                "Spatial comparison performed between OCR engines; note that agreement does not guarantee ground truth."
            )
            review_candidates.extend(comparison_data["disagreements"])

        ocr_data = {
            "engine": canonical_name,
            "labels": primary_labels,
            "review_candidates": review_candidates,
            "comparison": comparison_data,
        }
    return ocr_data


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
    *,
    max_colors: int | None = None,
    simplify_tolerance_mm: float | None = None,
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
        import numpy
    except ImportError as exc:
        raise ImportError('Image reconstruction needs NumPy; install .[reconstruction].') from exc
    if max_colors is not None:
        if palette_colors is not None and palette_colors != max_colors:
            raise ValueError("Conflicting palette_colors and max_colors")
        palette_colors = max_colors
    if simplify_tolerance_mm is not None:
        if simplify_mm and simplify_mm != simplify_tolerance_mm:
            raise ValueError("Conflicting simplify_mm and simplify_tolerance_mm")
        simplify_mm = simplify_tolerance_mm
    try:
        page_width_mm = float(page_width_mm)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("page_width_mm must be positive and finite") from exc
    if not math.isfinite(page_width_mm) or page_width_mm <= 0:
        raise ValueError(f"page_width_mm must be positive, got {page_width_mm}")
    if not isinstance(max_regions,int) or isinstance(max_regions,bool) or max_regions < 1:
        raise ValueError(f"max_regions must be at least 1, got {max_regions}")
    if not math.isfinite(simplify_mm) or simplify_mm < 0:
        raise ValueError(f"simplify_mm must be non-negative, got {simplify_mm}")
    if palette_colors is not None and (not isinstance(palette_colors,int) or isinstance(palette_colors,bool) or not 1 <= palette_colors <= 256):
        raise ValueError(f"palette_colors must be in 1..256 or None, got {palette_colors}")

    decode = include_regions or engine.strip().lower() != "none"
    path_obj, source, oriented_img, width, height = _load_source(source_path, decode)
    scale_mm_per_pixel, page_height_mm = _physical_scale(page_width_mm, width, height, include_regions)
    limitations = []
    palette, regions = [], []
    total_regions_found = 0
    is_truncated = False
    if include_regions:
        mask = _exclusion_mask(text_exclusions, width, height, limitations)
        palette, regions, total_regions_found, is_truncated = _trace_regions(
            oriented_img, palette_colors, mask, limitations, max_regions, simplify_mm, scale_mm_per_pixel
        )
    ocr_data = _analyze_ocr(oriented_img, engine, model_paths, compare_engine, scale_mm_per_pixel, limitations)

    # Final check: ensure source image on disk was not modified
    final_bytes = path_obj.read_bytes()
    final_sha256 = hashlib.sha256(final_bytes).hexdigest()
    source_unchanged = final_sha256 == source["sha256"]
    if not source_unchanged:raise RuntimeError("Integrity check failed: source file was modified during analysis")

    return {
        "source": {**source, "unchanged": source_unchanged},
        "coordinates": {
            "contract": "top-left +y down, pixel boundary to mm",
            "origin": [0.0, 0.0],
            "page_width_mm": float(page_width_mm),
            "page_height_mm": float(page_height_mm),
            "scale_mm_per_pixel": float(scale_mm_per_pixel),
            "pixel_size_mm": [float(scale_mm_per_pixel), float(scale_mm_per_pixel)],
        },
        "palette": palette,
        "regions": regions,
        "ocr": ocr_data,
        "limitations": limitations,
        "is_truncated": is_truncated,
        "total_regions_found": total_regions_found,
        "region_count_complete": include_regions and not is_truncated,
        "returned_regions_count": len(regions),
    }
