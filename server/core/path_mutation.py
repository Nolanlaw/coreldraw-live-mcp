"""Options and mutation."""
from __future__ import annotations
from typing import Any
from core.path_models import (
    ORIENTATION_TO_NATIVE, PLACEMENT_TO_NATIVE, QUADRANT_TO_NATIVE, VERT_PLACEMENT_TO_NATIVE,
)
from core.path_readback import (
    _normalize_op, _get_shape_id, _get_geo_factor, find_text_on_path_effect, read_text_path_state,
)
from core.path_preflight import preflight_fit_to_path, preflight_path_options, preflight_detach_from_path


def _apply_options(top,op,geo):
    values=_normalize_op(op) if op is not None else {}
    factor=_get_geo_factor(geo)
    for key,attribute,mapping in (
        ('orientation','Orientation',ORIENTATION_TO_NATIVE),
        ('placement','Placement',PLACEMENT_TO_NATIVE),
        ('quadrant','Quadrant',QUADRANT_TO_NATIVE),
        ('vert_placement','VertPlacement',VERT_PLACEMENT_TO_NATIVE),
        ('place_on_other_side','PlaceOnOtherSide',None),
    ):
        value=values.get(key)
        if value is not None:setattr(top,attribute,mapping[value] if mapping is not None else bool(value))
    for key,alias,attribute in (
        ('distance_from_path_mm','distance_from_path','DistanceFromPath'),
        ('offset_mm','offset','Offset'),
    ):
        value=values.get(key,values.get(alias))
        if value is not None:setattr(top,attribute,value/factor)


def apply_fit_to_path(
    text_shape: Any,
    path_shape: Any,
    op: Any = None,
    doc: Any = None,
    geo: Any = None,
) -> dict[str, Any]:
    """Fit an artistic text shape to a vector path using native v21 Text.FitToPath.

    Preserves path object, editable text content, and per-glyph formatting.
    Returns fresh readback state after application.
    """
    # 1. Preflight
    preflight_fit_to_path(text_shape, path_shape, op=op, doc=doc)

    # 2. Native FitToPath call
    text_obj = text_shape.Text
    eff = text_obj.FitToPath(path_shape)

    # 3. Locate newly created TextOnPath effect
    top = getattr(eff, "TextOnPath", None)
    if top is None:
        found = find_text_on_path_effect(text_shape)
        if found is not None:
            _, eff, top = found

    if top is None:
        raise RuntimeError(
            "APPLY_FAILED: Text.FitToPath completed but EffectTextOnPath object could not be resolved"
        )

    _apply_options(top,op,geo)

    # 5. Return fresh readback state
    return read_text_path_state(text_shape, doc=doc, geo=geo)


def apply_path_options(
    shape: Any,
    op: Any = None,
    doc: Any = None,
    geo: Any = None,
) -> dict[str, Any]:
    """Modify properties on an existing native TextOnPath effect."""
    # 1. Preflight
    preflight_path_options(shape, op=op, doc=doc)

    found = find_text_on_path_effect(shape)
    if found is None:
        raise RuntimeError("APPLY_FAILED: Shape has no TextOnPath effect")

    _, _, top = found
    _apply_options(top,op,geo)

    # 3. Return fresh readback state
    return read_text_path_state(shape, doc=doc, geo=geo)


def apply_detach_from_path(
    shape: Any,
    op: Any = None,
    doc: Any = None,
    geo: Any = None,
) -> dict[str, Any]:
    """Separate both native participants; Effect.Clear is a v21 no-op here."""
    # 1. Preflight
    preflight_detach_from_path(shape, op=op, doc=doc)

    found = find_text_on_path_effect(shape)
    if found is None:
        raise RuntimeError("APPLY_FAILED: Shape has no TextOnPath effect to detach")

    _, eff, top = found
    norm_op = _normalize_op(op) if op is not None else {}
    method = norm_op.get("method", "separate")

    text_shape = getattr(top, "Text", None)
    path_shape = getattr(top, "Path", None)
    text_id = _get_shape_id(text_shape) if text_shape else _get_shape_id(shape)
    path_id = _get_shape_id(path_shape) if path_shape else None

    if doc is None:raise ValueError('DOCUMENT_REQUIRED: use the bound native document')
    from core.selection import selection_scope
    participants=doc.Application.CreateShapeRange()
    participants.Add(text_shape);participants.Add(path_shape)
    with selection_scope(doc):
        participants.CreateSelection()
        participants.BreakApartEx()
    if find_text_on_path_effect(text_shape) is not None:
        raise RuntimeError('TEXT_PATH_DETACH_FAILED: native association remains')

    # 3. Return receipt
    return {
        "detached": True,
        "method": method,
        "text_shape_id": text_id,
        "path_shape_id": path_id,
    }
