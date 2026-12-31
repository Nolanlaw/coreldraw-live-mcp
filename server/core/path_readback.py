"""Identity, closed paths, effects and state normalization."""
from __future__ import annotations
import math
from typing import Any
from core.path_models import (
    _normalize_distances, CDR_TEXT_ON_PATH, CDR_ARTISTIC_TEXT, CDR_ARTISTIC_FITTED_TEXT, CDR_TEXT_SHAPE,
    NATIVE_TO_ORIENTATION, NATIVE_TO_PLACEMENT, NATIVE_TO_QUADRANT, NATIVE_TO_VERT_PLACEMENT,
)


def _normalize_op(op: Any) -> dict[str, Any]:
    """Extract a dictionary representation from Pydantic model or dict."""
    if hasattr(op, "model_dump"):
        return _normalize_distances(op.model_dump())
    if hasattr(op, "dict"):
        return _normalize_distances(op.dict())
    if isinstance(op, dict):
        return _normalize_distances(dict(op))
    return {}


def _get_shape_id(shape: Any) -> str:
    """Retrieve stable string identifier for a Corel shape."""
    if shape is None:
        return ""
    static_id = getattr(shape, "StaticID", None)
    if static_id is not None:
        return str(static_id)
    raise RuntimeError('TEXT_PATH_READBACK_FAILED: controlling shape has no StaticID')


def _get_geo_factor(geo: Any = None) -> float:
    """Extract document mm conversion factor, defaulting to 1.0 (millimeters)."""
    if geo is not None:
        factor = getattr(geo, "factor", None)
        if factor is not None:
            try:
                val = float(factor)
                if val > 0 and math.isfinite(val):
                    return val
            except (ValueError, TypeError):
                raise ValueError('TEXT_PATH_UNITS_INVALID: conversion factor must be positive and finite')
        raise ValueError('TEXT_PATH_UNITS_INVALID: conversion factor must be positive and finite')
    return 1.0


def find_text_on_path_effect(shape: Any) -> tuple[int, Any, Any] | None:
    """Locate the TextOnPath effect on a shape, returning (index, effect, text_on_path).

    Returns None if no TextOnPath effect exists.
    Raises RuntimeError if effect type is cdrTextOnPath but TextOnPath dispatch is invalid.
    """
    effects = getattr(shape, "Effects", None)
    if effects is None:
        return None
    count = int(effects.Count)

    for i in range(1, count + 1):
        try:
            eff = effects.Item(i) if hasattr(effects, "Item") else effects(i)
            eff_type = int(getattr(eff, "Type", 0))
            if eff_type == CDR_TEXT_ON_PATH:
                top = getattr(eff, "TextOnPath", None)
                if top is None:
                    raise RuntimeError(
                        f"UNSUPPORTED_EFFECT_STATE: Shape {_get_shape_id(shape)} has effect type {CDR_TEXT_ON_PATH} "
                        "but TextOnPath property returned None"
                    )
                return i, eff, top
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f'TEXT_PATH_READBACK_FAILED: effect {i} could not be inspected') from exc

    return None


# ---------------------------------------------------------------------------
# Readback State
# ---------------------------------------------------------------------------

def _path_closed(path):
    try:return bool(path.DisplayCurve.Closed)
    except AttributeError:
        if hasattr(path,'_oleobj_'):raise
        return int(path.Type) in {1,2,4}  # Earlier pure fixtures lack DisplayCurve.


def _fitted_options(top, closed, factor):
    # Public properties from IVGEffectTextOnPath
    native_orient = int(getattr(top, "Orientation", 0))
    if native_orient not in NATIVE_TO_ORIENTATION:
        raise ValueError(f"UNSUPPORTED_EFFECT_STATE: Unknown native orientation value {native_orient}")
    orientation_str = NATIVE_TO_ORIENTATION[native_orient]

    # Placement is the open-path alternative to a closed path's Quadrant.
    # Its v21 getter raises E_FAIL on closed paths.
    native_placement = int(top.Placement) if not closed else None
    if not closed and native_placement not in NATIVE_TO_PLACEMENT:
        raise ValueError(f"UNSUPPORTED_EFFECT_STATE: Unknown native placement value {native_placement}")
    placement_str = NATIVE_TO_PLACEMENT[native_placement] if not closed else None

    # The v21 getter itself raises on open paths; no quadrant exists there.
    native_quadrant = int(top.Quadrant) if closed else None
    if closed and native_quadrant not in NATIVE_TO_QUADRANT:
        raise ValueError(f"UNSUPPORTED_EFFECT_STATE: Unknown native quadrant value {native_quadrant}")
    quadrant_str = NATIVE_TO_QUADRANT[native_quadrant] if closed else None

    native_vert = int(getattr(top, "VertPlacement", 0))
    if native_vert not in NATIVE_TO_VERT_PLACEMENT:
        raise ValueError(f"UNSUPPORTED_EFFECT_STATE: Unknown native vert_placement value {native_vert}")
    vert_placement_str = NATIVE_TO_VERT_PLACEMENT[native_vert]

    place_on_other_side = bool(getattr(top, "PlaceOnOtherSide", False))

    raw_dist = float(getattr(top, "DistanceFromPath", 0.0))
    raw_offset = float(getattr(top, "Offset", 0.0))
    if not math.isfinite(raw_dist) or not math.isfinite(raw_offset):
        raise RuntimeError('TEXT_PATH_READBACK_FAILED: nonfinite native distances')
    dist_mm = round(raw_dist * factor, 5)
    offset_mm = round(raw_offset * factor, 5)
    return {
        "distance_from_path_mm": dist_mm,
        "offset_mm": offset_mm,
        "orientation": orientation_str,
        "orientation_native": native_orient,
        "placement": placement_str,
        "placement_native": native_placement,
        "quadrant": quadrant_str,
        "quadrant_native": native_quadrant,
        "vert_placement": vert_placement_str,
        "vert_placement_native": native_vert,
        "place_on_other_side": place_on_other_side,
    }


def read_text_path_state(
    shape: Any,
    doc: Any = None,
    geo: Any = None,
) -> dict[str, Any]:
    """Read complete native text-on-path state and relationship fields without mutation.

    Fails visibly on unsupported effect state or unknown native enumerations.
    """
    shape_id = _get_shape_id(shape)
    shape_type = int(getattr(shape, "Type", 0))
    text_obj = shape.Text if shape_type == CDR_TEXT_SHAPE else None

    # Detect text type
    if text_obj is not None:
        is_artistic = int(text_obj.Type) in {CDR_ARTISTIC_TEXT,CDR_ARTISTIC_FITTED_TEXT}
        text_type = "artistic" if is_artistic else "paragraph"
        story = getattr(text_obj, "Story", None)
        text_content = str(getattr(story, "Text", "")) if story is not None else ""
    else:
        text_type = "none"
        text_content = ""

    # Locate effect
    found = find_text_on_path_effect(shape)
    if found is None:
        return {
            "shape_id": shape_id,
            "is_on_path": False,
            "native_text_type":int(text_obj.Type) if text_obj is not None else None,
            "shape_type": shape_type,
            "text_type": text_type,
            "text_content": text_content,
            "effect_index": None,
            "text_shape_id": shape_id if text_type == "artistic" else None,
            "path_shape_id": None,
            "distance_from_path_mm": None,
            "offset_mm": None,
            "orientation": None,
            "orientation_native": None,
            "placement": None,
            "placement_native": None,
            "quadrant": None,
            "quadrant_native": None,
            "vert_placement": None,
            "vert_placement_native": None,
            "place_on_other_side": None,
        }

    effect_idx, _, top = found
    factor = _get_geo_factor(geo)
    text_shape=top.Text;path_shape=top.Path
    if text_shape is None or path_shape is None:
        raise RuntimeError('TEXT_PATH_READBACK_FAILED: native controlling text or path is missing')
    closed=_path_closed(path_shape)
    options = _fitted_options(top, closed, factor)
    story = getattr(text_shape.Text, "Story", None)
    if story is not None:
        text_content = str(getattr(story, "Text", text_content))

    return {
        "shape_id": shape_id,
        "is_on_path": True,
        "native_text_type":int(text_shape.Text.Type),
        "shape_type": shape_type,
        "text_type": text_type,
        "text_content": text_content,
        "effect_index": effect_idx,
        "text_shape_id": _get_shape_id(text_shape),
        "path_shape_id": _get_shape_id(path_shape),
        **options,
    }
