"""Synthetic tests for CorelDRAW v21 shape clone adapter (server/core/clones.py).

Covers Pydantic models, readback, preflight, unit conversions, setter no-op detection,
unrequested link changes, cyclic/duplicate IDs, error propagation, and restore links.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

# Support running from repo root or server directory
REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.clones import (
    CLONE_LINK_FLAGS,
    CLONE_OP_NAMES,
    CreateClone,
    RestoreCloneLinks,
    SetCloneLinks,
    apply_clone,
    apply_create_clone,
    apply_restore_clone_links,
    apply_set_clone_links,
    preflight_clone,
    preflight_create_clone,
    preflight_restore_clone_links,
    preflight_set_clone_links,
    read_clone_state,
)


# ==============================================================================
# Realistic Synthetic Mocks
# ==============================================================================

class MockShapesCollection:
    """Realistic 1-based shapes collection matching CorelDRAW IVGShapes."""

    def __init__(self, items: list[Any] | None = None):
        self._items = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if 1 <= index <= len(self._items):
            return self._items[index - 1]
        raise IndexError(f"Index {index} out of range (1..{len(self._items)})")

    def __call__(self, index: int) -> Any:
        return self.Item(index)

    def append(self, shape: Any) -> None:
        self._items.append(shape)


class MockCloneLink:
    """Realistic mock for CorelDRAW IVGCloneLink interface."""

    def __init__(
        self,
        parent_shape: Any,
        fill_linked: bool = True,
        outline_linked: bool = True,
        shape_linked: bool = True,
        transform_linked: bool = True,
        bitmap_color_mask_linked: bool = True,
    ):
        self._parent = parent_shape
        self.FillLinked = bool(fill_linked)
        self.OutlineLinked = bool(outline_linked)
        self.ShapeLinked = bool(shape_linked)
        self.TransformLinked = bool(transform_linked)
        self.BitmapColorMaskLinked = bool(bitmap_color_mask_linked)

    @property
    def CloneParent(self) -> Any:
        return self._parent

    @property
    def Parent(self) -> Any:
        return self._parent

    def RestoreAllLinks(self) -> None:
        self.FillLinked = True
        self.OutlineLinked = True
        self.ShapeLinked = True
        self.TransformLinked = True
        self.BitmapColorMaskLinked = True


class MockLayer:
    """Mock layer with Editable flag."""

    def __init__(self, editable: bool = True):
        self.Editable = bool(editable)


class MockShape:
    """Realistic mock for CorelDRAW IVGShape supporting master & clone semantics."""

    def __init__(
        self,
        static_id: int | str = 1,
        name: str = "shape",
        shape_type: int = 1,  # 1 = cdrRectangleShape
        locked: bool = False,
        editable_layer: bool = True,
        clone_link: MockCloneLink | None = None,
        clones: list[Any] | None = None,
    ):
        self.StaticID = int(static_id) if str(static_id).isdigit() else static_id
        self.Name = str(name)
        self.Type = int(shape_type)
        self.Locked = bool(locked)
        self.Layer = MockLayer(editable=editable_layer)
        self.CloneLink = clone_link
        self.Clones = MockShapesCollection(clones or [])
        self.ParentGroup = None
        self.Effects = None
        self.Symbol = None
        # Track last Clone call parameters for unit assertions
        self.last_clone_call: tuple[float, float] | None = None
        self.next_clone_id = 100

    def Clone(self, offset_x: float = 0.0, offset_y: float = 0.0) -> MockShape:
        self.last_clone_call = (offset_x, offset_y)
        new_id = self.next_clone_id
        self.next_clone_id += 1
        new_link = MockCloneLink(parent_shape=self)
        cloned_shape = MockShape(
            static_id=new_id,
            name=f"clone_of_{self.Name}",
            shape_type=self.Type,
            clone_link=new_link,
        )
        self.Clones.append(cloned_shape)
        return cloned_shape


class MockPageGeometry:
    """Mock PageGeometry providing factor for native unit conversion."""

    def __init__(self, factor: float = 1.0):
        self.factor = factor
        self.left = 0.0
        self.top = 297.0


# ==============================================================================
# 1. Pydantic Model Validation Tests
# ==============================================================================

def test_clone_op_names_export():
    """CLONE_OP_NAMES must export the three expected operation names."""
    assert CLONE_OP_NAMES == frozenset({
        "shape.create_clone",
        "clone.set_links",
        "clone.restore_links",
    })


def test_create_clone_model_defaults_and_validation():
    """CreateClone validates target requirement, defaults, finite offsets, and extra fields."""
    # Target or shape_id is required by Target base class
    with pytest.raises(ValidationError, match="nonempty shape_id or target"):
        CreateClone()

    op = CreateClone(target="master_shape")
    assert op.op == "shape.create_clone"
    assert op.target == "master_shape"
    assert op.dx_mm == 0.0
    assert op.dy_mm == 0.0
    assert op.name == ""

    op_custom = CreateClone(shape_id="4", dx_mm=12.5, dy_mm=-5.0, name="clone-1")
    assert op_custom.shape_id == "4"
    assert op_custom.dx_mm == 12.5
    assert op_custom.dy_mm == -5.0
    assert op_custom.name == "clone-1"

    # Non-finite offsets rejected
    with pytest.raises(ValidationError):
        CreateClone(target="4", dx_mm=float("nan"))
    with pytest.raises(ValidationError):
        CreateClone(target="4", dy_mm=float("inf"))
    with pytest.raises(ValidationError):
        CreateClone(target="4", dy_mm=float("-inf"))

    # Extra fields forbidden by ConfigDict(extra='forbid')
    with pytest.raises(ValidationError):
        CreateClone(target="4", unknown_field=123)


def test_set_clone_links_model_validation():
    """SetCloneLinks requires target, at least one link flag, and forbids extra fields."""
    # Missing target
    with pytest.raises(ValidationError, match="nonempty shape_id or target"):
        SetCloneLinks(fill_linked=False)

    # Target provided but all flags None raises ValidationError
    with pytest.raises(ValidationError):
        SetCloneLinks(target="5")

    # Valid single flag
    op = SetCloneLinks(target="5", fill_linked=False)
    assert op.target == "5"
    assert op.fill_linked is False
    assert op.outline_linked is None

    # Multiple flags
    op2 = SetCloneLinks(shape_id="5", shape_linked=True, transform_linked=False)
    assert op2.shape_id == "5"
    assert op2.shape_linked is True
    assert op2.transform_linked is False

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        SetCloneLinks(target="5", fill_linked=True, invalid_prop=True)


def test_restore_clone_links_model_validation():
    """RestoreCloneLinks requires target and forbids extra fields."""
    # Missing target
    with pytest.raises(ValidationError, match="nonempty shape_id or target"):
        RestoreCloneLinks()

    op = RestoreCloneLinks(target="5")
    assert op.op == "clone.restore_links"
    assert op.target == "5"

    # Extra fields forbidden
    with pytest.raises(ValidationError):
        RestoreCloneLinks(target="5", extra_arg=1)


# ==============================================================================
# 2. State Readback Tests (`read_clone_state`)
# ==============================================================================

def test_read_clone_state_ordinary_master():
    """Ordinary master shape: CloneLink is None, child clones listed."""
    master = MockShape(static_id=4, name="master")
    clone1 = MockShape(static_id=5, name="clone1", clone_link=MockCloneLink(master))
    master.Clones.append(clone1)

    state = read_clone_state(master)
    assert state["shape_id"] == "4"
    assert state["is_clone"] is False
    assert state["clone_parent"] is None
    assert state["clone_parent_id"] is None
    assert state["clone_link"] is None
    assert state["clones"] == ["5"]
    assert state["fill_linked"] is None


def test_read_clone_state_clone_shape():
    """Clone shape: CloneLink present, parent ID and all 5 flags read accurately."""
    master = MockShape(static_id=4, name="master")
    link = MockCloneLink(
        parent_shape=master,
        fill_linked=False,
        outline_linked=True,
        shape_linked=True,
        transform_linked=False,
        bitmap_color_mask_linked=True,
    )
    clone = MockShape(static_id=5, name="clone", clone_link=link)

    state = read_clone_state(clone)
    assert state["shape_id"] == "5"
    assert state["is_clone"] is True
    assert state["clone_parent"] == "4"
    assert state["clone_parent_id"] == "4"
    assert state["clones"] == []

    # Check flags in both PascalCase and snake_case
    cl = state["clone_link"]
    assert cl["FillLinked"] is False
    assert cl["fill_linked"] is False
    assert cl["OutlineLinked"] is True
    assert cl["TransformLinked"] is False
    assert cl["BitmapColorMaskLinked"] is True


def test_read_clone_state_minimal_mock_compatibility():
    """Pure missing-interface fixture lacking CloneLink/Clones does not crash."""
    minimal = SimpleNamespace(StaticID=99, Name="minimal")
    state = read_clone_state(minimal)
    assert state["shape_id"] == "99"
    assert state["is_clone"] is False
    assert state["clone_link"] is None
    assert state["clones"] == []


def test_read_clone_state_native_read_failures_propagate():
    """Native getter failures propagate directly; never masked or substituted."""
    # 1. Failing CloneLink property
    class FailingCloneLinkShape:
        StaticID = 10
        @property
        def CloneLink(self):
            raise RuntimeError("COM error reading CloneLink")

    with pytest.raises(RuntimeError, match="COM error reading CloneLink"):
        read_clone_state(FailingCloneLinkShape())

    # 2. Failing Clones collection getter
    class FailingClonesShape:
        StaticID = 11
        CloneLink = None
        @property
        def Clones(self):
            raise RuntimeError("COM error reading Clones collection")

    with pytest.raises(RuntimeError, match="COM error reading Clones collection"):
        read_clone_state(FailingClonesShape())

    # 3. Failing CloneParent getter on CloneLink
    class FailingParentLink:
        @property
        def CloneParent(self):
            raise RuntimeError("COM error reading CloneParent")

    failing_clone = MockShape(static_id=12, clone_link=FailingParentLink())
    with pytest.raises(RuntimeError, match="COM error reading CloneParent"):
        read_clone_state(failing_clone)

    # 4. Failing flag getter on CloneLink
    class FailingFlagLink:
        CloneParent = MockShape(static_id=4)
        @property
        def FillLinked(self):
            raise RuntimeError("COM error reading FillLinked flag")

    failing_flag_shape = MockShape(static_id=13, clone_link=FailingFlagLink())
    with pytest.raises(RuntimeError, match="COM error reading FillLinked flag"):
        read_clone_state(failing_flag_shape)

    # 5. Failing StaticID getter propagates (does NOT substitute Name!)
    class FailingStaticIDShape:
        Name = "fallback_name"
        @property
        def StaticID(self):
            raise RuntimeError("COM error reading StaticID")

    with pytest.raises(RuntimeError, match="COM error reading StaticID"):
        read_clone_state(FailingStaticIDShape())


def test_read_clone_state_detects_cyclic_and_duplicate_ids():
    """Detects missing parent, cyclic self-parent, duplicate children, and cyclic children."""
    # Missing CloneParent (None)
    bad_link_none_parent = SimpleNamespace(CloneParent=None)
    bad_clone1 = MockShape(static_id=20, clone_link=bad_link_none_parent)
    with pytest.raises(RuntimeError, match="missing CloneParent"):
        read_clone_state(bad_clone1)

    # Clone is its own parent (cyclic self)
    self_parent = MockShape(static_id=21)
    bad_clone2 = MockShape(static_id=21, clone_link=MockCloneLink(self_parent))
    with pytest.raises(RuntimeError, match="cyclic self StaticID"):
        read_clone_state(bad_clone2)

    # Parent is also in child Clones collection
    parent_shape = MockShape(static_id=22)
    bad_clone3 = MockShape(static_id=23, clone_link=MockCloneLink(parent_shape))
    bad_clone3.Clones.append(parent_shape)
    with pytest.raises(RuntimeError, match="cyclic clone relationship"):
        read_clone_state(bad_clone3)

    # Duplicate child StaticIDs in Clones collection
    master = MockShape(static_id=24)
    child_a = MockShape(static_id=25)
    child_b = MockShape(static_id=25)  # Duplicate ID
    master.Clones.append(child_a)
    master.Clones.append(child_b)
    with pytest.raises(RuntimeError, match="duplicate child StaticID"):
        read_clone_state(master)

    # Child in Clones is self (cyclic self in Clones)
    master_self = MockShape(static_id=26)
    master_self.Clones.append(master_self)
    with pytest.raises(RuntimeError, match="cyclic self StaticID in Clones"):
        read_clone_state(master_self)


# ==============================================================================
# 3. Preflight Validation Tests
# ==============================================================================

def test_preflight_create_clone_valid():
    """preflight_create_clone succeeds on valid ordinary master shape."""
    master = MockShape(static_id=1, name="master")
    res = preflight_create_clone(master, op={"dx_mm": 10.0, "dy_mm": -5.0})
    assert res["source_id"] == "1"
    assert res["dx_mm"] == 10.0
    assert res["dy_mm"] == -5.0
    assert res["factor"] == 1.0


def test_preflight_create_clone_locks_and_layers():
    """Locked source shape or non-editable layer is rejected."""
    locked_master = MockShape(static_id=2, locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE"):
        preflight_create_clone(locked_master)

    locked_layer_master = MockShape(static_id=3, editable_layer=False)
    with pytest.raises(ValueError, match="LOCKED_LAYER"):
        preflight_create_clone(locked_layer_master)


def test_preflight_create_clone_rejects_non_ordinary_source():
    """Rejects cloning an already cloned shape, group member, effects, or symbol."""
    # 1. Source is already a clone
    parent = MockShape(static_id=4)
    clone_source = MockShape(static_id=5, clone_link=MockCloneLink(parent))
    with pytest.raises(ValueError, match="already a clone"):
        preflight_create_clone(clone_source)

    # 2. Source is inside a group
    group_member = MockShape(static_id=6)
    group_member.ParentGroup = SimpleNamespace(StaticID=99)
    with pytest.raises(ValueError, match="inside a group"):
        preflight_create_clone(group_member)

    # 3. Source has effects
    effect_shape = MockShape(static_id=7)
    effect_shape.Effects = SimpleNamespace(Count=1)
    with pytest.raises(ValueError, match="has effects"):
        preflight_create_clone(effect_shape)

    # 4. Source is a symbol
    symbol_shape = MockShape(static_id=8, shape_type=23)  # Installed v21 cdrSymbolShape.
    with pytest.raises(ValueError, match="is a symbol"):
        preflight_create_clone(symbol_shape)


def test_preflight_create_clone_offsets_and_factor():
    """Rejects non-finite offsets and non-positive factor."""
    master = MockShape(static_id=9)
    with pytest.raises(ValueError, match="NON_FINITE_OFFSET"):
        preflight_create_clone(master, op={"dx_mm": float("nan")})

    with pytest.raises(ValueError, match="INVALID_FACTOR"):
        preflight_create_clone(master, geo=MockPageGeometry(factor=0.0))

    with pytest.raises(ValueError, match="INVALID_FACTOR"):
        preflight_create_clone(master, geo=MockPageGeometry(factor=-1.0))


def test_preflight_set_and_restore_links():
    """preflight_set_clone_links and preflight_restore_clone_links checks."""
    master = MockShape(static_id=1)
    clone = MockShape(static_id=2, clone_link=MockCloneLink(master))

    # Valid set_links
    res_set = preflight_set_clone_links(clone, op={"fill_linked": False})
    assert res_set["shape_id"] == "2"
    assert res_set["parent_id"] == "1"
    assert res_set["requested_flags"] == {"fill_linked": False}

    # Valid restore_links
    res_restore = preflight_restore_clone_links(clone)
    assert res_restore["shape_id"] == "2"
    assert res_restore["parent_id"] == "1"

    # Reject ordinary shape (not a clone)
    with pytest.raises(ValueError, match="NOT_A_CLONE"):
        preflight_set_clone_links(master, op={"fill_linked": False})
    with pytest.raises(ValueError, match="NOT_A_CLONE"):
        preflight_restore_clone_links(master)

    # Reject locked clone shape
    locked_clone = MockShape(static_id=3, locked=True, clone_link=MockCloneLink(master))
    with pytest.raises(ValueError, match="LOCKED_SHAPE"):
        preflight_set_clone_links(locked_clone, op={"fill_linked": False})

    # Reject when no flags specified for set_links
    with pytest.raises(ValueError, match="NO_FLAGS"):
        preflight_set_clone_links(clone, op={})


def test_preflight_clone_dispatcher():
    """preflight_clone dispatches correctly or raises on unknown op."""
    master = MockShape(static_id=1)
    clone = MockShape(static_id=2, clone_link=MockCloneLink(master))

    res1 = preflight_clone(master, op=CreateClone(target="1", dx_mm=5.0))
    assert res1["source_id"] == "1"

    res2 = preflight_clone(clone, op=SetCloneLinks(target="2", outline_linked=False))
    assert res2["shape_id"] == "2"

    res3 = preflight_clone(clone, op=RestoreCloneLinks(target="2"))
    assert res3["shape_id"] == "2"

    with pytest.raises(ValueError, match="UNKNOWN_OP"):
        preflight_clone(clone, op={"op": "invalid.op"})


# ==============================================================================
# 4. Apply and Verification Tests
# ==============================================================================

def test_apply_create_clone_unit_conversions():
    """Unit conversion verification for mm, inches, and points."""
    master = MockShape(static_id=4, name="master")

    # 1. Document ruler is mm: factor = 1.0
    # dx_mm = 10, dy_mm = 20 -> native (10.0, -20.0)
    geo_mm = MockPageGeometry(factor=1.0)
    clone1, proof1 = apply_create_clone(master, op=CreateClone(target="4", dx_mm=10.0, dy_mm=20.0, name="c1"), geo=geo_mm)
    assert master.last_clone_call == (10.0, -20.0)
    assert proof1["dx_native"] == 10.0
    assert proof1["dy_native"] == -20.0
    assert proof1["name"] == "c1"
    assert proof1["source_id"] == "4"
    assert proof1["clone_parent"] == "4"

    # 2. Document ruler is inches: factor = 25.4
    # dx_mm = 25.4, dy_mm = 50.8 -> native (1.0, -2.0)
    geo_inch = MockPageGeometry(factor=25.4)
    clone2, proof2 = apply_create_clone(master, op=CreateClone(target="4", dx_mm=25.4, dy_mm=50.8, name="c2"), geo=geo_inch)
    assert master.last_clone_call == (1.0, -2.0)
    assert math.isclose(proof2["dx_native"], 1.0)
    assert math.isclose(proof2["dy_native"], -2.0)

    # 3. Document ruler is points: factor = 25.4 / 72.0
    # dx_mm = 25.4, dy_mm = 25.4 -> native (72.0, -72.0)
    geo_pt = MockPageGeometry(factor=25.4 / 72.0)
    clone3, proof3 = apply_create_clone(master, op=CreateClone(target="4", dx_mm=25.4, dy_mm=25.4, name="c3"), geo=geo_pt)
    assert math.isclose(proof3["dx_native"], 72.0)
    assert math.isclose(proof3["dy_native"], -72.0)


def test_apply_create_clone_unique_name():
    """Sets supplied unique name only on newly created clone; leaves master unchanged."""
    master = MockShape(static_id=4, name="master_original_name")
    clone, proof = apply_create_clone(master, op=CreateClone(target="4", name="cloned_unique_name"))
    assert clone.Name == "cloned_unique_name"
    assert master.Name == "master_original_name"
    assert proof["name"] == "cloned_unique_name"

    # Default empty name does not overwrite clone's default generated name
    clone_default, proof_default = apply_create_clone(master, op=CreateClone(target="4"))
    assert clone_default.Name == "clone_of_master_original_name"
    assert master.Name == "master_original_name"


def test_apply_set_clone_links_requested_only():
    """Writes only requested native flags, verifying setter update and unchanged peers."""
    master = MockShape(static_id=1)
    link = MockCloneLink(master)
    clone = MockShape(static_id=2, clone_link=link)

    # Initially all 5 are True
    assert link.FillLinked is True
    assert link.OutlineLinked is True

    # Unlink fill only
    _, proof = apply_set_clone_links(clone, op=SetCloneLinks(target="2", fill_linked=False))
    assert link.FillLinked is False
    assert link.OutlineLinked is True
    assert link.ShapeLinked is True
    assert link.TransformLinked is True
    assert link.BitmapColorMaskLinked is True

    assert proof["clone_link"]["FillLinked"] is False
    assert proof["clone_link"]["OutlineLinked"] is True
    assert proof["before_link"]["FillLinked"] is True


def test_apply_set_clone_links_setter_noop_detection():
    """Detects setter no-op if COM property ignores assignment."""
    class NoopLink(MockCloneLink):
        # Ignores FillLinked assignment
        @property
        def FillLinked(self) -> bool:
            return True
        @FillLinked.setter
        def FillLinked(self, val: bool) -> None:
            pass  # Setter no-op!

    master = MockShape(static_id=1)
    bad_link = NoopLink(master)
    clone = MockShape(static_id=2, clone_link=bad_link)

    with pytest.raises(RuntimeError, match="Setter no-op for flag 'FillLinked'"):
        apply_set_clone_links(clone, op=SetCloneLinks(target="2", fill_linked=False))


def test_apply_set_clone_links_unrequested_change_detection():
    """Detects if modifying one link flag causes another peer flag to change."""
    class BuggyLink(MockCloneLink):
        @property
        def FillLinked(self) -> bool:
            return self._fill
        @FillLinked.setter
        def FillLinked(self, val: bool) -> None:
            self._fill = val
            # Unrequested side-effect: flips OutlineLinked too!
            self.OutlineLinked = False

    master = MockShape(static_id=1)
    buggy_link = BuggyLink(master)
    buggy_link._fill = True
    clone = MockShape(static_id=2, clone_link=buggy_link)

    with pytest.raises(RuntimeError, match="Unrequested link change for peer flag 'OutlineLinked'"):
        apply_set_clone_links(clone, op=SetCloneLinks(target="2", fill_linked=False))


def test_apply_set_clone_links_parent_change_detection():
    """Detects if set_links alters parent ID."""
    master1 = MockShape(static_id=1)
    master2 = MockShape(static_id=99)

    class ParentAlteringLink(MockCloneLink):
        def __init__(self, p):
            super().__init__(p)
            self._parent = p
            self._fill = True

        @property
        def FillLinked(self) -> bool:
            return self._fill

        @FillLinked.setter
        def FillLinked(self, val: bool) -> None:
            self._fill = val
            if val is False:
                self._parent = master2  # Changed parent unexpectedly!

    link = ParentAlteringLink(master1)
    clone = MockShape(static_id=2, clone_link=link)

    with pytest.raises(RuntimeError, match="Clone parent changed"):
        apply_set_clone_links(clone, op=SetCloneLinks(target="2", fill_linked=False))


def test_apply_restore_clone_links():
    """RestoreAllLinks restores all 5 flags to True and verifies parent unchanged."""
    master = MockShape(static_id=1)
    link = MockCloneLink(
        master,
        fill_linked=False,
        outline_linked=False,
        shape_linked=True,
        transform_linked=False,
        bitmap_color_mask_linked=False,
    )
    clone = MockShape(static_id=2, clone_link=link)

    _, proof = apply_restore_clone_links(clone, op=RestoreCloneLinks(target="2"))
    for _, native_prop in CLONE_LINK_FLAGS:
        assert link.__dict__.get(native_prop) is True or getattr(link, native_prop) is True
        assert proof["clone_link"][native_prop] is True
    assert proof["clone_parent"] == "1"


def test_apply_restore_clone_links_failure_detection():
    """Detects if RestoreAllLinks fails to restore any flag."""
    class FaultyRestoreLink(MockCloneLink):
        def RestoreAllLinks(self) -> None:
            self.FillLinked = True
            self.OutlineLinked = False  # Failed to restore!

    master = MockShape(static_id=1)
    link = FaultyRestoreLink(master, fill_linked=False, outline_linked=False)
    clone = MockShape(static_id=2, clone_link=link)

    with pytest.raises(RuntimeError, match="Flag 'OutlineLinked' was not restored to True"):
        apply_restore_clone_links(clone)


def test_apply_clone_dispatcher():
    """apply_clone dispatches create, set_links, and restore_links correctly."""
    master = MockShape(static_id=10, name="dispatcher_master")

    # Create
    clone, proof1 = apply_clone(master, op=CreateClone(target="10", dx_mm=5.0, dy_mm=5.0, name="c1"))
    assert proof1["op"] == "shape.create_clone"
    assert clone.Name == "c1"

    # Set links
    _, proof2 = apply_clone(clone, op=SetCloneLinks(target=str(clone.StaticID), fill_linked=False))
    assert proof2["op"] == "clone.set_links"
    assert proof2["clone_link"]["FillLinked"] is False

    # Restore links
    _, proof3 = apply_clone(clone, op=RestoreCloneLinks(target=str(clone.StaticID)))
    assert proof3["op"] == "clone.restore_links"
    assert proof3["clone_link"]["FillLinked"] is True

    # Unknown op
    with pytest.raises(ValueError, match="UNKNOWN_OP"):
        apply_clone(clone, op={"op": "unknown.op"})


# ==============================================================================
# Direct Standalone Runner
# ==============================================================================

def run_all_tests() -> int:
    """Execute all test functions directly without pytest dependency."""
    import inspect
    current_module = sys.modules[__name__]
    test_funcs = [
        (name, func)
        for name, func in inspect.getmembers(current_module, inspect.isfunction)
        if name.startswith("test_")
    ]

    passed = 0
    failed = 0
    print(f"Running {len(test_funcs)} synthetic clone tests directly...")

    for name, func in test_funcs:
        try:
            func()
            passed += 1
            print(f"  [PASS] {name}")
        except Exception as exc:
            failed += 1
            print(f"  [FAIL] {name}: {exc}")
            import traceback
            traceback.print_exc()

    print(f"\nSummary: {passed} passed, {failed} failed.")
    return 0 if failed == 0 else 1


def test_effective_clone_paint_is_stable_when_redo_removes_a_redundant_local_override():
    import json
    from core.appearance import read_native_styles
    class Leaf:
        def __init__(self,values):self.values=values
        def GetAllPropertyNames(self):return list(self.values)
        def GetPropertyAsString(self,name):return json.dumps(self.values[name])
    class Root:
        local=True
        effective={'fill':{'type':'1','primaryColor':'red','overprint':'0'},
            'outline':{'width':'2000','color':'black'}}
        def GetOverridePropertyNames(self):return ['fill','outline'] if self.local else []
        def GetPropertyAsString(self,name):return json.dumps(self.effective.get(name) if self.local else None)
        def GetProperty(self,name):return Leaf(self.effective[name])
    root=Root();shape=SimpleNamespace(Type=1,Style=root)
    before=read_native_styles(shape,native_clone=True);root.local=False
    assert read_native_styles(shape,native_clone=True)==before
    root.effective={**root.effective,'fill':{**root.effective['fill'],'primaryColor':'blue'}}
    assert read_native_styles(shape,native_clone=True)!=before


def test_complete_snapshot_includes_both_clone_relationship_directions():
    from core.operations import inspect_document_raw
    from test_operations import Document,Shape
    doc=Document();master=Shape(1,1,10,20,30,40);child=Shape(2,1,50,20,30,40)
    master.Clones=MockShapesCollection([child]);master.CloneLink=None
    child.Clones=MockShapesCollection();child.CloneLink=MockCloneLink(master)
    doc.ActivePage.Shapes.values.extend([master,child])
    by_id={s['shape_id']:s for s in inspect_document_raw(doc)['shapes']}
    assert by_id['1']['clone']=={'parent_id':None,'child_ids':['2'],'links':None}
    assert by_id['2']['clone']['parent_id']=='1'
    assert by_id['2']['clone']['links']['FillLinked'] is True


def test_foreign_clone_link_change_cannot_hide_behind_unchanged_bounds():
    from copy import deepcopy
    from core.verification import check_patch
    base={'shape_id':'1','name':'master','parent_path':[],'layer':'Layer 1','bounds':{}}
    before={'canvas':{},'layers':[],'shapes':[base,{**base,'shape_id':'2','name':'child',
        'clone':{'parent_id':'1','child_ids':[],'links':{'FillLinked':True}}}]}
    after=deepcopy(before);after['shapes'][1]['clone']['links']['FillLinked']=False
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'fill.remove','target':'1'}],[{'shape_id':'1'}])


def test_cdr_reopen_rebinds_cross_page_clone_parent_and_children():
    from core.verification import reopened_content
    state={'origin':[0,0],'pages':[
        {'canvas':{'native_units_to_mm':1},'shapes':[{'shape_id':'11','parent_path':[],
            'clone':{'parent_id':None,'child_ids':['22'],'links':None}}]},
        {'canvas':{'native_units_to_mm':1},'shapes':[{'shape_id':'22','parent_path':[],
            'clone':{'parent_id':'11','child_ids':[],'links':{'FillLinked':True}}}]}]}
    actual=reopened_content(state)['pages']
    assert actual[0]['shapes'][0]['clone']['child_ids']==['page:1:object:0']
    assert actual[1]['shapes'][0]['clone']['parent_id']=='page:0:object:0'


def test_missing_static_id_never_falls_back_to_a_name_or_python_identity():
    with pytest.raises(AttributeError):
        read_clone_state(SimpleNamespace(Name='human-readable-name'))
    for value in (None,''):
        with pytest.raises(RuntimeError,match='StaticID'):
            read_clone_state(SimpleNamespace(StaticID=value,Name='human-readable-name'))


def test_real_native_attribute_error_is_not_treated_as_a_missing_fixture_interface():
    class NativeFailure:
        _oleobj_=object()
        StaticID=10
        CloneLink=None
        @property
        def Clones(self):raise AttributeError('native Clones unavailable')
    with pytest.raises(AttributeError,match='native Clones unavailable'):
        read_clone_state(NativeFailure())


def test_supplied_document_or_geo_unit_failure_never_assumes_millimeters():
    source=MockShape()
    class BadDocument:
        @property
        def ActivePage(self):raise RuntimeError('native page units read failed')
    with pytest.raises(RuntimeError,match='native page units read failed'):
        apply_create_clone(source,doc=BadDocument())
    with pytest.raises(AttributeError):
        apply_create_clone(source,geo=SimpleNamespace())
    assert source.last_clone_call is None


def test_native_clone_requires_known_bound_document_units():
    source=MockShape();source._oleobj_=object()
    with pytest.raises(ValueError,match='INVALID_FACTOR'):
        apply_create_clone(source)
    assert source.last_clone_call is None


def test_ordinary_source_does_not_query_the_inapplicable_symbol_property():
    class OrdinaryShape(MockShape):
        @property
        def Symbol(self):raise AssertionError('Symbol getter is unavailable for an ordinary native shape')
        @Symbol.setter
        def Symbol(self,value):pass
    source=OrdinaryShape()
    assert preflight_create_clone(source)['source_id']=='1'
    source.Type=11
    with pytest.raises(ValueError,match='unmodeled native shape type'):
        preflight_create_clone(source)


if __name__ == "__main__":
    sys.exit(run_all_tests())
