"""Node edits compared with the actual native manually dragged Mesh golden."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.cdr_mesh import decode_mesh_section
from core.mesh_nodes import MeshNodeEdit, SetMeshNodes, edit_mesh_nodes

FIXTURES = Path(__file__).parent / "fixtures/mesh"


def mesh(label):
    return decode_mesh_section((FIXTURES / (label + ".bin")).read_bytes())


@pytest.mark.parametrize("value", [{"row": True, "column": 0, "rgb": [1, 2, 3]},
    {"row": 0, "column": 0}, {"row": 0, "column": 0, "x_local_mm": 2}])
def test_node_contract_rejects_incomplete_or_ambiguous_changes(value):
    with pytest.raises(ValueError):
        MeshNodeEdit.model_validate(value)


def test_node_contract_rejects_duplicate_node_edits():
    with pytest.raises(ValueError, match="only once"):
        SetMeshNodes(target="mesh", nodes=[{"row": 0, "column": 0, "rgb": [1, 2, 3]}] * 2)


def test_interior_node_moves_its_four_handles_like_native_corel_drag():
    before = mesh("node-alpha")
    protected = deepcopy(before)
    edited = edit_mesh_nodes(before, [{"row": 3, "column": 1,
                                     "x_local_mm": 24.8851, "y_local_mm": 25.9770}])
    actual_drag = mesh("node-moved")
    assert before == protected
    assert edited["matrix"] == before["matrix"]
    for axis in ("rows", "columns"):
        for old, new, gold in zip(before["splines"][axis], edited["splines"][axis], actual_drag["splines"][axis]):
            assert new["points_native"] == gold["points_native"]
            assert new["point_flags"] == old["point_flags"]
            assert new["knots"] == old["knots"]
    assert edited["nodes"][13]["position_native"] == [248851, 259770]
    assert [n["color"] for n in edited["nodes"]] == [n["color"] for n in before["nodes"]]


def test_node_edits_reject_indices_outside_the_actual_grid():
    with pytest.raises(ValueError, match="outside"):
        edit_mesh_nodes(mesh("baseline"), [{"row": 5, "column": 0, "rgb": [1, 2, 3]}])


def test_node_color_uses_native_record_and_preserves_untargeted_nodes():
    before = mesh("baseline")
    native_alpha = json.loads((FIXTURES / "all-node-alpha.json").read_text(encoding="utf8"))["nodes"][0]["color"]
    changed = edit_mesh_nodes(before, [{"row": 1, "column": 2, "transparency": 0.35}], {(1, 2): native_alpha})
    assert changed["nodes"][6]["color"] == native_alpha
    assert changed["splines"] == before["splines"]
    for index in range(len(before["nodes"])):
        if index != 6:
            assert changed["nodes"][index] == before["nodes"][index]


def test_color_factory_record_cannot_change_unrequested_alpha_or_rgb():
    before = mesh("baseline")
    color = deepcopy(before["nodes"][0]["color"])
    color["rgb"][0] += 1
    with pytest.raises(ValueError, match="native"):
        edit_mesh_nodes(before, [{"row": 0, "column": 0, "rgb": [40, 110, 190]}], {(0, 0): color})
