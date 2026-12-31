"""Fit, edit and detach guards."""
from __future__ import annotations
import math
from typing import Any
from core.path_models import (
    CDR_ARTISTIC_TEXT, CDR_ARTISTIC_FITTED_TEXT, CDR_TEXT_SHAPE, ORIENTATION_TO_NATIVE,
    PLACEMENT_TO_NATIVE, QUADRANT_TO_NATIVE, VERT_PLACEMENT_TO_NATIVE,
)
from core.path_readback import _normalize_op, _get_shape_id, find_text_on_path_effect, _path_closed


def preflight_fit_to_path(
    text_shape: Any,
    path_shape: Any,
    op: Any = None,
    doc: Any = None,
) -> dict[str, Any]:
    """Validate shapes before text.fit_to_path without mutating host state."""
    if text_shape is None:
        raise ValueError("MISSING_TEXT_SHAPE: Text shape must not be None")
    if path_shape is None:
        raise ValueError("MISSING_PATH_SHAPE: Path shape must not be None")

    text_id = _get_shape_id(text_shape)
    path_id = _get_shape_id(path_shape)

    # 1. Reject locked shapes and non-editable layers
    if bool(getattr(text_shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Text shape {text_id} is locked")
    if bool(getattr(path_shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Path shape {path_id} is locked")

    for item, label, sid in ((text_shape, "Text", text_id), (path_shape, "Path", path_id)):
        layer = getattr(item, "Layer", None)
        if layer is not None and not bool(getattr(layer, "Editable", True)):
            raise ValueError(f"LOCKED_SHAPE: {label} shape {sid} layer is not editable")

    # 2. Reject self-fit
    if (text_shape is path_shape) or (text_id and path_id and text_id == path_id):
        raise ValueError(f"CYCLE_DETECTED: Text shape {text_id} cannot fit to itself")

    # 3. Reject non-text shapes
    text_type_code = int(getattr(text_shape, "Type", 0))
    text_obj = getattr(text_shape, "Text", None)
    if text_type_code != CDR_TEXT_SHAPE or text_obj is None:
        raise ValueError(f"NON_TEXT_SHAPE: Shape {text_id} is not a text shape (Type={text_type_code})")

    # 4. Artistic text required (cdrParagraphText rejected)
    is_artistic = int(text_obj.Type) in {CDR_ARTISTIC_TEXT,CDR_ARTISTIC_FITTED_TEXT}
    if not is_artistic:
        raise ValueError(
            f"ARTISTIC_TEXT_REQUIRED: Shape {text_id} is paragraph text; "
            "CorelDRAW FitToPath requires artistic text"
        )

    if int(path_shape.Type) not in {1,2,3,4}:
        raise ValueError('VECTOR_PATH_REQUIRED: text cannot follow another text object or an unmodeled path type')

    # 5. Guard against already-fitted text
    existing_effect = find_text_on_path_effect(text_shape)
    if existing_effect is not None:
        raise ValueError(f"ALREADY_ON_PATH: Text shape {text_id} already has a TextOnPath effect")

    # 6. Validate op parameters if provided
    if op is not None:
        norm_op = _normalize_op(op)
        if norm_op.get('quadrant') is not None and not _path_closed(path_shape):
            raise ValueError('CLOSED_PATH_REQUIRED: quadrant is unavailable on open paths')
        if norm_op.get('placement') is not None and _path_closed(path_shape):
            raise ValueError('OPEN_PATH_REQUIRED: use quadrant for closed paths')
        for enum_field, val, valid_map in (
            ("orientation", norm_op.get("orientation"), ORIENTATION_TO_NATIVE),
            ("placement", norm_op.get("placement"), PLACEMENT_TO_NATIVE),
            ("quadrant", norm_op.get("quadrant"), QUADRANT_TO_NATIVE),
            ("vert_placement", norm_op.get("vert_placement"), VERT_PLACEMENT_TO_NATIVE),
        ):
            if val is not None and val not in valid_map:
                raise ValueError(f"INVALID_ENUM: Invalid {enum_field} value: {val!r}")

        for num_field in ("distance_from_path_mm", "distance_from_path", "offset_mm", "offset"):
            nval = norm_op.get(num_field)
            if nval is not None:
                if not isinstance(nval, (int, float)) or not math.isfinite(nval):
                    raise ValueError(f"NONFINITE_DISTANCE: {num_field} must be a finite number: {nval!r}")

    story = getattr(text_obj, "Story", None)
    text_content = str(getattr(story, "Text", "")) if story is not None else ""

    return {
        "valid": True,
        "text_shape_id": text_id,
        "path_shape_id": path_id,
        "text_content": text_content,
        "text_type": "artistic",
    }


def preflight_path_options(
    shape: Any,
    op: Any = None,
    doc: Any = None,
) -> dict[str, Any]:
    """Validate shape and parameters before text.path_options without mutating host state."""
    if shape is None:
        raise ValueError("MISSING_SHAPE: Shape must not be None")
    shape_id = _get_shape_id(shape)

    # 1. Lock check
    if bool(getattr(shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Shape {shape_id} is locked")
    layer = getattr(shape, "Layer", None)
    if layer is not None and not bool(getattr(layer, "Editable", True)):
        raise ValueError(f"LOCKED_SHAPE: Shape {shape_id} layer is not editable")

    # 2. Must have TextOnPath effect
    found = find_text_on_path_effect(shape)
    if found is None:
        raise ValueError(f"NO_TEXT_ON_PATH_EFFECT: Shape {shape_id} does not have a TextOnPath effect")

    # 3. Validate op options
    norm_op = _normalize_op(op) if op is not None else {}
    for enum_field, val, valid_map in (
        ("orientation", norm_op.get("orientation"), ORIENTATION_TO_NATIVE),
        ("placement", norm_op.get("placement"), PLACEMENT_TO_NATIVE),
        ("quadrant", norm_op.get("quadrant"), QUADRANT_TO_NATIVE),
        ("vert_placement", norm_op.get("vert_placement"), VERT_PLACEMENT_TO_NATIVE),
    ):
        if val is not None and val not in valid_map:
            raise ValueError(f"INVALID_ENUM: Invalid {enum_field} value: {val!r}")

    for num_field in ("distance_from_path_mm", "distance_from_path", "offset_mm", "offset"):
        nval = norm_op.get(num_field)
        if nval is not None:
            if not isinstance(nval, (int, float)) or not math.isfinite(nval):
                raise ValueError(f"NONFINITE_DISTANCE: {num_field} must be a finite number: {nval!r}")

    effect_idx, _, top = found
    text_shape = getattr(top, "Text", None)
    path_shape = getattr(top, "Path", None)
    if norm_op.get('quadrant') is not None and not _path_closed(path_shape):
        raise ValueError('CLOSED_PATH_REQUIRED: quadrant is unavailable on open paths')
    if norm_op.get('placement') is not None and _path_closed(path_shape):
        raise ValueError('OPEN_PATH_REQUIRED: use quadrant for closed paths')

    return {
        "valid": True,
        "shape_id": shape_id,
        "effect_index": effect_idx,
        "text_shape_id": _get_shape_id(text_shape) if text_shape else shape_id,
        "path_shape_id": _get_shape_id(path_shape) if path_shape else None,
    }


def preflight_detach_from_path(
    shape: Any,
    op: Any = None,
    doc: Any = None,
) -> dict[str, Any]:
    """Validate shape before text.detach_from_path without mutating host state."""
    if shape is None:
        raise ValueError("MISSING_SHAPE: Shape must not be None")
    shape_id = _get_shape_id(shape)

    # 1. Lock check
    if bool(getattr(shape, "Locked", False)):
        raise ValueError(f"LOCKED_SHAPE: Shape {shape_id} is locked")
    layer = getattr(shape, "Layer", None)
    if layer is not None and not bool(getattr(layer, "Editable", True)):
        raise ValueError(f"LOCKED_SHAPE: Shape {shape_id} layer is not editable")

    # 2. Must have TextOnPath effect
    found = find_text_on_path_effect(shape)
    if found is None:
        raise ValueError(f"NO_TEXT_ON_PATH_EFFECT: Shape {shape_id} does not have a TextOnPath effect to detach")

    effect_idx, _, top = found
    text_shape = getattr(top, "Text", None)
    path_shape = getattr(top, "Path", None)

    norm_op = _normalize_op(op) if op is not None else {}
    method = norm_op.get("method", "separate")
    if method != "separate":
        raise ValueError(f"INVALID_METHOD: Native v21 detachment uses 'separate', got: {method!r}")
    if text_shape is None or path_shape is None:
        raise ValueError('TEXT_PATH_READBACK_FAILED: missing detachment participants')
    if bool(path_shape.Locked) or not bool(path_shape.Layer.Editable):
        raise ValueError('LOCKED_SHAPE: controlling path is locked')

    return {
        "valid": True,
        "shape_id": shape_id,
        "effect_index": effect_idx,
        "text_shape_id": _get_shape_id(text_shape) if text_shape else shape_id,
        "path_shape_id": _get_shape_id(path_shape) if path_shape else None,
        "method": method,
    }
