"""Focused unit and behavioral tests for native text-to-path operations in CorelDRAW v21.

Covers:
1. Pydantic operation models and validation:
   - text.fit_to_path (FitTextToPath)
   - text.path_options (TextPathOptions)
   - text.detach_from_path (DetachTextFromPath)
2. Preflight validation helpers:
   - Rejection of locked shapes and non-editable layers
   - Rejection of non-text or paragraph text shapes (artistic text only)
   - Rejection of self-fitting and already-fitted text shapes
   - Rejection of invalid enums and nonfinite coordinates
   - Rejection of shapes without TextOnPath effect for options/detach
3. Pure readback state inspection:
   - Non-fitted text returns is_on_path=False
   - Fitted text returns full relationship and all public native fields
   - mm scaling via geo.factor
   - Visible errors on unknown native enumerations or broken effect state
4. Apply adapters and verifiers:
   - apply_fit_to_path invokes native Text.FitToPath and sets options
   - verify_fit_to_path verifies state transition and text preservation
   - apply_path_options updates properties
   - verify_path_options detects no-op and validates updated options
   - apply_detach_from_path executes Separate() or Clear()
   - verify_detach_from_path confirms detachment and text preservation
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

# Ensure server directory is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
server_dir = str(PROJECT_ROOT / "server")
if server_dir not in sys.path:
    sys.path.insert(0, server_dir)

from core.text_path import (
    CDR_ARTISTIC_TEXT,
    CDR_PARAGRAPH_TEXT,
    CDR_TEXT_ON_PATH,
    CDR_TEXT_SHAPE,
    ORIENTATION_TO_NATIVE,
    NATIVE_TO_ORIENTATION,
    PLACEMENT_TO_NATIVE,
    NATIVE_TO_PLACEMENT,
    QUADRANT_TO_NATIVE,
    NATIVE_TO_QUADRANT,
    VERT_PLACEMENT_TO_NATIVE,
    NATIVE_TO_VERT_PLACEMENT,
    FitTextToPath,
    TextPathOptions,
    DetachTextFromPath,
    TEXT_PATH_OPERATIONS,
    TEXT_PATH_OP_NAMES,
    read_text_path_state,
    preflight_fit_to_path,
    preflight_path_options,
    preflight_detach_from_path,
    apply_fit_to_path,
    apply_path_options,
    apply_detach_from_path,
    verify_fit_to_path,
    verify_path_options,
    verify_detach_from_path,
    find_text_on_path_effect,
)


# ---------------------------------------------------------------------------
# Mock CorelDRAW COM Objects
# ---------------------------------------------------------------------------

class MockLayer:
    def __init__(self, editable: bool = True):
        self.Editable = editable


class MockStory:
    def __init__(self, text: str = ""):
        self.Text = text


class MockEffectTextOnPath:
    def __init__(
        self,
        text_shape: MockShape,
        path_shape: MockShape,
        distance_from_path: float = 0.0,
        offset: float = 0.0,
        orientation: int = 0,
        placement: int = 0,
        quadrant: int = 0,
        vert_placement: int = 1,
        place_on_other_side: bool = False,
    ):
        self.Text = text_shape
        self.Path = path_shape
        self.DistanceFromPath = float(distance_from_path)
        self.Offset = float(offset)
        self.Orientation = int(orientation)
        self.Placement = int(placement)
        self.Quadrant = int(quadrant)
        self.VertPlacement = int(vert_placement)
        self.PlaceOnOtherSide = bool(place_on_other_side)


class MockEffect:
    def __init__(self, effect_type: int = CDR_TEXT_ON_PATH, text_on_path: MockEffectTextOnPath | None = None, parent_shape: MockShape | None = None):
        self.Type = effect_type
        self.TextOnPath = text_on_path
        self._parent_shape = parent_shape
        self._cleared = False
        self._separated = False

    def Clear(self):
        self._cleared = True

    def Separate(self):
        raise RuntimeError('Native v21 TextOnPath effect does not support Separate')


class MockEffectsCollection:
    def __init__(self, effects: list[MockEffect] | None = None):
        self._effects = list(effects or [])

    @property
    def Count(self) -> int:
        return len(self._effects)

    def Item(self, index: int) -> MockEffect:
        if 1 <= index <= len(self._effects):
            return self._effects[index - 1]
        raise IndexError(f"Effects item {index} out of range 1..{len(self._effects)}")

    def __call__(self, index: int) -> MockEffect:
        return self.Item(index)

    def add(self, effect: MockEffect):
        self._effects.append(effect)

    def remove(self, effect: MockEffect):
        if effect in self._effects:
            self._effects.remove(effect)


class MockText:
    def __init__(self, text: str = "Hello Path", text_type: int = CDR_ARTISTIC_TEXT, parent_shape: MockShape | None = None):
        self.Type = text_type
        self.IsArtisticText = (text_type == CDR_ARTISTIC_TEXT)
        self.Story = MockStory(text)
        self._parent_shape = parent_shape

    def FitToPath(self, path_shape: MockShape) -> MockEffect:
        top = MockEffectTextOnPath(
            text_shape=self._parent_shape,
            path_shape=path_shape,
            distance_from_path=0.0,
            offset=0.0,
            orientation=0,
            placement=0,
            quadrant=0,
            vert_placement=1,
            place_on_other_side=False,
        )
        eff = MockEffect(
            effect_type=CDR_TEXT_ON_PATH,
            text_on_path=top,
            parent_shape=self._parent_shape,
        )
        if self._parent_shape is not None:
            self._parent_shape.Effects.add(eff)
        self.Type=2
        return eff


class MockShape:
    def __init__(
        self,
        static_id: str | int = 1,
        shape_type: int = CDR_TEXT_SHAPE,
        locked: bool = False,
        layer_editable: bool = True,
        text: str | None = None,
        is_artistic: bool = True,
    ):
        self.StaticID = str(static_id)
        self.Name = f"Shape_{static_id}"
        self.Type = shape_type
        self.Locked = locked
        self.Layer = MockLayer(editable=layer_editable)
        self.Effects = MockEffectsCollection()

        if shape_type == CDR_TEXT_SHAPE:
            t_type = CDR_ARTISTIC_TEXT if is_artistic else CDR_PARAGRAPH_TEXT
            self.Text = MockText(text or "Sample Text", text_type=t_type, parent_shape=self)
        else:
            self.Text = None


class MockGeometry:
    def __init__(self, factor: float = 1.0):
        self.factor = factor


class MockBreakDocument:
    def __init__(self):
        self.SelectionRange=['protected']
        self.Application=self
    def ClearSelection(self):self.SelectionRange=[]
    def CreateShapeRange(self):
        doc=self
        class Range:
            def __init__(self):self.items=[]
            def Add(self,shape):self.items.append(shape)
            def CreateSelection(self):doc.SelectionRange=self.items[:]
            def BreakApartEx(self):
                text=next(s for s in self.items if s.Type==CDR_TEXT_SHAPE)
                path=next(s for s in self.items if s.Type!=CDR_TEXT_SHAPE)
                effect=text.Effects.Item(1)
                assert effect.TextOnPath.Path is path
                text.Effects.remove(effect);text.Text.Type=0
        return Range()


# ---------------------------------------------------------------------------
# 1. Pydantic Operation Model Tests
# ---------------------------------------------------------------------------

def test_fit_to_path_model_valid():
    op = FitTextToPath(shape_id="101", path_shape_id="202")
    assert op.op == "text.fit_to_path"
    assert op.shape_id == "101"
    assert op.path_shape_id == "202"
    assert op.orientation is None


def test_fit_to_path_model_target_alias():
    op = FitTextToPath(target="text_target", path_target="path_target")
    assert op.target == "text_target"
    assert op.path_target == "path_target"


def test_fit_to_path_model_with_options_and_aliases():
    op = FitTextToPath(
        shape_id="101",
        path_shape_id="202",
        orientation="rotate",
        placement="center",
        quadrant="top",
        vert_placement="baseline",
        distance_from_path=5.5,
        offset=12.0,
        place_on_other_side=True,
    )
    assert op.orientation == "rotate"
    assert op.placement == "center"
    assert op.quadrant == "top"
    assert op.vert_placement == "baseline"
    assert op.distance_from_path_mm == 5.5
    assert op.offset_mm == 12.0
    assert op.place_on_other_side is True


def test_fit_to_path_model_rejects_missing_targets():
    with pytest.raises(ValidationError):
        # Missing text target
        FitTextToPath(path_shape_id="202")

    with pytest.raises(ValidationError):
        # Missing path target
        FitTextToPath(shape_id="101")


def test_fit_to_path_model_rejects_invalid_enums():
    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", orientation="invalid_orient")

    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", placement="diagonal")

    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", quadrant="northeast")

    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", vert_placement="skyline")


def test_fit_to_path_model_rejects_extra_fields():
    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", unexpected_arg=123)


def test_fit_to_path_model_rejects_nonfinite():
    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", distance_from_path_mm=float("nan"))
    with pytest.raises(ValidationError):
        FitTextToPath(shape_id="101", path_shape_id="202", offset_mm=float("inf"))


def test_path_options_model_valid():
    op = TextPathOptions(shape_id="101", orientation="upright", distance_from_path_mm=2.0)
    assert op.op == "text.path_options"
    assert op.orientation == "upright"
    assert op.distance_from_path_mm == 2.0


def test_path_options_model_rejects_empty():
    with pytest.raises(ValidationError, match="at least one property"):
        TextPathOptions(shape_id="101")


def test_detach_from_path_model_valid():
    op1 = DetachTextFromPath(shape_id="101")
    assert op1.op == "text.detach_from_path"
    assert op1.method == "separate"

    with pytest.raises(ValidationError):
        DetachTextFromPath(shape_id="101", method="clear")


def test_detach_from_path_model_rejects_invalid_method():
    with pytest.raises(ValidationError):
        DetachTextFromPath(shape_id="101", method="delete_path")


def test_operation_registries():
    assert "text.fit_to_path" in TEXT_PATH_OP_NAMES
    assert "text.path_options" in TEXT_PATH_OP_NAMES
    assert "text.detach_from_path" in TEXT_PATH_OP_NAMES
    assert len(TEXT_PATH_OPERATIONS) == 3


# ---------------------------------------------------------------------------
# 2. Preflight Validation Tests
# ---------------------------------------------------------------------------

def test_preflight_fit_to_path_success():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Curve Label", is_artistic=True)
    path_shape = MockShape(202, shape_type=1)  # curve
    result = preflight_fit_to_path(text_shape, path_shape)
    assert result["valid"] is True
    assert result["text_shape_id"] == "101"
    assert result["path_shape_id"] == "202"
    assert result["text_content"] == "Curve Label"
    assert result["text_type"] == "artistic"


def test_preflight_fit_to_path_rejects_locked_text_or_path():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, locked=True, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    with pytest.raises(ValueError, match="LOCKED_SHAPE: Text shape 101 is locked"):
        preflight_fit_to_path(text_shape, path_shape)

    text_shape2 = MockShape(101, CDR_TEXT_SHAPE, locked=False, is_artistic=True)
    path_shape2 = MockShape(202, shape_type=1, locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE: Path shape 202 is locked"):
        preflight_fit_to_path(text_shape2, path_shape2)


def test_preflight_fit_to_path_rejects_uneditable_layer():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, layer_editable=False, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    with pytest.raises(ValueError, match="LOCKED_SHAPE: Text shape 101 layer is not editable"):
        preflight_fit_to_path(text_shape, path_shape)

    text_shape2 = MockShape(101, CDR_TEXT_SHAPE, layer_editable=True, is_artistic=True)
    path_shape2 = MockShape(202, shape_type=1, layer_editable=False)
    with pytest.raises(ValueError, match="LOCKED_SHAPE: Path shape 202 layer is not editable"):
        preflight_fit_to_path(text_shape2, path_shape2)


def test_preflight_fit_to_path_rejects_self_fit():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    with pytest.raises(ValueError, match="CYCLE_DETECTED: Text shape 101 cannot fit to itself"):
        preflight_fit_to_path(text_shape, text_shape)


def test_preflight_fit_to_path_rejects_non_text_or_paragraph_text():
    non_text = MockShape(101, shape_type=1)
    path_shape = MockShape(202, shape_type=1)
    with pytest.raises(ValueError, match="NON_TEXT_SHAPE"):
        preflight_fit_to_path(non_text, path_shape)

    para_text = MockShape(102, CDR_TEXT_SHAPE, is_artistic=False)
    with pytest.raises(ValueError, match="ARTISTIC_TEXT_REQUIRED"):
        preflight_fit_to_path(para_text, path_shape)


def test_preflight_fit_to_path_rejects_already_fitted_text():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    text_shape.Text.FitToPath(path_shape)

    path_shape2 = MockShape(203, shape_type=1)
    with pytest.raises(ValueError, match="ALREADY_ON_PATH: Text shape 101 already has a TextOnPath effect"):
        preflight_fit_to_path(text_shape, path_shape2)


def test_preflight_path_options_valid():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    text_shape.Text.FitToPath(path_shape)

    res = preflight_path_options(text_shape, op={"orientation": "vertical_skew"})
    assert res["valid"] is True
    assert res["shape_id"] == "101"
    assert res["effect_index"] == 1


def test_preflight_path_options_rejects_no_effect():
    shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    with pytest.raises(ValueError, match="NO_TEXT_ON_PATH_EFFECT"):
        preflight_path_options(shape, op={"placement": "center"})


def test_preflight_detach_from_path_valid():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    text_shape.Text.FitToPath(path_shape)

    res = preflight_detach_from_path(text_shape, op={"method": "separate"})
    assert res["valid"] is True
    assert res["method"] == "separate"
    assert res["text_shape_id"] == "101"
    assert res["path_shape_id"] == "202"


def test_preflight_detach_from_path_rejects_invalid_method():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    text_shape.Text.FitToPath(path_shape)

    with pytest.raises(ValueError, match="INVALID_METHOD"):
        preflight_detach_from_path(text_shape, op={"method": "destroy"})


# ---------------------------------------------------------------------------
# 3. Readback Inspection Tests
# ---------------------------------------------------------------------------

def test_read_text_path_state_not_on_path():
    shape = MockShape(101, CDR_TEXT_SHAPE, text="Standalone Text", is_artistic=True)
    state = read_text_path_state(shape)
    assert state["is_on_path"] is False
    assert state["shape_id"] == "101"
    assert state["text_type"] == "artistic"
    assert state["text_content"] == "Standalone Text"
    assert state["path_shape_id"] is None


def test_read_text_path_state_fitted_with_unit_conversion():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Label", is_artistic=True)
    path_shape = MockShape(202, shape_type=3)
    eff = text_shape.Text.FitToPath(path_shape)
    top = eff.TextOnPath
    top.DistanceFromPath = 5.0
    top.Offset = 10.0
    top.Orientation = ORIENTATION_TO_NATIVE["upright"]
    top.Placement = PLACEMENT_TO_NATIVE["center"]
    top.Quadrant = QUADRANT_TO_NATIVE["bottom"]
    top.VertPlacement = VERT_PLACEMENT_TO_NATIVE["ascender"]
    top.PlaceOnOtherSide = True

    # Test with geo factor 2.0 (e.g. 1 native unit = 2 mm)
    geo = MockGeometry(factor=2.0)
    state = read_text_path_state(text_shape, geo=geo)

    assert state["is_on_path"] is True
    assert state["text_shape_id"] == "101"
    assert state["path_shape_id"] == "202"
    assert state["distance_from_path_mm"] == 10.0  # 5.0 * 2.0
    assert state["offset_mm"] == 20.0             # 10.0 * 2.0
    assert state["orientation"] == "upright"
    assert state["placement"] == "center"
    assert state["quadrant"] is None
    assert state["vert_placement"] == "ascender"
    assert state["place_on_other_side"] is True
    assert state["text_content"] == "Label"


def test_read_text_path_state_fails_visibly_on_corrupt_enums():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    path_shape = MockShape(202, shape_type=3)
    eff = text_shape.Text.FitToPath(path_shape)
    top = eff.TextOnPath

    # Corrupt orientation
    top.Orientation = 999
    with pytest.raises(ValueError, match="UNSUPPORTED_EFFECT_STATE: Unknown native orientation value 999"):
        read_text_path_state(text_shape)

    top.Orientation = 0
    top.Placement = 888
    with pytest.raises(ValueError, match="UNSUPPORTED_EFFECT_STATE: Unknown native placement value 888"):
        read_text_path_state(text_shape)


def test_read_text_path_state_fails_visibly_on_null_text_on_path():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    broken_eff = MockEffect(effect_type=CDR_TEXT_ON_PATH, text_on_path=None, parent_shape=text_shape)
    text_shape.Effects.add(broken_eff)

    with pytest.raises(RuntimeError, match="UNSUPPORTED_EFFECT_STATE"):
        read_text_path_state(text_shape)


# ---------------------------------------------------------------------------
# 4. Apply Adapters and Verifiers Tests
# ---------------------------------------------------------------------------

def test_apply_and_verify_fit_to_path_lifecycle():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Mountain Road", is_artistic=True)
    path_shape = MockShape(202, shape_type=3)
    geo = MockGeometry(factor=1.0)

    before = read_text_path_state(text_shape, geo=geo)
    assert before["is_on_path"] is False

    op = FitTextToPath(
        shape_id="101",
        path_shape_id="202",
        orientation="rotate",
        placement="left",
        distance_from_path_mm=3.0,
        offset_mm=1.5,
        place_on_other_side=False,
    )

    after = apply_fit_to_path(text_shape, path_shape, op=op, geo=geo)
    assert after["is_on_path"] is True
    assert after["distance_from_path_mm"] == 3.0
    assert after["offset_mm"] == 1.5
    assert after["orientation"] == "rotate"
    assert after["placement"] == "left"
    assert after["place_on_other_side"] is False

    # Verify
    receipt = verify_fit_to_path(before, after, op=op)
    assert receipt["verified"] is True
    assert receipt["text_preserved"] is True
    assert receipt["text_shape_id"] == "101"
    assert receipt["path_shape_id"] == "202"


def test_verify_fit_to_path_detects_lost_text():
    before = {"is_on_path": False, "text_content": "Original Text", "shape_id": "101"}
    after = {"is_on_path": True, "text_content": "Mutated Text", "text_shape_id": "101"}
    with pytest.raises(RuntimeError, match="TEXT_PRESERVATION_FAILED"):
        verify_fit_to_path(before, after)


def test_verify_fit_to_path_detects_no_op():
    state = {"is_on_path": True, "text_content": "Static", "shape_id": "101"}
    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_fit_to_path(state, state)


def test_verify_fit_to_path_detects_option_mismatch():
    before = {"is_on_path": False, "text_content": "Text", "shape_id": "101"}
    after = {
        "is_on_path": True,
        "text_content": "Text",
        "text_shape_id": "101",
        "path_shape_id": "202",
        "orientation": "rotate",
    }
    op = {"path_shape_id": "202", "orientation": "upright"}
    with pytest.raises(RuntimeError, match="OPTION_MISMATCH: orientation mismatch"):
        verify_fit_to_path(before, after, op=op)


def test_apply_and_verify_path_options():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Curve Path", is_artistic=True)
    path_shape = MockShape(202, shape_type=3)
    geo = MockGeometry(factor=2.0)

    # Fit text to path first
    apply_fit_to_path(text_shape, path_shape, geo=geo)
    before = read_text_path_state(text_shape, geo=geo)

    # Update options
    op = TextPathOptions(
        shape_id="101",
        orientation="horizontal_skew",
        placement="right",
        distance_from_path_mm=8.0,
        place_on_other_side=True,
    )
    after = apply_path_options(text_shape, op=op, geo=geo)

    assert after["orientation"] == "horizontal_skew"
    assert after["placement"] == "right"
    assert after["distance_from_path_mm"] == 8.0
    assert after["place_on_other_side"] is True

    receipt = verify_path_options(before, after, op=op)
    assert receipt["verified"] is True
    assert receipt["text_preserved"] is True


def test_verify_path_options_detects_no_op():
    state = {
        "is_on_path": True,
        "text_content": "Identical",
        "text_shape_id": "101",
        "orientation": "rotate",
    }
    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_path_options(state, state)


def test_apply_and_verify_detach_from_path_separate():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Detachable", is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    geo = MockGeometry(factor=1.0)

    apply_fit_to_path(text_shape, path_shape, geo=geo)
    before = read_text_path_state(text_shape, geo=geo)
    assert before["is_on_path"] is True

    # Separate
    op = DetachTextFromPath(shape_id="101", method="separate")
    doc=MockBreakDocument()
    res = apply_detach_from_path(text_shape, op=op, geo=geo,doc=doc)
    assert doc.SelectionRange==['protected']
    assert res["detached"] is True
    assert res["method"] == "separate"

    after = read_text_path_state(text_shape, geo=geo)
    assert after["is_on_path"] is False
    assert after["text_content"] == "Detachable"

    receipt = verify_detach_from_path(before, after, op=op)
    assert receipt["verified"] is True
    assert receipt["detached"] is True
    assert receipt["text_preserved"] is True


def test_apply_and_verify_detach_from_path_clear():
    text_shape = MockShape(101, CDR_TEXT_SHAPE, text="Clearable", is_artistic=True)
    path_shape = MockShape(202, shape_type=1)
    geo = MockGeometry(factor=1.0)

    apply_fit_to_path(text_shape, path_shape, geo=geo)
    before = read_text_path_state(text_shape, geo=geo)
    assert before["is_on_path"] is True

    # Real v21 Clear leaves the association, unlike the worker's old mock.
    text_shape.Effects.Item(1).Clear()
    after = read_text_path_state(text_shape, geo=geo)
    assert after["is_on_path"] is True
    assert after["text_content"] == "Clearable"

    with pytest.raises(RuntimeError,match='still on path'):
        verify_detach_from_path(before, after)


def test_preflight_fit_to_path_rejects_none_shapes():
    path_shape = MockShape(202, shape_type=1)
    with pytest.raises(ValueError, match="MISSING_TEXT_SHAPE"):
        preflight_fit_to_path(None, path_shape)

    text_shape = MockShape(101, CDR_TEXT_SHAPE, is_artistic=True)
    with pytest.raises(ValueError, match="MISSING_PATH_SHAPE"):
        preflight_fit_to_path(text_shape, None)


def test_preflight_options_and_detach_reject_none_shape():
    with pytest.raises(ValueError, match="MISSING_SHAPE"):
        preflight_path_options(None, op={"placement": "center"})

    with pytest.raises(ValueError, match="MISSING_SHAPE"):
        preflight_detach_from_path(None, op={"method": "separate"})


def test_verify_fit_to_path_detects_missing_requested_distance():
    before = {"is_on_path": False, "text_content": "Text", "shape_id": "101"}
    after = {
        "is_on_path": True,
        "text_content": "Text",
        "text_shape_id": "101",
        "path_shape_id": "202",
        "distance_from_path_mm": None,
    }
    op = {"path_shape_id": "202", "distance_from_path_mm": 5.0}
    with pytest.raises(RuntimeError, match="OPTION_MISMATCH: distance_from_path_mm requested but missing"):
        verify_fit_to_path(before, after, op=op)


def test_verify_path_options_detects_missing_requested_offset():
    before = {
        "is_on_path": True,
        "text_content": "Text",
        "text_shape_id": "101",
        "offset_mm": 1.0,
    }
    after = {
        "is_on_path": True,
        "text_content": "Text",
        "text_shape_id": "101",
        "offset_mm": None,
    }
    op = {"offset_mm": 10.0}
    with pytest.raises(RuntimeError, match="OPTION_MISMATCH: offset_mm requested but missing"):
        verify_path_options(before, after, op=op)


def test_verify_detach_from_path_detects_still_on_path():
    before = {"is_on_path": True, "text_content": "Text", "text_shape_id": "101"}
    after = {"is_on_path": True, "text_content": "Text", "text_shape_id": "101"}
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED: Shape is still on path"):
        verify_detach_from_path(before, after)


def test_text_cannot_be_a_path_and_no_native_fit_is_issued():
    text=MockShape(101,CDR_TEXT_SHAPE,text='Editable',is_artistic=True)
    other=MockShape(202,CDR_TEXT_SHAPE,text='Another text',is_artistic=True)
    with pytest.raises(ValueError,match='VECTOR_PATH_REQUIRED'):
        apply_fit_to_path(text,other)
    assert text.Effects.Count==0


def test_broken_effect_enumeration_is_not_reported_as_no_effect():
    text=MockShape(101,CDR_TEXT_SHAPE,text='Editable',is_artistic=True)
    class Broken:
        @property
        def Count(self):raise RuntimeError('native enumeration failure')
    text.Effects=Broken()
    with pytest.raises(RuntimeError,match='native enumeration failure'):
        read_text_path_state(text)


def test_native_nonfinite_distance_and_missing_controller_fail_visibly():
    text=MockShape(101,CDR_TEXT_SHAPE,text='Editable',is_artistic=True)
    path=MockShape(202,1);effect=text.Text.FitToPath(path)
    effect.TextOnPath.DistanceFromPath=float('nan')
    with pytest.raises(RuntimeError,match='nonfinite'):
        read_text_path_state(text)
    effect.TextOnPath.DistanceFromPath=0;effect.TextOnPath.Path=None
    with pytest.raises(RuntimeError,match='controlling'):
        read_text_path_state(text)


def test_invalid_units_and_missing_requested_path_are_never_defaulted():
    text=MockShape(101,CDR_TEXT_SHAPE,text='Editable',is_artistic=True)
    path=MockShape(202,1);text.Text.FitToPath(path)
    with pytest.raises(ValueError,match='UNITS_INVALID'):
        read_text_path_state(text,geo=MockGeometry(factor=0))
    before={'is_on_path':False,'text_content':'Editable'}
    after={'is_on_path':True,'text_content':'Editable','path_shape_id':None}
    with pytest.raises(RuntimeError,match='Path shape ID mismatch'):
        verify_fit_to_path(before,after,{'path_shape_id':'202'})


def test_open_path_has_no_quadrant_and_quadrant_write_is_rejected_before_fit():
    from types import SimpleNamespace
    text=MockShape(101,CDR_TEXT_SHAPE,text='Editable',is_artistic=True)
    path=MockShape(202,3);path.DisplayCurve=SimpleNamespace(Closed=False)
    with pytest.raises(ValueError,match='CLOSED_PATH_REQUIRED'):
        apply_fit_to_path(text,path,{'quadrant':'top'})
    assert text.Effects.Count==0
    text.Text.FitToPath(path)
    state=read_text_path_state(text)
    assert state['quadrant'] is None and state['quadrant_native'] is None
    with pytest.raises(ValueError,match='CLOSED_PATH_REQUIRED'):
        apply_path_options(text,{'quadrant':'top'})


def test_closed_path_has_quadrant_and_never_reads_unavailable_placement():
    class ClosedTop(MockEffectTextOnPath):
        @property
        def Placement(self):raise AssertionError('Native v21 Placement getter is unavailable on closed paths')
        @Placement.setter
        def Placement(self,value):self._unused_placement=value
    text=MockShape(101,CDR_TEXT_SHAPE,text='Closed label',is_artistic=True)
    path=MockShape(202,shape_type=2)
    with pytest.raises(ValueError,match='OPEN_PATH_REQUIRED'):
        preflight_fit_to_path(text,path,{'placement':'center'})
    assert text.Effects.Count==0
    effect=text.Text.FitToPath(path);effect.TextOnPath=ClosedTop(text,path,quadrant=QUADRANT_TO_NATIVE['bottom'])
    state=read_text_path_state(text)
    assert state['placement'] is None and state['placement_native'] is None
    assert state['quadrant']=='bottom'
    with pytest.raises(ValueError,match='OPEN_PATH_REQUIRED'):
        preflight_path_options(text,{'placement':'left'})
    assert text.Effects.Count==1
    assert read_text_path_state(text)==state


if __name__ == "__main__":
    # Direct standalone runner for this test module
    all_tests = [name for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    passed = 0
    failed = []
    print(f"Running {len(all_tests)} tests in test_text_path.py...")
    for name in sorted(all_tests):
        fn = globals()[name]
        try:
            fn()
            passed += 1
            print(f"  [PASS] {name}")
        except Exception as e:
            failed.append((name, e))
            print(f"  [FAIL] {name}: {e}")
    print(f"\nResult: {passed}/{len(all_tests)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)
    sys.exit(0)
