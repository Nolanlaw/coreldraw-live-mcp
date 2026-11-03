"""Exact outer geometry used by the native bounds calculation, without sampling."""
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.cdr_mesh import decode_mesh_section
from core.mesh_boundary import boundary_paths
from core.mesh_nodes import edit_mesh_nodes
from core.mesh_node_native import verify_mesh_node_result
import pytest


def source():
    return decode_mesh_section((Path(__file__).parent / "fixtures/mesh/baseline.bin").read_bytes())


def test_mesh_boundary_contains_all_four_exact_outer_cubic_paths():
    mesh = source()
    protected = deepcopy(mesh)
    paths = boundary_paths(mesh)
    assert mesh == protected
    assert len(paths) == 4
    assert [len(path["segments"]) for path in paths] == [3, 3, 4, 4]
    assert paths[0]["start"] == (-50.01, 30.0287)
    assert paths[0]["segments"][-1]["end"] == (9.99, 30.0287)
    assert paths[1]["start"] == (-50.01, -9.9713)
    assert all(segment["kind"] == "cubic" for path in paths for segment in path["segments"])


def test_boundary_node_translation_reaches_both_native_outer_curves():
    mesh = edit_mesh_nodes(source(), [{"row": 0, "column": 0,
                                      "x_local_mm": -1.2456, "y_local_mm": -4.9823}])
    paths = boundary_paths(mesh)
    assert paths[0]["start"] == (-51.2556, 35.011)
    assert paths[2]["start"] == paths[0]["start"]
    assert paths[0]["segments"][0]["c1"] == (-44.5889, 35.011)


def test_outer_paths_apply_the_complete_affine_frame():
    mesh = source()
    mesh["matrix"] = [0, 2, 10000, -3, 0, 20000]
    paths = boundary_paths(mesh)
    assert paths[0]["start"] == (1, -2)
    assert paths[0]["segments"][-1]["end"] == (1, 178)
    assert paths[1]["start"] == (81, -2)


@pytest.mark.parametrize("change", ["native-type", "resource", "bounds"])
def test_node_postflight_protects_native_type_full_payload_and_computed_bounds(change):
    resource = {"bytes": 3758, "sha256": "a" * 64}
    bounds = {"x": 28.7544, "y": 50, "width": 61.2456, "height": 44.9823}
    actual = {"native_type": 20, "mesh": {"resource": dict(resource)}, "bounds": dict(bounds)}
    receipt = {"native_mesh_resource": resource, "native_mesh_bounds_mm": bounds}
    verify_mesh_node_result(actual, receipt)
    if change == "native-type":
        actual["native_type"] = 5
    elif change == "resource":
        actual["mesh"]["resource"]["sha256"] = "b" * 64
    else:
        actual["bounds"]["width"] += 1
    with pytest.raises(RuntimeError, match="MESH_READBACK_FAILED"):
        verify_mesh_node_result(actual, receipt)
