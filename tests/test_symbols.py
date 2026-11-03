"""Synthetic tests for CorelDRAW v21 Symbol adapter (server/core/symbols.py).

Covers:
- Pydantic models (DefineSymbol, CreateSymbolInstance, DetachSymbol, extra fields forbidden, finite coords).
- SYMBOL_OPERATIONS and SYMBOL_OP_NAMES registration exports.
- Strict StaticID resolution and native failure propagation.
- read_symbol_state: None for ordinary shapes without querying Symbol; Type 23 full metadata; no definition StaticID.
- read_symbol_library: 1-based Count/Item, collections whose __iter__ raises, duplicate names detection,
  InstanceCount vs Instances consistency, duplicate instance IDs detection, unused definitions included,
  external link fields, unexposed definition geometry.
- symbol.define preflight & apply: locked shapes/layers, unsupported sources (symbol, grouped, effects,
  clone links, clone masters, dimensions, linked text frames), empty names, duplicate names,
  source_id vs instance_id tracking, description assignment.
- symbol.create_instance preflight & apply: definition lookup, rejection of linked/external/broken definitions,
  finite coordinates, locked layers, geometry placement via PageGeometry without ruler mutation.
- symbol.detach preflight & apply: Type 23 requirement, locked shapes/layers, RevertToShapes ShapeRange
  Count/Item enumeration, separate original_id vs detached_ids.
- Unified preflight_symbol and apply_symbol dispatchers and unknown op handling.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.contract_base import Bounds
from core.coordinates import PageGeometry
from core.symbols import (
    SYMBOL_OPERATIONS,
    SYMBOL_OP_NAMES,
    CreateSymbolInstance,
    DefineSymbol,
    DetachSymbol,
    SymbolCreateInstance,
    SymbolDefine,
    SymbolDetach,
    _editable,
    _get_shape_id,
    _optional,
    apply_create_symbol_instance,
    apply_define_symbol,
    apply_detach_symbol,
    apply_symbol,
    preflight_create_symbol_instance,
    preflight_define_symbol,
    preflight_detach_symbol,
    preflight_symbol,
    read_symbol_library,
    read_symbol_state,
)


# ==============================================================================
# Synthetic Mocks
# ==============================================================================

class MockCollection:
    """Realistic 1-based collection matching CorelDRAW collections.

    Can optionally raise on __iter__ to simulate SymbolDefinitions _NewEnum failure on v21.
    """
    def __init__(self, items: list[Any] | None = None, raise_on_iter: bool = False):
        self._items = list(items or [])
        self._raise_on_iter = raise_on_iter

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if 1 <= index <= len(self._items):
            return self._items[index - 1]
        raise IndexError(f"Index {index} out of range (1..{len(self._items)})")

    def __call__(self, index: int) -> Any:
        return self.Item(index)

    def __iter__(self):
        if self._raise_on_iter:
            raise TypeError("This object does not support enumeration (_NewEnum throws on v21)")
        return iter(self._items)

    def append(self, item: Any) -> None:
        self._items.append(item)


class MockLayer:
    def __init__(self, name: str = "Layer 1", editable: bool = True):
        self.Name = name
        self.Editable = editable
        self.created_symbols: list[Any] = []

    def CreateSymbol(self, x: float, y: float, symbol_name: str, library: Any = 0) -> Any:
        inst = MockSymbolShape(
            static_id=999,
            name=f"{symbol_name}-instance",
            defn_name=symbol_name,
            layer=self,
            x=x,
            y=y,
        )
        self.created_symbols.append(inst)
        return inst


class MockSymbolDefinition:
    def __init__(
        self,
        name: str,
        description: str = "",
        linked: bool = False,
        nested: bool = False,
        has_links: bool = False,
        editable: bool = True,
        instance_count: int = 0,
        instances: list[Any] | None = None,
        defn_type: int = 1,
        link_library_path: str = "",
        is_link_broken: bool = False,
        is_link_updated: bool = False,
        nested_symbols: list[Any] | None = None,
    ):
        self.Name = name
        self.Description = description
        self.Linked = linked
        self.Nested = nested
        self.HasLinks = has_links
        self.Editable = editable
        self.InstanceCount = instance_count
        self.Instances = MockCollection(instances or [])
        self.Type = defn_type
        self.LinkLibraryPath = link_library_path
        self.IsLinkBroken = is_link_broken
        self.IsLinkUpdated = is_link_updated
        self.NestedSymbols = MockCollection(nested_symbols or [])


class MockSymbolProperty:
    def __init__(self, definition: MockSymbolDefinition, revert_result: Any = None):
        self.Definition = definition
        self._revert_result = revert_result

    def RevertToShapes(self) -> Any:
        if self._revert_result is not None:
            return self._revert_result
        # Default to a shape range with 2 detached shapes
        s1 = MockOrdinaryShape(static_id=101, name="part-1")
        s2 = MockOrdinaryShape(static_id=102, name="part-2")
        return MockCollection([s1, s2])


class MockSymbolShape:
    """Shape of Type 23 representing a Symbol instance."""
    def __init__(
        self,
        static_id: int = 50,
        name: str = "symbol-inst-1",
        defn_name: str = "TestSymbol",
        layer: MockLayer | None = None,
        x: float = 10.0,
        y: float = 20.0,
        width: float = 15.0,
        height: float = 12.0,
        locked: bool = False,
        revert_result: Any = None,
    ):
        self.StaticID = static_id
        self.Name = name
        self.Type = 23
        self.Layer = layer or MockLayer()
        self.Locked = locked
        self.LeftX = x
        self.BottomY = y
        self.PositionX = x
        self.PositionY = y
        self.SizeWidth = width
        self.SizeHeight = height
        self._definition = MockSymbolDefinition(defn_name, instance_count=1)
        self.Symbol = MockSymbolProperty(self._definition, revert_result=revert_result)
        self.position_calls: list[tuple[float, float]] = []

    def SetPosition(self, left: float, bottom: float) -> None:
        self.LeftX = left
        self.BottomY = bottom
        self.position_calls.append((left, bottom))

    def SetPositionEx(self, point_type: int, left: float, bottom: float) -> None:
        self.LeftX = left
        self.BottomY = bottom
        self.position_calls.append((left, bottom))


class MockOrdinaryShape:
    """Ordinary shape (e.g. Type 1 rectangle, Type 7 group)."""
    def __init__(
        self,
        static_id: int = 10,
        name: str = "rect-1",
        shape_type: int = 1,
        layer: MockLayer | None = None,
        locked: bool = False,
        parent_group: Any = None,
        effects: list[Any] | None = None,
        clone_link: Any = None,
        clones: list[Any] | None = None,
        dimension: Any = None,
        text: Any = None,
    ):
        self.StaticID = static_id
        self.Name = name
        self.Type = shape_type
        self.Layer = layer or MockLayer()
        self.Locked = locked
        self.ParentGroup = parent_group
        self.Effects = MockCollection(effects or [])
        self.CloneLink = clone_link
        self.Clones = MockCollection(clones or [])
        self.Dimension = dimension
        self.Text = text
        self.converted_to_symbol: str | None = None
        self.return_instance_on_convert: Any = None

    @property
    def Symbol(self):
        # Should NOT be queried for ordinary shapes!
        raise AssertionError("Symbol property should not be accessed on ordinary non-symbol shape (Type != 23)")

    def ConvertToSymbol(self, name: str) -> Any:
        self.converted_to_symbol = name
        if self.return_instance_on_convert is not None:
            return self.return_instance_on_convert
        # Default returns a new symbol shape
        return MockSymbolShape(static_id=self.StaticID, name=f"{name}-instance", defn_name=name)


class MockSymbolLibrary:
    def __init__(self, definitions: list[MockSymbolDefinition] | None = None, raise_on_iter: bool = False):
        self.Symbols = MockCollection(definitions or [], raise_on_iter=raise_on_iter)


class MockPage:
    def __init__(self, index: int = 1, left: float = 0.0, top: float = 297.0, width: float = 210.0, height: float = 297.0):
        self.Index = index
        self.LeftX = left
        self.TopY = top
        self.SizeWidth = width
        self.SizeHeight = height
        self.ActiveLayer = MockLayer()
        self.Layers = MockCollection([self.ActiveLayer])


class MockDocument:
    def __init__(self, definitions: list[MockSymbolDefinition] | None = None, raise_on_iter: bool = False):
        self.Unit = 3  # cdrMillimeter
        self.ActivePage = MockPage()
        self.ActiveLayer = self.ActivePage.ActiveLayer
        self.Layers = self.ActivePage.Layers
        self.SymbolLibrary = MockSymbolLibrary(definitions or [], raise_on_iter=raise_on_iter)


class NativeFailureShape:
    """Shape with _oleobj_ to simulate genuine COM native failure propagation."""
    _oleobj_ = object()

    @property
    def StaticID(self):
        raise RuntimeError("COM error 0x80004005: E_FAIL during StaticID read")


# ==============================================================================
# Tests: Models and Exports
# ==============================================================================

def test_model_exports_and_aliases():
    assert DefineSymbol in SYMBOL_OPERATIONS
    assert CreateSymbolInstance in SYMBOL_OPERATIONS
    assert DetachSymbol in SYMBOL_OPERATIONS
    assert SYMBOL_OP_NAMES == frozenset({"symbol.define", "symbol.create_instance", "symbol.detach"})
    assert SymbolDefine is DefineSymbol
    assert SymbolCreateInstance is CreateSymbolInstance
    assert SymbolDetach is DetachSymbol


def test_define_symbol_model_validation():
    # Valid with shape_id
    op1 = DefineSymbol(shape_id="42", definition_name="WellMarker")
    assert op1.op == "symbol.define"
    assert op1.definition_name == "WellMarker"
    assert op1.description == ""

    # Valid with target
    op2 = DefineSymbol(target="42", definition_name="FaultMarker", description="Geological marker")
    assert op2.target == "42"
    assert op2.description == "Geological marker"

    # Missing both shape_id and target -> ValidationError
    with pytest.raises(ValidationError):
        DefineSymbol(definition_name="WellMarker")

    # Empty definition_name -> ValidationError
    with pytest.raises(ValidationError):
        DefineSymbol(shape_id="42", definition_name="")

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        DefineSymbol(shape_id="42", definition_name="WellMarker", extra_key="unexpected")


def test_create_symbol_instance_model_validation():
    op = CreateSymbolInstance(definition_name="WellMarker", x_mm=50.0, y_mm=75.5, name="well-1", layer="Wells")
    assert op.op == "symbol.create_instance"
    assert op.x_mm == 50.0
    assert op.y_mm == 75.5
    assert op.name == "well-1"
    assert op.layer == "Wells"

    # Empty definition name rejected
    with pytest.raises(ValidationError):
        CreateSymbolInstance(definition_name="", x_mm=0, y_mm=0)

    # Non-finite coordinates rejected
    with pytest.raises(ValidationError):
        CreateSymbolInstance(definition_name="WellMarker", x_mm=float("inf"), y_mm=10.0)
    with pytest.raises(ValidationError):
        CreateSymbolInstance(definition_name="WellMarker", x_mm=10.0, y_mm=float("nan"))

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        CreateSymbolInstance(definition_name="WellMarker", x_mm=0, y_mm=0, rogue_attr=123)


def test_detach_symbol_model_validation():
    op = DetachSymbol(shape_id="101")
    assert op.op == "symbol.detach"
    assert op.shape_id == "101"

    # Missing target/shape_id
    with pytest.raises(ValidationError):
        DetachSymbol()

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        DetachSymbol(shape_id="101", extra=False)


# ==============================================================================
# Tests: Strict StaticID and Failure Propagation
# ==============================================================================

def test_get_shape_id_strictness():
    s = MockOrdinaryShape(static_id=456)
    assert _get_shape_id(s) == "456"

    # Missing shape
    with pytest.raises(RuntimeError, match="missing shape"):
        _get_shape_id(None)

    # Empty or whitespace StaticID
    s_empty = MockOrdinaryShape(static_id="")
    with pytest.raises(RuntimeError, match="missing StaticID"):
        _get_shape_id(s_empty)

    s_none = MockOrdinaryShape(static_id=None)
    with pytest.raises(RuntimeError, match="missing StaticID"):
        _get_shape_id(s_none)

    # Genuine native failure on COM object propagates
    native_bad = NativeFailureShape()
    with pytest.raises(RuntimeError, match="COM error 0x80004005"):
        _get_shape_id(native_bad)


def test_optional_with_oleobj():
    class NativeShapeWithOle:
        _oleobj_ = object()
        @property
        def MissingProperty(self):
            raise AttributeError("COM method not found")

    # For native objects with _oleobj_, AttributeError must re-raise
    with pytest.raises(AttributeError):
        _optional(NativeShapeWithOle(), "MissingProperty")

    # For pure mock objects without _oleobj_, returns None
    assert _optional(MockOrdinaryShape(), "NonExistentProperty") is None


# ==============================================================================
# Tests: read_symbol_state
# ==============================================================================

def test_read_symbol_state_ordinary_shape_does_not_query_symbol():
    # An ordinary shape (e.g. Type 1 rectangle)
    shape = MockOrdinaryShape(static_id=12, shape_type=1)
    # MockOrdinaryShape.Symbol raises AssertionError if accessed!
    state = read_symbol_state(shape)
    assert state is None


def test_read_symbol_state_type23_metadata():
    shape = MockSymbolShape(
        static_id=88,
        name="instance-88",
        defn_name="SampleMarker",
        x=25.0,
        y=40.0,
    )
    defn = shape.Symbol.Definition
    defn.Description = "A tested symbol"
    defn.InstanceCount = 3
    defn.Type = 1

    state = read_symbol_state(shape)
    assert state is not None
    assert state["shape_id"] == "88"
    assert state["is_symbol"] is True
    assert state["type"] == 23
    assert state["name"] == "instance-88"
    assert state["definition_name"] == "SampleMarker"
    assert state["description"] == "A tested symbol"
    assert state["instance_count"] == 3

    # Verified definition metadata
    d = state["definition"]
    assert d["name"] == "SampleMarker"
    assert d["description"] == "A tested symbol"
    assert d["linked"] is False
    assert d["nested"] is False
    assert d["has_links"] is False
    assert d["editable"] is True
    assert d["instance_count"] == 3
    assert d["type"] == 1
    assert d["link_library_path"] is None
    assert d["is_link_broken"] is None
    assert d["is_link_updated"] is None
    assert d["definition_shapes"] is None
    assert d["definition_geometry"] == "NOT_EXPOSED_BY_TLB"

    # Must NOT invent definition StaticID
    assert "static_id" not in d
    assert "shape_id" not in d


def test_read_symbol_state_linked_and_nested():
    sub_def = MockSymbolDefinition(name="SubDef")
    shape = MockSymbolShape(static_id=90, defn_name="LinkedNested")
    defn = shape.Symbol.Definition
    defn.Linked = True
    defn.HasLinks = True
    defn.LinkLibraryPath = r"C:\Symbols\Geology.csl"
    defn.IsLinkBroken = False
    defn.IsLinkUpdated = True
    defn.Nested = True
    defn.NestedSymbols = MockCollection([sub_def])

    state = read_symbol_state(shape)
    assert state is not None
    d = state["definition"]
    assert d["linked"] is True
    assert d["link_library_path"] == r"C:\Symbols\Geology.csl"
    assert d["is_link_broken"] is False
    assert d["is_link_updated"] is True
    assert d["nested"] is True
    assert d["nested_symbols"] == ["SubDef"]


def test_read_symbol_state_missing_symbol_or_definition_fails():
    bad_shape = MockSymbolShape(static_id=91)
    bad_shape.Symbol = None
    with pytest.raises(RuntimeError, match="missing Symbol interface"):
        read_symbol_state(bad_shape)

    bad_defn_shape = MockSymbolShape(static_id=92)
    bad_defn_shape.Symbol.Definition = None
    with pytest.raises(RuntimeError, match="missing Definition"):
        read_symbol_state(bad_defn_shape)


# ==============================================================================
# Tests: read_symbol_library
# ==============================================================================

def test_read_symbol_library_iteration_uses_count_and_item():
    # Simulate v21 where __iter__ on SymbolDefinitions throws!
    d1 = MockSymbolDefinition("SymbolA", description="First")
    d2 = MockSymbolDefinition("SymbolB", description="Second", instance_count=0)  # Unused definition
    doc = MockDocument([d1, d2], raise_on_iter=True)

    # read_symbol_library should succeed without invoking __iter__
    lib_defs = read_symbol_library(doc)
    assert len(lib_defs) == 2
    assert lib_defs[0]["name"] == "SymbolA"
    assert lib_defs[0]["description"] == "First"
    assert lib_defs[1]["name"] == "SymbolB"
    assert lib_defs[1]["instance_count"] == 0


def test_read_symbol_library_instances_and_consistency():
    i1 = MockSymbolShape(static_id=201)
    i2 = MockSymbolShape(static_id=202)
    d = MockSymbolDefinition("MultiInst", instance_count=2, instances=[i1, i2])
    doc = MockDocument([d])

    lib_defs = read_symbol_library(doc)
    assert len(lib_defs) == 1
    assert lib_defs[0]["instance_count"] == 2
    assert lib_defs[0]["instance_ids"] == ["201", "202"]

    # Inconsistent count: InstanceCount=3 but instances collection only has 2
    d_bad_count = MockSymbolDefinition("BadCount", instance_count=3, instances=[i1, i2])
    with pytest.raises(RuntimeError, match="does not match instances collection count"):
        read_symbol_library(MockDocument([d_bad_count]))

    # Duplicate instance StaticID
    i_dup = MockSymbolShape(static_id=201)
    d_dup_inst = MockSymbolDefinition("DupInst", instance_count=2, instances=[i1, i_dup])
    with pytest.raises(RuntimeError, match="duplicate instance StaticID"):
        read_symbol_library(MockDocument([d_dup_inst]))


def test_read_symbol_library_duplicate_definition_names():
    d1 = MockSymbolDefinition("RockFault")
    d2 = MockSymbolDefinition("rockfault")  # Duplicate case-insensitive
    doc = MockDocument([d1, d2])

    with pytest.raises(RuntimeError, match="duplicate definition name 'rockfault'"):
        read_symbol_library(doc)


def test_instance_preflight_returns_actual_native_definition_name_for_alias():
    doc = MockDocument([MockSymbolDefinition('CanonicalMarker')])
    result = preflight_create_symbol_instance({'definition_name': ' canonicalmarker ', 'x_mm': 0, 'y_mm': 0}, doc=doc)
    assert result['definition_name'] == 'CanonicalMarker'


def test_read_symbol_library_doc_validation():
    with pytest.raises(ValueError, match="INVALID_DOCUMENT"):
        read_symbol_library(None)

    class EmptyDoc:
        pass
    with pytest.raises(RuntimeError, match="missing doc.SymbolLibrary"):
        read_symbol_library(EmptyDoc())


# ==============================================================================
# Tests: symbol.define (preflight & apply)
# ==============================================================================

def test_preflight_define_symbol_validations():
    # None shape
    with pytest.raises(ValueError, match="INVALID_SHAPE"):
        preflight_define_symbol(None, {"definition_name": "Test"})

    # Locked shape
    locked_shape = MockOrdinaryShape(static_id=1, locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE"):
        preflight_define_symbol(locked_shape, {"definition_name": "Test"})

    # Locked layer
    locked_layer = MockLayer("LockedLayer", editable=False)
    shape_locked_layer = MockOrdinaryShape(static_id=2, layer=locked_layer)
    with pytest.raises(ValueError, match="LOCKED_LAYER"):
        preflight_define_symbol(shape_locked_layer, {"definition_name": "Test"})

    # Already a symbol shape (Type 23)
    sym_shape = MockSymbolShape(static_id=3)
    with pytest.raises(ValueError, match="UNSUPPORTED_SOURCE: Shape is already a symbol"):
        preflight_define_symbol(sym_shape, {"definition_name": "Test"})

    # Inside a group
    grouped_shape = MockOrdinaryShape(static_id=4, parent_group=MockOrdinaryShape(static_id=5))
    with pytest.raises(ValueError, match="UNSUPPORTED_SOURCE: Source shape is inside a group"):
        preflight_define_symbol(grouped_shape, {"definition_name": "Test"})

    # Has effects
    shape_with_effects = MockOrdinaryShape(static_id=6, effects=[object()])
    with pytest.raises(ValueError, match="UNSUPPORTED_SOURCE: Source shape has unsupported effects"):
        preflight_define_symbol(shape_with_effects, {"definition_name": "Test"})

    # Has clone links
    clone_shape = MockOrdinaryShape(static_id=7, clone_link=object())
    with pytest.raises(ValueError, match="INVALID_SOURCE: Source has clone links"):
        preflight_define_symbol(clone_shape, {"definition_name": "Test"})

    # Is clone master
    clone_master = MockOrdinaryShape(static_id=8, clones=[object()])
    with pytest.raises(ValueError, match="INVALID_SOURCE: Source is a clone master"):
        preflight_define_symbol(clone_master, {"definition_name": "Test"})

    # Dimension shape
    dim_shape = MockOrdinaryShape(static_id=9, shape_type=14, dimension=object())
    with pytest.raises(ValueError, match="UNSUPPORTED_SOURCE: Source shape is a dimension"):
        preflight_define_symbol(dim_shape, {"definition_name": "Test"})

    # Text shape with linked frames
    class MockTextFrame:
        NextLinkedFrame = object()
        PreviousLinkedFrame = None
    class MockText:
        Frame = MockTextFrame()
    text_shape = MockOrdinaryShape(static_id=10, shape_type=6, text=MockText())
    with pytest.raises(ValueError, match="UNSUPPORTED_SOURCE: Source shape has linked text frames"):
        preflight_define_symbol(text_shape, {"definition_name": "Test"})

    # Empty definition_name
    valid_shape = MockOrdinaryShape(static_id=11)
    with pytest.raises(ValueError, match="INVALID_DEFINITION_NAME"):
        preflight_define_symbol(valid_shape, {"definition_name": "   "})

    # Duplicate definition name in document
    existing_def = MockSymbolDefinition("ExistingSym")
    doc = MockDocument([existing_def])
    with pytest.raises(ValueError, match="DUPLICATE_DEFINITION_NAME"):
        preflight_define_symbol(valid_shape, {"definition_name": "ExistingSym"}, doc=doc)


def test_apply_define_symbol_same_id():
    source = MockOrdinaryShape(static_id=15, name="my-rect")
    doc = MockDocument()

    op = {"op": "symbol.define", "definition_name": "MyMarker", "description": "Custom marker"}
    inst, meta = apply_define_symbol(source, op, doc=doc)

    assert source.converted_to_symbol == "MyMarker"
    assert meta["op"] == "symbol.define"
    assert meta["source_id"] == "15"
    assert meta["instance_id"] == "15"
    assert meta["definition_name"] == "MyMarker"
    assert meta["description"] == "Custom marker"
    assert meta["replaced_shape"] is False
    assert inst.Symbol.Definition.Description == "Custom marker"


def test_apply_define_symbol_replacement_new_id():
    source = MockOrdinaryShape(static_id=15)
    # Simulate host where ConvertToSymbol replaces the shape and returns an instance with a new StaticID
    new_inst = MockSymbolShape(static_id=77, name="replaced-sym", defn_name="ReplacedMarker")
    source.return_instance_on_convert = new_inst

    op = {"op": "symbol.define", "definition_name": "ReplacedMarker"}
    inst, meta = apply_define_symbol(source, op)

    assert meta["source_id"] == "15"
    assert meta["instance_id"] == "77"
    assert meta["replaced_shape"] is True
    assert inst.StaticID == 77


# ==============================================================================
# Tests: symbol.create_instance (preflight & apply)
# ==============================================================================

def test_preflight_create_symbol_instance_validations():
    # Missing definition name
    with pytest.raises(ValueError, match="INVALID_DEFINITION_NAME"):
        preflight_create_symbol_instance({"definition_name": "", "x_mm": 10, "y_mm": 20})

    # Non-finite coords
    with pytest.raises(ValueError, match="NON_FINITE_COORDINATES"):
        preflight_create_symbol_instance({"definition_name": "A", "x_mm": float("inf"), "y_mm": 20})

    # Definition not found in doc
    doc = MockDocument()
    with pytest.raises(ValueError, match="DEFINITION_NOT_FOUND"):
        preflight_create_symbol_instance({"definition_name": "Absent", "x_mm": 10, "y_mm": 20}, doc=doc)

    # Linked definition rejected
    doc_linked = MockDocument([MockSymbolDefinition("LinkedSym", linked=True)])
    with pytest.raises(ValueError, match="UNSUPPORTED_RESOURCE"):
        preflight_create_symbol_instance({"definition_name": "LinkedSym", "x_mm": 10, "y_mm": 20}, doc=doc_linked)

    # Broken definition rejected
    doc_broken = MockDocument([MockSymbolDefinition("BrokenSym", is_link_broken=True)])
    with pytest.raises(ValueError, match="BROKEN_RESOURCE"):
        preflight_create_symbol_instance({"definition_name": "BrokenSym", "x_mm": 10, "y_mm": 20}, doc=doc_broken)

    # Locked layer rejected
    locked_layer = MockLayer(editable=False)
    with pytest.raises(ValueError, match="LOCKED_LAYER"):
        preflight_create_symbol_instance({"definition_name": "A", "x_mm": 10, "y_mm": 20}, layer=locked_layer)


def test_apply_create_symbol_instance_geometry_and_placement():
    defn = MockSymbolDefinition("Borehole")
    doc = MockDocument([defn])
    # MockPage top is 297mm, left is 0mm, factor is 1.0
    geo = PageGeometry.read(doc, doc.ActivePage)

    op = {
        "op": "symbol.create_instance",
        "definition_name": "Borehole",
        "x_mm": 50.0,
        "y_mm": 30.0,
        "name": "borehole-1",
    }
    inst, meta = apply_create_symbol_instance(op, doc=doc, geo=geo)

    assert inst is not None
    assert meta["op"] == "symbol.create_instance"
    assert meta["shape_id"] == "999"
    assert meta["name"] == "borehole-1"
    assert meta["definition_name"] == "Borehole"
    assert meta["x_mm"] == 50.0
    assert meta["y_mm"] == 30.0

    # Check position placement:
    # Top-Left (50, 30) -> native left = 0 + 50/1.0 = 50.0; native top = 297 - 30/1.0 = 267.0
    # Height is 12.0 -> bottom = 267.0 - 12.0 = 255.0
    assert (50.0, 255.0) in inst.position_calls
    assert inst.LeftX == 50.0
    assert inst.BottomY == 255.0


# ==============================================================================
# Tests: symbol.detach (preflight & apply)
# ==============================================================================

def test_preflight_detach_symbol_validations():
    with pytest.raises(ValueError, match="INVALID_SHAPE"):
        preflight_detach_symbol(None)

    # Locked shape
    locked_sym = MockSymbolShape(static_id=40, locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE"):
        preflight_detach_symbol(locked_sym)

    # Not Type 23
    rect = MockOrdinaryShape(static_id=41, shape_type=1)
    with pytest.raises(ValueError, match="UNSUPPORTED_SHAPE"):
        preflight_detach_symbol(rect)


def test_apply_detach_symbol_enumerates_shaperange():
    # Prepare two detached component shapes
    p1 = MockOrdinaryShape(static_id=301, name="part-a")
    p2 = MockOrdinaryShape(static_id=302, name="part-b")
    range_result = MockCollection([p1, p2])

    sym_shape = MockSymbolShape(static_id=50, revert_result=range_result)

    res, meta = apply_detach_symbol(sym_shape)

    assert res is range_result
    assert meta["op"] == "symbol.detach"
    assert meta["shape_id"] == "50"
    assert meta["original_id"] == "50"
    assert meta["detached_ids"] == ["301", "302"]
    assert meta["count"] == 2


def test_apply_detach_symbol_revert_none_fails():
    sym_shape = MockSymbolShape(static_id=50)
    sym_shape.Symbol.RevertToShapes = lambda: None

    with pytest.raises(RuntimeError, match="RevertToShapes returned None"):
        apply_detach_symbol(sym_shape)


# ==============================================================================
# Tests: Unified dispatchers
# ==============================================================================

def test_unified_preflight_and_apply_symbol():
    defn = MockSymbolDefinition("RockUnit")
    doc = MockDocument([defn])

    # define
    source = MockOrdinaryShape(static_id=10)
    def_op = DefineSymbol(shape_id="10", definition_name="NewUnit")
    pre_def = preflight_symbol(source, def_op, doc=doc)
    assert pre_def["op"] == "symbol.define"
    inst_def, meta_def = apply_symbol(source, def_op, doc=doc)
    assert meta_def["op"] == "symbol.define"

    # create_instance
    create_op = CreateSymbolInstance(definition_name="RockUnit", x_mm=10, y_mm=20)
    pre_create = preflight_symbol(None, create_op, doc=doc)
    assert pre_create["op"] == "symbol.create_instance"
    inst_create, meta_create = apply_symbol(None, create_op, doc=doc)
    assert meta_create["op"] == "symbol.create_instance"

    # detach
    sym_shape = MockSymbolShape(static_id=70)
    detach_op = DetachSymbol(shape_id="70")
    pre_detach = preflight_symbol(sym_shape, detach_op)
    assert pre_detach["op"] == "symbol.detach"
    res_detach, meta_detach = apply_symbol(sym_shape, detach_op)
    assert meta_detach["op"] == "symbol.detach"

    # unknown op
    with pytest.raises(ValueError, match="UNKNOWN_OP"):
        preflight_symbol(source, {"op": "symbol.unknown"})
    with pytest.raises(ValueError, match="UNKNOWN_OP"):
        apply_symbol(source, {"op": "symbol.unknown"})


if __name__ == "__main__":
    import inspect
    tests = [
        (name, func)
        for name, func in sorted(globals().items())
        if name.startswith("test_") and callable(func)
    ]
    passed = 0
    failed = 0
    for name, func in tests:
        try:
            func()
            passed += 1
        except Exception as e:
            failed += 1
            print(f"FAIL: {name}: {e}")
    print(f"{passed} passed, {failed} failed out of {len(tests)} tests.")
    if failed:
        sys.exit(1)


def test_native_ordinary_shape_never_queries_dimension_or_text_interfaces():
    from types import SimpleNamespace
    class NativeRectangle:
        _oleobj_=object();StaticID=42;Type=1;Locked=False
        Layer=SimpleNamespace(Editable=True);ParentGroup=None
        Effects=MockCollection();CloneLink=None;Clones=MockCollection()
        @property
        def Dimension(self):raise AssertionError('Dimension is inapplicable to a rectangle')
        @property
        def Text(self):raise AssertionError('Text is inapplicable to a rectangle')
    assert preflight_define_symbol(NativeRectangle(),{'definition_name':'checked'},MockDocument())['source_id']=='42'


def test_missing_real_native_definition_metadata_cannot_become_a_default_value():
    definition=MockSymbolDefinition('missing-description');definition._oleobj_=object();del definition.Description
    with pytest.raises(AttributeError,match='Description'):
        read_symbol_library(MockDocument([definition]))


def test_native_instance_creation_requires_document_identity_before_mutating_layer():
    layer=MockLayer();layer._oleobj_=object()
    with pytest.raises(ValueError,match='bound document'):
        preflight_create_symbol_instance({'definition_name':'known','x_mm':1,'y_mm':2},layer=layer)
    assert not layer.created_symbols


def test_symbol_creation_propagates_unit_conversion_failure():
    from types import SimpleNamespace
    class BadUnits:
        Unit=1;ActivePage=SimpleNamespace()
        class Application:
            @staticmethod
            def ConvertUnits(*args):raise RuntimeError('unit conversion unavailable')
    with pytest.raises(RuntimeError,match='unit conversion unavailable'):
        preflight_create_symbol_instance({'definition_name':'known'},doc=BadUnits())
