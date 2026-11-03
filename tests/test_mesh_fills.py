"""Mesh contracts and independent native intent proof, without Corel or UI mocks."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.cdr_mesh import decode_mesh_section
from core.mesh_fills import (CreateMeshFill, SetMeshGrid, SetMeshTransparency,
                             verify_mesh_intent, verify_mesh_transparency_patch, preflight_mesh)
from types import SimpleNamespace


def original():
    fixture = Path(__file__).parent / "fixtures/mesh/baseline.bin"
    return {"native_type": 20, "mesh": decode_mesh_section(fixture.read_bytes())}


def intent():
    return CreateMeshFill(target="controlled-mesh", columns=3, rows=4,
                          base_rgb=(40, 110, 190)).model_dump()


@pytest.mark.parametrize("value", [True, 0, 51, 2.5, "3"])
def test_grid_sizes_are_native_integer_counts(value):
    with pytest.raises(ValueError):
        CreateMeshFill(target="x", columns=value, base_rgb=(0, 0, 0))
    with pytest.raises(ValueError):
        SetMeshGrid(target="x", columns=2, rows=value)


def test_mesh_creation_checks_complete_independent_node_readback():
    verify_mesh_intent(original(), intent())


@pytest.mark.parametrize("change", ["native-type", "grid", "missing-node", "color", "alpha", "missing-mesh"])
def test_native_mesh_does_not_accept_incorrect_intent(change):
    state = deepcopy(original())
    if change == "native-type":
        state["native_type"] = 1
    elif change == "grid":
        state["mesh"]["grid"]["columns"] = 2
    elif change == "missing-node":
        state["mesh"]["nodes"].pop()
    elif change == "color":
        state["mesh"]["nodes"][7]["color"]["rgb"][0] += 1
    elif change == "alpha":
        state["mesh"]["nodes"][7]["color"]["alpha_u8"] = 254
    else:
        del state["mesh"]
    with pytest.raises(RuntimeError, match="MESH_READBACK_FAILED"):
        verify_mesh_intent(state, intent())


def test_regridding_verifies_grid_without_repainting_existing_colors():
    state = original()
    state["mesh"]["nodes"][0]["color"]["rgb"] = [240, 20, 40]
    op = SetMeshGrid(target="controlled-mesh", columns=3, rows=4).model_dump()
    verify_mesh_intent(state, op)


def alpha_sample():
    fixture = Path(__file__).parent / "fixtures/mesh/all-node-alpha.json"
    import json
    return json.loads(fixture.read_text(encoding="utf8"))


def test_native_all_node_alpha_preserves_complete_geometry_and_rgb():
    before, after = original()["mesh"], alpha_sample()
    op = SetMeshTransparency(target="controlled-mesh", transparency=0.35).model_dump()
    expected_rgb = [n["color"]["rgb"] for n in before["nodes"]]
    verify_mesh_transparency_patch(before, after, op, expected_rgb)


@pytest.mark.parametrize("change", ["rgb", "alpha", "handle", "native-flag", "control-flag", "matrix"])
def test_native_alpha_never_permits_other_mesh_edits(change):
    before, after = original()["mesh"], alpha_sample()
    op = SetMeshTransparency(target="controlled-mesh", transparency=0.35).model_dump()
    if change == "rgb":
        after["nodes"][4]["color"]["rgb"][1] += 1
    elif change == "alpha":
        after["nodes"][4]["color"]["alpha_u8"] = 150
    elif change == "handle":
        after["splines"]["rows"][2]["points_native"][1][0] += 1
    elif change == "native-flag":
        after["splines"]["rows"][2]["point_flags"][0] ^= 4
    elif change == "control-flag":
        after["splines"]["rows"][2]["point_flags"][1] ^= 8
    else:
        after["matrix"][2] += 1
    with pytest.raises(RuntimeError, match="MESH_READBACK_FAILED"):
        verify_mesh_transparency_patch(before, after, op, [n["color"]["rgb"] for n in before["nodes"]])


def test_alpha_native_corner_selection_cmyk_conversion_and_tangent_flags():
    import json
    fixture = Path(__file__).parent / "fixtures/mesh/mixed-color-alpha.json"
    native = json.loads(fixture.read_text(encoding="utf8"))
    op = SetMeshTransparency(target="controlled-mesh", transparency=0.35).model_dump()
    verify_mesh_transparency_patch(native["before"], native["after"], op, native["expected_rgb"])
    assert native["before"]["nodes"][16]["color"]["cmyk_u8"] == [0, 255, 255, 0]
    assert native["after"]["nodes"][16]["color"]["rgb"] == [230, 33, 41]


class Paths:
    def __init__(self, count=1, closed=True):
        self.Count, self.closed = count, closed

    def __call__(self, index):
        return SimpleNamespace(Closed=self.closed)


@pytest.mark.parametrize("native_type", [1, 2, 3, 4])
def test_mesh_creation_accepts_single_closed_native_vector_sources(native_type):
    curve = SimpleNamespace(SubPaths=Paths())
    shape = SimpleNamespace(Type=native_type, Locked=False, Layer=SimpleNamespace(Editable=True),
                            Effects=SimpleNamespace(Count=0), Curve=curve, DisplayCurve=curve)
    preflight_mesh(shape, {"op": "fill.create_mesh"})


@pytest.mark.parametrize("count,closed", [(2, True), (1, False)])
def test_mesh_creation_refuses_unvalidated_compound_or_open_paths(count, closed):
    shape = SimpleNamespace(Type=3, Locked=False, Layer=SimpleNamespace(Editable=True),
                            Effects=SimpleNamespace(Count=0), Curve=SimpleNamespace(SubPaths=Paths(count, closed)))
    with pytest.raises(ValueError, match="closed"):
        preflight_mesh(shape, {"op": "fill.create_mesh"})


def test_native_ellipse_mesh_conversion_bounds_use_one_native_unit_per_edge():
    from core.mesh_fills import verify_mesh_grid_bounds
    before = {"bounds": {"x": 30.0, "y": 50.0, "width": 60.0, "height": 40.0}}
    after = {"bounds": {"x": 30.0, "y": 50.0001, "width": 60.0, "height": 39.9998}}
    verify_mesh_grid_bounds(before, after)


@pytest.mark.parametrize("field", ["x", "y", "width", "height"])
def test_mesh_conversion_cannot_hide_real_target_motion_or_resizing(field):
    from core.mesh_fills import verify_mesh_grid_bounds
    before = {"bounds": {"x": 30.0, "y": 50.0, "width": 60.0, "height": 40.0}}
    after = deepcopy(before)
    after["bounds"][field] += 0.0002
    with pytest.raises(RuntimeError, match="MESH_READBACK_FAILED"):
        verify_mesh_grid_bounds(before, after)


@pytest.mark.parametrize("fault", [None, "target-bounds", "other-bounds"])
def test_native_conversion_bounds_are_checked_by_actual_transaction_verifier(fault):
    from core.verification import check_patch
    source = {"shape_id": "5", "name": "mesh", "native_type": 2, "type": "ellipse", "parent_path": [],
              "bounds": {"x": 30.0, "y": 50.0, "width": 60.0, "height": 40.0}}
    other = {"shape_id": "6", "name": "protected", "native_type": 1, "parent_path": [],
             "bounds": {"x": 20.0, "y": 20.0, "width": 80.0, "height": 60.0}}
    before = {"canvas": {}, "layers": [], "shapes": [source, other]}
    after = deepcopy(before)
    after["shapes"][0].update(original(), type="mesh")
    after["shapes"][0]["bounds"].update(y=50.0001, height=39.9998)
    if fault == "target-bounds":
        after["shapes"][0]["bounds"]["x"] += 0.001
    elif fault == "other-bounds":
        after["shapes"][1]["bounds"]["x"] += 0.0001
    op = {**intent(), "target": "mesh"}
    if fault:
        with pytest.raises(RuntimeError, match="MESH_READBACK_FAILED|PRESERVATION_FAILED"):
            check_patch(before, after, [op], [{"shape_id": "5"}])
    else:
        check_patch(before, after, [op], [{"shape_id": "5"}])
