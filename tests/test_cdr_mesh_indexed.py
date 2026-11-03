"""Native nonrectangular grids use explicit intersection indices and extra anchors."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.cdr_mesh import decode_mesh_section
from core.cdr_mesh_edit import encode_mesh_section
from core.mesh_nodes import edit_mesh_nodes

RAW = Path(__file__).parent / "fixtures/mesh/indexed-closed-curve.bin"


def test_native_indexed_grid_decodes_variable_splines_and_correct_intersections():
    mesh = decode_mesh_section(RAW.read_bytes())
    assert mesh["profile"] == "cdr_mesh_v150_indexed_grid"
    assert mesh["grid"]["columns"] == 3 and mesh["grid"]["rows"] == 4
    assert len(mesh["splines"]["rows"][1]["points_native"]) == 13
    assert len(mesh["splines"]["columns"][0]["points_native"]) == 16
    assert mesh["nodes"][6]["position_native"] == [-99880, -162159]
    assert mesh["nodes"][6]["color"]["rgb"] == [40, 110, 190]
    assert encode_mesh_section(mesh) == RAW.read_bytes()


def test_indexed_node_move_uses_explicit_row_and_column_anchor_locations():
    before = decode_mesh_section(RAW.read_bytes())
    moved = edit_mesh_nodes(before, [{"row": 1, "column": 2, "x_local_mm": -9.5, "y_local_mm": -16}])
    delta = [4880, 2159]
    for axis, spline, anchor in (("rows", 1, 9), ("columns", 2, 3)):
        old = before["splines"][axis][spline]["points_native"]
        actual = moved["splines"][axis][spline]["points_native"]
        for index, point in enumerate(old):
            expected = [point[d] + delta[d] for d in (0, 1)] if abs(index - anchor) <= 1 else point
            assert actual[index] == expected
    assert moved["splines"]["rows"][1]["points_native"][6] == before["splines"]["rows"][1]["points_native"][6]
    decoded = decode_mesh_section(encode_mesh_section(moved))
    assert decoded["nodes"][6]["position_native"] == [-95000, -160000]


def test_indexed_encoder_rejects_disagreeing_grid_intersections():
    mesh = deepcopy(decode_mesh_section(RAW.read_bytes()))
    mesh["splines"]["rows"][1]["points_native"][9][0] += 1
    with pytest.raises(ValueError, match="anchors"):
        encode_mesh_section(mesh)
