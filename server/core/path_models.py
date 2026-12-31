"""Enums, units, operation and option models."""
from __future__ import annotations
from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Target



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

def _normalize_distances(values):
    for alias in ("distance_from_path", "offset"):
        key = alias + "_mm"
        raw = values.get(alias) if isinstance(values, dict) else getattr(values, alias)
        if raw is None:
            continue
        canonical = values.get(key) if isinstance(values, dict) else getattr(values, key)
        if canonical is not None and canonical != raw:
            raise ValueError(f"Conflicting {key} and {alias} values")
        if isinstance(values, dict):
            values[key] = raw
        else:
            setattr(values, key, raw)
    return values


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
        _normalize_distances(self)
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
        _normalize_distances(self)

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
