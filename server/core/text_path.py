"""Native text-to-path models, validation, readback and adapter for CorelDRAW v21.

Follows CorelDRAW 2019 (v21) TLB definitions for IVGEffectTextOnPath and IVGEffect.
Distances in public APIs use page-top-left millimeters and convert through
PageGeometry factor. Native enumerations use named Literals with explicit maps.
The shared transaction verifier additionally protects glyph formatting, path
geometry and all unrelated objects; these local checks alone do not prove that.
"""
from __future__ import annotations

import math
from typing import Any, Literal
from pydantic import Field, model_validator

from core.contract_base import Model, Target


# ---------------------------------------------------------------------------
# Native Enumeration Maps (CorelDRAW 2019 / v21 VGCoreAuto.tlb)
# ---------------------------------------------------------------------------

# cdrEffectType
CDR_TEXT_ON_PATH: int = 3

# cdrTextType
CDR_ARTISTIC_TEXT: int = 0
CDR_ARTISTIC_FITTED_TEXT: int = 2
CDR_PARAGRAPH_TEXT: int = 1

# cdrShapeType
CDR_TEXT_SHAPE: int = 6

# cdrFittedOrientation
FittedOrientation = Literal[
    "rotate",
    "vertical_skew",
    "horizontal_skew",
    "upright",
    "transform",
]

ORIENTATION_TO_NATIVE: dict[str, int] = {
    "rotate": 0,           # cdrRotateOrientation
    "vertical_skew": 1,    # cdrVerticalSkewOrientation
    "horizontal_skew": 2,  # cdrHorizontalSkewOrientation
    "upright": 3,          # cdrUprightOrientation
    "transform": 4,        # cdrTransformOrientation
}
NATIVE_TO_ORIENTATION: dict[int, str] = {v: k for k, v in ORIENTATION_TO_NATIVE.items()}

# cdrFittedPlacement
FittedPlacement = Literal[
    "left",
    "right",
    "center",
]

PLACEMENT_TO_NATIVE: dict[str, int] = {
    "left": 0,    # cdrLeftPlacement
    "right": 1,   # cdrRightPlacement
    "center": 2,  # cdrCenterPlacement
}
NATIVE_TO_PLACEMENT: dict[int, str] = {v: k for k, v in PLACEMENT_TO_NATIVE.items()}

# cdrFittedQuadrant
FittedQuadrant = Literal[
    "left",
    "right",
    "top",
    "bottom",
]

QUADRANT_TO_NATIVE: dict[str, int] = {
    "left": 0,    # cdrLeftQuadrant
    "right": 1,   # cdrRightQuadrant
    "top": 2,     # cdrTopQuadrant
    "bottom": 3,  # cdrBottomQuadrant
}
NATIVE_TO_QUADRANT: dict[int, str] = {v: k for k, v in QUADRANT_TO_NATIVE.items()}

# cdrFittedVertPlacement
FittedVertPlacement = Literal[
    "custom",
    "baseline",
    "ascender",
    "descender",
    "center",
]

VERT_PLACEMENT_TO_NATIVE: dict[str, int] = {
    "custom": 0,     # cdrCustomVertPlacement
    "baseline": 1,   # cdrBaselineVertPlacement
    "ascender": 2,   # cdrAscenderVertPlacement
    "descender": 3,  # cdrDescenderVertPlacement
    "center": 4,     # cdrCenterVertPlacement
}
NATIVE_TO_VERT_PLACEMENT: dict[int, str] = {v: k for k, v in VERT_PLACEMENT_TO_NATIVE.items()}


# ---------------------------------------------------------------------------
# Pydantic Operation Models
# ---------------------------------------------------------------------------

class FitTextToPath(Target):
    """Typed operation to fit an artistic text shape to a vector path."""
    op: Literal["text.fit_to_path"] = "text.fit_to_path"
    path_shape_id: str | None = Field(default=None, description="StaticID or name of the path shape")
    path_target: str | None = Field(default=None, description="Alternative target key for the path shape")
    orientation: FittedOrientation | None = Field(default=None, description="Orientation of glyphs along path")
    placement: FittedPlacement | None = Field(default=None, description="Alignment along path")
    quadrant: FittedQuadrant | None = Field(default=None, description="Quadrant placement for closed paths")
    vert_placement: FittedVertPlacement | None = Field(default=None, description="Vertical baseline/anchor placement")
    distance_from_path_mm: float | None = Field(default=None, description="Distance from path in millimeters")
    distance_from_path: float | None = Field(default=None, description="Alias for distance_from_path_mm")
    offset_mm: float | None = Field(default=None, description="Horizontal shift along path in millimeters")
    offset: float | None = Field(default=None, description="Alias for offset_mm")
    place_on_other_side: bool | None = Field(default=None, description="Mirror text to opposite side of path")

    @model_validator(mode="after")
    def validate_fit_to_path(self):
        if not (self.path_shape_id or self.path_target):
            raise ValueError("text.fit_to_path requires a nonempty path_shape_id or path_target")
        # Normalize aliases
        if self.distance_from_path_mm is None and self.distance_from_path is not None:
            self.distance_from_path_mm = self.distance_from_path
        if self.offset_mm is None and self.offset is not None:
            self.offset_mm = self.offset
        return self


class TextPathOptions(Target):
    """Typed operation to modify options on an existing text-on-path effect."""
    op: Literal["text.path_options"] = "text.path_options"
    orientation: FittedOrientation | None = Field(default=None, description="Orientation of glyphs along path")
    placement: FittedPlacement | None = Field(default=None, description="Alignment along path")
    quadrant: FittedQuadrant | None = Field(default=None, description="Quadrant placement for closed paths")
    vert_placement: FittedVertPlacement | None = Field(default=None, description="Vertical baseline/anchor placement")
    distance_from_path_mm: float | None = Field(default=None, description="Distance from path in millimeters")
    distance_from_path: float | None = Field(default=None, description="Alias for distance_from_path_mm")
    offset_mm: float | None = Field(default=None, description="Horizontal shift along path in millimeters")
    offset: float | None = Field(default=None, description="Alias for offset_mm")
    place_on_other_side: bool | None = Field(default=None, description="Mirror text to opposite side of path")

    @model_validator(mode="after")
    def validate_options(self):
        # Normalize aliases
        if self.distance_from_path_mm is None and self.distance_from_path is not None:
            self.distance_from_path_mm = self.distance_from_path
        if self.offset_mm is None and self.offset is not None:
            self.offset_mm = self.offset

        options = (
            self.orientation,
            self.placement,
            self.quadrant,
            self.vert_placement,
            self.distance_from_path_mm,
            self.offset_mm,
            self.place_on_other_side,
        )
        if all(opt is None for opt in options):
            raise ValueError("text.path_options requires at least one property to update")
        return self


class DetachTextFromPath(Target):
    """Typed operation to detach an artistic text shape from its path."""
    op: Literal["text.detach_from_path"] = "text.detach_from_path"
    method: Literal["separate"] = Field(
        default="separate",
        description="Separate editable text and its path through native ShapeRange.BreakApartEx",
    )


TEXT_PATH_OPERATIONS = (FitTextToPath, TextPathOptions, DetachTextFromPath)
TEXT_PATH_OP_NAMES = frozenset(cls.model_fields["op"].default for cls in TEXT_PATH_OPERATIONS)


# ---------------------------------------------------------------------------
# Helper Utilities
# ---------------------------------------------------------------------------

def _normalize_op(op: Any) -> dict[str, Any]:
    """Extract a dictionary representation from Pydantic model or dict."""
    if hasattr(op, "model_dump"):
        return op.model_dump()
    if hasattr(op, "dict"):
        return op.dict()
    if isinstance(op, dict):
        return dict(op)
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

    effect_idx, effect, top = found
    factor = _get_geo_factor(geo)
    text_shape=top.Text;path_shape=top.Path
    if text_shape is None or path_shape is None:
        raise RuntimeError('TEXT_PATH_READBACK_FAILED: native controlling text or path is missing')
    closed=_path_closed(path_shape)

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

    # Controlling shapes
    text_shape = getattr(top, "Text", None)
    path_shape = getattr(top, "Path", None)
    if text_shape is None or path_shape is None:
        raise RuntimeError('TEXT_PATH_READBACK_FAILED: native controlling text or path is missing')
    text_id = _get_shape_id(text_shape) if text_shape is not None else shape_id
    path_id = _get_shape_id(path_shape) if path_shape is not None else None

    # Read text content from controlling text shape if available
    if text_shape is not None and getattr(text_shape, "Text", None) is not None:
        ctl_text = text_shape.Text
        ctl_story = getattr(ctl_text, "Story", None)
        if ctl_story is not None:
            text_content = str(getattr(ctl_story, "Text", text_content))

    return {
        "shape_id": shape_id,
        "is_on_path": True,
        "native_text_type":int(text_shape.Text.Type),
        "shape_type": shape_type,
        "text_type": text_type,
        "text_content": text_content,
        "effect_index": effect_idx,
        "text_shape_id": text_id,
        "path_shape_id": path_id,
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


# ---------------------------------------------------------------------------
# Preflight Validation
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Apply Adapters
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Verification Helpers
# ---------------------------------------------------------------------------

def verify_fit_to_path(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.fit_to_path."""
    if before.get("is_on_path") is True and after.get("is_on_path") is True and before == after:
        raise RuntimeError("NO_OP_FAILED: text.fit_to_path produced no state change")

    if not after.get("is_on_path"):
        raise RuntimeError("TOPOLOGY_FAILED: Shape is not on path after text.fit_to_path")

    # Verify text content preservation
    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during fit_to_path: "
            f"before={before_text!r}, after={after_text!r}"
        )

    norm_op = _normalize_op(op) if op is not None else {}
    expected_path_id = norm_op.get("path_shape_id", norm_op.get("path_target"))
    if expected_path_id:
        if str(after["path_shape_id"]) != str(expected_path_id):
            raise RuntimeError(
                f"TOPOLOGY_FAILED: Path shape ID mismatch: expected {expected_path_id}, got {after.get('path_shape_id')}"
            )

    # Verify requested options
    for opt_name in ("orientation", "placement", "quadrant", "vert_placement"):
        expected_val = norm_op.get(opt_name)
        if expected_val is not None and after.get(opt_name) != expected_val:
            raise RuntimeError(
                f"OPTION_MISMATCH: {opt_name} mismatch: expected {expected_val!r}, got {after.get(opt_name)!r}"
            )

    if "place_on_other_side" in norm_op and norm_op["place_on_other_side"] is not None:
        exp_side = bool(norm_op["place_on_other_side"])
        if after.get("place_on_other_side") != exp_side:
            raise RuntimeError(
                f"OPTION_MISMATCH: place_on_other_side mismatch: expected {exp_side}, got {after.get('place_on_other_side')}"
            )

    exp_dist = norm_op.get("distance_from_path_mm", norm_op.get("distance_from_path"))
    if exp_dist is not None:
        if after.get("distance_from_path_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: distance_from_path_mm requested but missing in after state")
        if not math.isclose(after["distance_from_path_mm"], float(exp_dist), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: distance_from_path_mm mismatch: expected {exp_dist}, got {after.get('distance_from_path_mm')}"
            )

    exp_off = norm_op.get("offset_mm", norm_op.get("offset"))
    if exp_off is not None:
        if after.get("offset_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: offset_mm requested but missing in after state")
        if not math.isclose(after["offset_mm"], float(exp_off), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: offset_mm mismatch: expected {exp_off}, got {after.get('offset_mm')}"
            )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id"),
        "path_shape_id": after.get("path_shape_id"),
        "text_preserved": True,
    }


def verify_path_options(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.path_options."""
    if before == after:
        raise RuntimeError("NO_OP_FAILED: text.path_options produced no state change")

    if not after.get("is_on_path"):
        raise RuntimeError("TOPOLOGY_FAILED: Shape is not on path after text.path_options")

    # Verify text preservation
    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during path_options: "
            f"before={before_text!r}, after={after_text!r}"
        )

    norm_op = _normalize_op(op) if op is not None else {}
    for opt_name in ("orientation", "placement", "quadrant", "vert_placement"):
        expected_val = norm_op.get(opt_name)
        if expected_val is not None and after.get(opt_name) != expected_val:
            raise RuntimeError(
                f"OPTION_MISMATCH: {opt_name} mismatch: expected {expected_val!r}, got {after.get(opt_name)!r}"
            )

    if "place_on_other_side" in norm_op and norm_op["place_on_other_side"] is not None:
        exp_side = bool(norm_op["place_on_other_side"])
        if after.get("place_on_other_side") != exp_side:
            raise RuntimeError(
                f"OPTION_MISMATCH: place_on_other_side mismatch: expected {exp_side}, got {after.get('place_on_other_side')}"
            )

    exp_dist = norm_op.get("distance_from_path_mm", norm_op.get("distance_from_path"))
    if exp_dist is not None:
        if after.get("distance_from_path_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: distance_from_path_mm requested but missing in after state")
        if not math.isclose(after["distance_from_path_mm"], float(exp_dist), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: distance_from_path_mm mismatch: expected {exp_dist}, got {after.get('distance_from_path_mm')}"
            )

    exp_off = norm_op.get("offset_mm", norm_op.get("offset"))
    if exp_off is not None:
        if after.get("offset_mm") is None:
            raise RuntimeError("OPTION_MISMATCH: offset_mm requested but missing in after state")
        if not math.isclose(after["offset_mm"], float(exp_off), abs_tol=1e-3):
            raise RuntimeError(
                f"OPTION_MISMATCH: offset_mm mismatch: expected {exp_off}, got {after.get('offset_mm')}"
            )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id"),
        "path_shape_id": after.get("path_shape_id"),
        "text_preserved": True,
    }


def verify_detach_from_path(
    before: dict[str, Any],
    after: dict[str, Any],
    op: Any = None,
) -> dict[str, Any]:
    """Verify before/after readback states after text.detach_from_path."""
    if after.get("is_on_path") is True:
        raise RuntimeError("TOPOLOGY_FAILED: Shape is still on path after detach_from_path")

    before_text = before.get("text_content", "")
    after_text = after.get("text_content", "")
    if before_text != after_text:
        raise RuntimeError(
            f"TEXT_PRESERVATION_FAILED: Text content lost during detach: "
            f"before={before_text!r}, after={after_text!r}"
        )

    return {
        "verified": True,
        "text_shape_id": after.get("text_shape_id", before.get("text_shape_id")),
        "detached": True,
        "text_preserved": True,
    }


def verify_text_path_patch(old,new,old_path,new_path,op,receipt):
    """Bind local intent to both participants in the complete transaction snapshot."""
    from copy import deepcopy
    import re
    sid=old['shape_id'];pid=old_path['shape_id'];name=op['op']
    if set(receipt.get('text_path_participant_ids',[]))!={sid,pid}:
        raise RuntimeError('PRESERVATION_FAILED: unexpected text-path participant')
    def state(shape):
        effects=shape.get('effects',[])
        if not effects:return {'is_on_path':False,'text_content':shape['text'],'native_text_type':shape['text_native_type']}
        if len(effects)!=1 or effects[0].get('native_type')!=3 or not effects[0].get('modeled'):
            raise RuntimeError('READBACK_FAILED: expected one fully modeled text-path effect')
        value=effects[0]['text_path']
        if value['text_shape_id']!=sid or value['path_shape_id']!=pid or value['shape_id']!=sid or value['text_content']!=shape['text']:
            raise RuntimeError('READBACK_FAILED: text-path relationship differs from the native objects')
        return value
    before=state(old);after=state(new)
    if old['text']!=new['text'] or old.get('text_flow') or new.get('text_flow'):
        raise RuntimeError('TEXT_PRESERVATION_FAILED: path edit changed artistic text or its type')
    expected_type=0 if name=='text.detach_from_path' else 2
    if new.get('text_native_type')!=expected_type or receipt.get('native_text_type')!=expected_type:
        raise RuntimeError('READBACK_FAILED: fitted or detached native text type differs')
    from core.text_flow import rich_text_difference
    rich_difference=rich_text_difference(old['text_runs'],new['text_runs'])
    if rich_difference is not None:
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: path edit changed actual glyph formatting: '+str(rich_difference))
    for shape,fitted in ((old_path,before['is_on_path']),(new_path,after['is_on_path'])):
        effects=shape.get('effects',[])
        expected=[{'index':1,'native_type':3,'text_shape_id':sid,'path_shape_id':pid}]
        if fitted:
            if len(effects)!=1 or effects[0].get('native_type')!=4 or not effects[0].get('modeled') or effects[0].get('text_path_controls')!=expected:
                raise RuntimeError('READBACK_FAILED: controlling path has unexpected labels or effects')
        elif effects:raise RuntimeError('PRESERVATION_FAILED: free path has unexpected effects')
    if name=='text.fit_to_path':verify_fit_to_path(before,after,{**op,'path_shape_id':pid})
    elif name=='text.path_options':
        verify_path_options(before,after,op)
        protected=deepcopy(before)
        fields={'orientation':('orientation','orientation_native'),'placement':('placement','placement_native'),
            'quadrant':('quadrant','quadrant_native'),'vert_placement':('vert_placement','vert_placement_native'),
            'distance_from_path_mm':('distance_from_path_mm','vert_placement','vert_placement_native'),
            'offset_mm':('offset_mm',),'place_on_other_side':('place_on_other_side',)}
        for argument,keys in fields.items():
            if argument in op:
                for key in keys:protected[key]=after[key]
        if protected!=after:raise RuntimeError('PRESERVATION_FAILED: an unrequested path option changed')
    else:
        if not before['is_on_path']:raise RuntimeError('READBACK_FAILED: detached source was not fitted')
        verify_detach_from_path(before,after,op)
    for shape,value in ((old,before),(new,after)):
        key='text_path_before' if shape is old else 'text_path_after'
        for field in ('is_on_path','text_content','native_text_type'):
            if receipt[key].get(field)!=value.get(field):
                raise RuntimeError('READBACK_FAILED: path receipt differs from the final snapshot')
    old_frame=old.get('native_styles',{}).get('frame',{})
    new_frame=new.get('native_styles',{}).get('frame',{})
    wanted=deepcopy(old_frame)
    # v21 materializes an artistic text's inactive auto column width during
    # fitting. All other frame parameters and every glyph style stay exact.
    if name=='text.fit_to_path' and old_frame.get('columns')=='auto,0':
        column=new_frame.get('columns','')
        if not re.fullmatch(r'[1-9][0-9]*,0',column):
            raise RuntimeError('READBACK_FAILED: invalid materialized artistic text column')
        wanted['columns']=column
    if wanted!=new_frame:raise RuntimeError('PRESERVATION_FAILED: path edit changed protected text frame style')
