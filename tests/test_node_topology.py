"""Focused unit and verification tests for native local node topology operations.

Tests cover:
1. Pydantic operation model validation and discriminators.
2. Preflight validation of target curve, subpaths, and node/segment indices.
3. Pure readback verification (before/after states):
   - curve.node_delete
   - curve.segment_add_node
   - curve.node_break
   - curve.nodes_join
   - curve.subpath_reverse
   - curve.subpath_set_closed
   - curve.node_fillet
   - curve.node_chamfer
4. Preservation guards rejecting no-op and foreign/unselected subpath mutations.
5. Mock COM dispatch verifying exact CorelDRAW v21 COM interaction contracts.
"""
import sys
import json
import math
from copy import deepcopy
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from core.node_topology import (
    NodeDelete,
    SegmentAddNode,
    NodeBreak,
    NodesJoin,
    SubPathReverse,
    SubPathSetClosed,
    NodeFillet,
    NodeChamfer,
    preflight_node_topology,
    verify_node_topology,
    apply_node_topology,
)


TRANSITIONS_PATH = (
    Path(__file__).resolve().parent / 'fixtures' / 'node_native_transitions.json'
)


class DummyGeo:
    factor = 1.0

    def public_point(self, x, y):
        return float(x), float(y)

    def point(self, x, y):
        return float(x), float(y)


def make_sample_curve_state():
    """Produce a multi-subpath readback state matching operations._curve_readback format."""
    return [
        {
            "closed": False,
            "nodes": [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0)],
            "node_info": [
                {"index": 1, "type": 0},
                {"index": 2, "type": 0},
                {"index": 3, "type": 0},
                {"index": 4, "type": 0},
            ],
            "segments": [
                {"type": 0},
                {"type": 1, "StartingControlPoint": (12.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
                {"type": 0},
            ],
        },
        {
            "closed": True,
            "nodes": [(100.0, 100.0), (120.0, 100.0), (120.0, 120.0), (100.0, 120.0)],
            "node_info": [
                {"index": 1, "type": 0},
                {"index": 2, "type": 0},
                {"index": 3, "type": 0},
                {"index": 4, "type": 0},
            ],
            "segments": [
                {"type": 0},
                {"type": 0},
                {"type": 0},
                {"type": 0},
            ],
        },
    ]


def test_operation_models_validation():
    op_del = NodeDelete(target="s1", subpath_index=1, node_index=2)
    assert op_del.op == "curve.node_delete"
    assert op_del.subpath_index == 1
    assert op_del.node_index == 2

    op_add = SegmentAddNode(target="s1", subpath_index=1, segment_index=2, offset=0.25)
    assert op_add.op == "curve.segment_add_node"
    assert op_add.offset == 0.25

    op_break = NodeBreak(target="s1", subpath_index=1, node_index=3)
    assert op_break.op == "curve.node_break"

    op_join = NodesJoin(target="s1", subpath_index=1, node_index=4, target_subpath_index=2, target_node_index=1)
    assert op_join.op == "curve.nodes_join"
    assert op_join.target_subpath_index == 2

    op_rev = SubPathReverse(target="s1", subpath_index=1)
    assert op_rev.op == "curve.subpath_reverse"

    op_close = SubPathSetClosed(target="s1", subpath_index=1, closed=True)
    assert op_close.op == "curve.subpath_set_closed"
    assert op_close.closed is True

    op_fillet = NodeFillet(target="s1", subpath_index=1, node_index=2, radius_mm=3.5)
    assert op_fillet.op == "curve.node_fillet"
    assert op_fillet.radius_mm == 3.5

    op_chamfer = NodeChamfer(target="s1", subpath_index=1, node_index=2, distance_a_mm=2.0)
    assert op_chamfer.op == "curve.node_chamfer"
    assert op_chamfer.distance_b_mm is None

    with pytest.raises(ValueError):
        NodeDelete(target="s1", subpath_index=0, node_index=1)
    with pytest.raises(ValueError):
        SegmentAddNode(target="s1", subpath_index=1, segment_index=1, offset=1.5)
    with pytest.raises(ValueError):
        NodeFillet(target="s1", subpath_index=1, node_index=1, radius_mm=-1.0)
    with pytest.raises(ValueError):
        NodeChamfer(target="s1", subpath_index=1, node_index=1, distance_a_mm=0.0)


def test_node_delete_verification_and_preservation():
    before = make_sample_curve_state()
    after = deepcopy(before)
    after[0]["nodes"] = [(0.0, 0.0), (20.0, 0.0), (30.0, 0.0)]
    after[0]["node_info"] = [
        {"index": 1, "type": 0},
        {"index": 2, "type": 0},
        {"index": 3, "type": 0},
    ]
    after[0]["segments"] = [
        {"type": 1, "StartingControlPoint": (5.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
        {"type": 0},
    ]
    op = {"op": "curve.node_delete", "subpath_index": 1, "node_index": 2}
    proof = verify_node_topology(before, after, op, DummyGeo())
    assert proof["op"] == "curve.node_delete"
    assert proof["subpath_index"] == 1
    assert proof["deleted_node_index"] == 2
    assert proof["before_node_count"] == 4
    assert proof["after_node_count"] == 3
    assert proof["unselected_subpaths_preserved"] == 1

    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_node_topology(before, before, op, DummyGeo())

    corrupt_after = deepcopy(after)
    corrupt_after[1]["nodes"][0] = (999.0, 100.0)
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: unselected subpath"):
        verify_node_topology(before, corrupt_after, op, DummyGeo())

    corrupt_after2 = deepcopy(after)
    corrupt_after2[0]["nodes"].append((40.0, 0.0))
    corrupt_after2[0]["node_info"].append({"index": 4, "type": 0})
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED"):
        verify_node_topology(before, corrupt_after2, op, DummyGeo())

    # Regression: rejection of corrupted non-adjacent segment controls
    corrupt_seg = deepcopy(after)
    # Segment 2 in after was unaffected segment 3 in before; corrupt its type or control point
    corrupt_seg[0]["segments"][1] = {
        "type": 1,
        "StartingControlPoint": (22.0, 1.0),
        "EndingControlPoint": (28.0, 1.0),
    }
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: non-adjacent segment"):
        verify_node_topology(before, corrupt_seg, op, DummyGeo())

    # Regression: 1e-5-mm precision violation rejection on unaffected node
    corrupt_prec = deepcopy(after)
    # Node 1 was (0.0, 0.0); drift by 2e-5 mm
    corrupt_prec[0]["nodes"][0] = (0.00002, 0.0)
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        verify_node_topology(before, corrupt_prec, op, DummyGeo())


def test_segment_add_node_verification_and_preservation():
    before = make_sample_curve_state()
    after = deepcopy(before)
    after[0]["nodes"] = [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0)]
    after[0]["node_info"] = [
        {"index": 1, "type": 0},
        {"index": 2, "type": 0},
        {"index": 3, "type": 0},
        {"index": 4, "type": 0},
        {"index": 5, "type": 0},
    ]
    after[0]["segments"] = [
        {"type": 0},
        {"type": 0},
        {"type": 1, "StartingControlPoint": (12.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
        {"type": 0},
    ]
    op = {"op": "curve.segment_add_node", "subpath_index": 1, "segment_index": 1, "offset": 0.5}
    proof = verify_node_topology(before, after, op, DummyGeo())
    assert proof["op"] == "curve.segment_add_node"
    assert proof["subpath_index"] == 1
    assert proof["inserted_node_index"] == 2
    assert proof["after_node_count"] == 5
    assert proof["inserted_point_mm"] == (5.0, 0.0)
    assert proof["unselected_subpaths_preserved"] == 1

    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_node_topology(before, before, op, DummyGeo())

    corrupt = deepcopy(after)
    corrupt[1]["closed"] = False
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        verify_node_topology(before, corrupt, op, DummyGeo())

    # Regression: rejection of wrong inserted point on line segment
    corrupt_pt = deepcopy(after)
    corrupt_pt[0]["nodes"][1] = (6.0, 0.0)  # offset was 0.5 between 0 and 10 -> must be 5.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: inserted node position mismatch"):
        verify_node_topology(before, corrupt_pt, op, DummyGeo())

    # Regression: de Casteljau cubic subdivision verification on segment 2
    # Segment 2 connects (10, 0) to (20, 0) with controls (12, 5) and (18, 5)
    # Split at t = 0.5:
    # p0=(10,0), p1=(12,5), p2=(18,5), p3=(20,0)
    # p01=(11, 2.5), p12=(15, 5.0), p23=(19, 2.5)
    # p012=(13, 3.75), p123=(17, 3.75)
    # p0123=(15, 3.75)
    cubic_op = {"op": "curve.segment_add_node", "subpath_index": 1, "segment_index": 2, "offset": 0.5}
    after_cubic = deepcopy(before)
    after_cubic[0]["nodes"] = [(0.0, 0.0), (10.0, 0.0), (15.0, 3.75), (20.0, 0.0), (30.0, 0.0)]
    after_cubic[0]["node_info"] = [{"index": i + 1, "type": 0} for i in range(5)]
    after_cubic[0]["segments"] = [
        {"type": 0},
        {"type": 1, "StartingControlPoint": (11.0, 2.5), "EndingControlPoint": (13.0, 3.75)},
        {"type": 1, "StartingControlPoint": (17.0, 3.75), "EndingControlPoint": (19.0, 2.5)},
        {"type": 0},
    ]
    proof_cubic = verify_node_topology(before, after_cubic, cubic_op, DummyGeo())
    assert proof_cubic["inserted_point_mm"] == (15.0, 3.75)

    # Regression: wrong cubic split controls rejected
    corrupt_split_ctrl = deepcopy(after_cubic)
    corrupt_split_ctrl[0]["segments"][1]["EndingControlPoint"] = (13.0, 9.99)
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: split segment controls mismatch"):
        verify_node_topology(before, corrupt_split_ctrl, cubic_op, DummyGeo())

    # Regression: corrupted non-adjacent controls on segment 1 or 4 rejected
    corrupt_nonadj = deepcopy(after_cubic)
    corrupt_nonadj[0]["segments"][0] = {
        "type": 1,
        "StartingControlPoint": (1.0, 2.0),
        "EndingControlPoint": (3.0, 4.0),
    }
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: non-adjacent segment"):
        verify_node_topology(before, corrupt_nonadj, cubic_op, DummyGeo())


def test_node_break_verification_closed_and_open():
    before = make_sample_curve_state()
    after_closed = deepcopy(before)
    after_closed[1]["closed"] = False
    after_closed[1]["nodes"] = [
        (120.0, 120.0), (100.0, 120.0), (100.0, 100.0), (120.0, 100.0), (120.0, 120.0)
    ]
    after_closed[1]["node_info"] = [{"index": i + 1, "type": 0} for i in range(5)]
    after_closed[1]["segments"] = [{"type": 0} for _ in range(4)]
    op1 = {"op": "curve.node_break", "subpath_index": 2, "node_index": 3}
    proof1 = verify_node_topology(before, after_closed, op1, DummyGeo())
    assert proof1["op"] == "curve.node_break"
    assert proof1["subpath_index"] == 2
    assert proof1["was_closed"] is True
    assert proof1["now_closed"] is False
    assert proof1["unselected_subpaths_preserved"] == 1

    after_open = [
        {
            "closed": False,
            "nodes": [(0.0, 0.0), (10.0, 0.0)],
            "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}],
            "segments": [{"type": 0}],
        },
        {
            "closed": False,
            "nodes": [(10.0, 0.0), (20.0, 0.0), (30.0, 0.0)],
            "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}, {"index": 3, "type": 0}],
            "segments": [
                {"type": 1, "StartingControlPoint": (12.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
                {"type": 0},
            ],
        },
        deepcopy(before[1]),
    ]
    op2 = {"op": "curve.node_break", "subpath_index": 1, "node_index": 2}
    proof2 = verify_node_topology(before, after_open, op2, DummyGeo())
    assert proof2["op"] == "curve.node_break"
    assert proof2["was_closed"] is False
    assert proof2["subpaths_count_after"] == 3
    assert proof2["unselected_subpaths_preserved"] == 1

    # Regression: arbitrary selected-path changes on break_closed rejected
    corrupt_break_closed = deepcopy(after_closed)
    corrupt_break_closed[1]["nodes"][1] = (999.0, 999.0)
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before, corrupt_break_closed, op1, DummyGeo())

    # Regression: arbitrary selected-path changes on break_open rejected
    corrupt_break_open = deepcopy(after_open)
    corrupt_break_open[1]["segments"][0] = {"type": 0}  # was cubic bezier
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before, corrupt_break_open, op2, DummyGeo())


def test_nodes_join_verification_same_and_different_subpaths():
    before = make_sample_curve_state()
    after_close = deepcopy(before)
    after_close[0]["closed"] = True
    after_close[0]["segments"].append({"type": 0})
    op1 = {"op": "curve.nodes_join", "subpath_index": 1, "node_index": 4, "target_subpath_index": 1, "target_node_index": 1}
    proof1 = verify_node_topology(before, after_close, op1, DummyGeo())
    assert proof1["op"] == "curve.nodes_join"
    assert proof1["closed_same_subpath"] is True
    assert proof1["unselected_subpaths_preserved"] == 1

    before_two_open = [
        deepcopy(before[0]),
        {
            "closed": False,
            "nodes": [(30.0, 0.0), (40.0, 0.0)],
            "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}],
            "segments": [{"type": 0}],
        },
    ]
    after_merged = [
        {
            "closed": False,
            "nodes": [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0), (40.0, 0.0)],
            "node_info": [{"index": i + 1, "type": 0} for i in range(5)],
            "segments": deepcopy(before[0]["segments"]) + [{"type": 0}],
        }
    ]
    op2 = {"op": "curve.nodes_join", "subpath_index": 1, "node_index": 4, "target_subpath_index": 2, "target_node_index": 1}
    proof2 = verify_node_topology(before_two_open, after_merged, op2, DummyGeo())
    assert proof2["op"] == "curve.nodes_join"
    assert proof2["subpaths_count_after"] == 1
    assert proof2["closed_same_subpath"] is False

    # Regression: arbitrary interior changes on join_same rejected
    corrupt_join_same = deepcopy(after_close)
    corrupt_join_same[0]["nodes"][1] = (999.0, 999.0)
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before, corrupt_join_same, op1, DummyGeo())

    # Regression: arbitrary interior changes on join_different rejected
    corrupt_join_diff = deepcopy(after_merged)
    corrupt_join_diff[0]["segments"][1] = {"type": 0}  # was cubic
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before_two_open, corrupt_join_diff, op2, DummyGeo())


def test_subpath_reverse_verification():
    before = make_sample_curve_state()
    after = deepcopy(before)
    after[0]["nodes"] = list(reversed(before[0]["nodes"]))
    after[0]["node_info"] = [
        {"index": 1, "type": 0},
        {"index": 2, "type": 0},
        {"index": 3, "type": 0},
        {"index": 4, "type": 0},
    ]
    after[0]["segments"] = [
        {"type": 0},
        {"type": 1, "StartingControlPoint": (18.0, 5.0), "EndingControlPoint": (12.0, 5.0)},
        {"type": 0},
    ]
    op = {"op": "curve.subpath_reverse", "subpath_index": 1}
    proof = verify_node_topology(before, after, op, DummyGeo())
    assert proof["op"] == "curve.subpath_reverse"
    assert proof["subpath_index"] == 1
    assert proof["before_start_point"] == (0.0, 0.0)
    assert proof["after_start_point"] == (30.0, 0.0)
    assert proof["unselected_subpaths_preserved"] == 1

    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_node_topology(before, before, op, DummyGeo())

    # Regression: open reverse without swapping segment control points must be rejected
    corrupt_ctrl = deepcopy(after)
    corrupt_ctrl[0]["segments"][1] = {
        "type": 1,
        "StartingControlPoint": (12.0, 5.0),  # Not swapped!
        "EndingControlPoint": (18.0, 5.0),
    }
    with pytest.raises(RuntimeError, match="READBACK_FAILED: reversed segment controls do not match"):
        verify_node_topology(before, corrupt_ctrl, op, DummyGeo())

    # Regression: closed reverse with native preserved-start cyclic ordering
    # Subpath 2 in before is closed with nodes:
    # [(100, 100), (120, 100), (120, 120), (100, 120)]
    # Preserved-start reverse:
    # [(100, 100), (100, 120), (120, 120), (120, 100)]
    op_closed = {"op": "curve.subpath_reverse", "subpath_index": 2}
    after_closed_rev = deepcopy(before)
    after_closed_rev[1]["nodes"] = [
        (100.0, 100.0),
        (100.0, 120.0),
        (120.0, 120.0),
        (120.0, 100.0),
    ]
    after_closed_rev[1]["node_info"] = [{"index": i + 1, "type": 0} for i in range(4)]
    proof_closed = verify_node_topology(before, after_closed_rev, op_closed, DummyGeo())
    assert proof_closed["op"] == "curve.subpath_reverse"
    assert proof_closed["subpath_index"] == 2
    assert proof_closed["reversed_nodes_count"] == 4


def test_subpath_set_closed_verification():
    before = make_sample_curve_state()
    after = deepcopy(before)
    after[0]["closed"] = True
    after[0]["segments"].append({"type": 0})
    op = {"op": "curve.subpath_set_closed", "subpath_index": 1, "closed": True}
    proof = verify_node_topology(before, after, op, DummyGeo())
    assert proof["op"] == "curve.subpath_set_closed"
    assert proof["subpath_index"] == 1
    assert proof["before_closed"] is False
    assert proof["after_closed"] is True
    assert proof["unselected_subpaths_preserved"] == 1

    op_noop = {"op": "curve.subpath_set_closed", "subpath_index": 2, "closed": True}
    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_node_topology(before, before, op_noop, DummyGeo())

    # Regression: arbitrary node/segment changes on close rejected
    corrupt_close = deepcopy(after)
    corrupt_close[0]["nodes"][1] = (999.0, 999.0)
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before, corrupt_close, op, DummyGeo())

    # Open closed path verification and regression
    op_open = {"op": "curve.subpath_set_closed", "subpath_index": 2, "closed": False}
    after_opened = deepcopy(before)
    after_opened[1]["closed"] = False
    # Native open duplicates start node at end:
    after_opened[1]["nodes"] = [
        (100.0, 100.0),
        (120.0, 100.0),
        (120.0, 120.0),
        (100.0, 120.0),
        (100.0, 100.0),
    ]
    after_opened[1]["node_info"] = [{"index": i + 1, "type": 0} for i in range(5)]
    proof_opened = verify_node_topology(before, after_opened, op_open, DummyGeo())
    assert proof_opened["after_closed"] is False

    corrupt_opened = deepcopy(after_opened)
    corrupt_opened[1]["segments"][0] = {"type": 1, "StartingControlPoint": (1, 1), "EndingControlPoint": (2, 2)}
    with pytest.raises(RuntimeError, match="PATH_MUTATION_FAILED"):
        verify_node_topology(before, corrupt_opened, op_open, DummyGeo())


def test_corner_controls_and_request_precision():
    cases=json.loads(TRANSITIONS_PATH.read_text(encoding='utf8'))['cases']
    case=cases['fillet'];bad=deepcopy(case['after'])
    bad[0]['segments'][1]['StartingControlPoint'][0]+=0.25
    with pytest.raises(RuntimeError,match='GEOMETRY_FAILED'):
        verify_node_topology(case['before'],bad,case['op'])
    wrong=deepcopy(case['op']);wrong['radius_mm']+=0.01
    with pytest.raises(RuntimeError,match='GEOMETRY_FAILED'):
        verify_node_topology(case['before'],case['after'],wrong)
    case=cases['chamfer'];bad=deepcopy(case['after'])
    bad[0]['nodes'][1]=[103,20]  # same distance, wrong leg
    with pytest.raises(RuntimeError,match='GEOMETRY_FAILED'):
        verify_node_topology(case['before'],bad,case['op'])


def test_fillet_and_chamfer_verification():
    before = make_sample_curve_state()
    after_chamfer = deepcopy(before)
    after_chamfer[1]["nodes"] = [
        (100.0, 100.0),
        (118.0, 100.0),
        (120.0, 102.0),
        (120.0, 120.0),
        (100.0, 120.0),
    ]
    after_chamfer[1]["node_info"] = [{"index": i + 1, "type": 0} for i in range(5)]
    after_chamfer[1]["segments"] = [
        {"type": 0},
        {"type": 0},
        {"type": 0},
        {"type": 0},
        {"type": 0},
    ]
    op_chamfer = {
        "op": "curve.node_chamfer",
        "subpath_index": 2,
        "node_index": 2,
        "distance_a_mm": 2.0,
    }
    proof_ch = verify_node_topology(before, after_chamfer, op_chamfer, DummyGeo())
    assert proof_ch["op"] == "curve.node_chamfer"
    assert proof_ch["node_index"] == 2
    assert proof_ch["after_node_count"] == 5
    assert proof_ch["unselected_subpaths_preserved"] == 1
    assert "actual_distance_a_mm" in proof_ch
    assert abs(proof_ch["actual_distance_a_mm"] - 2.0) < 1e-4

    # Regression: wrong requested chamfer distance rejected
    wrong_op_chamfer = deepcopy(op_chamfer)
    wrong_op_chamfer["distance_a_mm"] = 10.0  # actual was 2.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: chamfer distance mismatch"):
        verify_node_topology(before, after_chamfer, wrong_op_chamfer, DummyGeo())

    after_fillet = deepcopy(before)
    after_fillet[1]["nodes"] = [
        (100.0, 100.0),
        (117.0, 100.0),
        (120.0, 103.0),
        (120.0, 120.0),
        (100.0, 120.0),
    ]
    after_fillet[1]["node_info"] = [{"index": i + 1, "type": 0} for i in range(5)]
    after_fillet[1]["segments"] = [
        {"type": 0},
        {"type": 1, "StartingControlPoint": (118.65685425, 100.0), "EndingControlPoint": (120.0, 101.34314575)},
        {"type": 0},
        {"type": 0},
        {"type": 0},
    ]
    op_fillet = {
        "op": "curve.node_fillet",
        "subpath_index": 2,
        "node_index": 2,
        "radius_mm": 3.0,
    }
    proof_fl = verify_node_topology(before, after_fillet, op_fillet, DummyGeo())
    assert proof_fl["op"] == "curve.node_fillet"
    assert proof_fl["after_node_count"] == 5
    assert proof_fl["unselected_subpaths_preserved"] == 1
    assert "actual_radius_mm" in proof_fl
    assert abs(proof_fl["actual_radius_mm"] - 3.0) < 1e-3

    # Regression: wrong requested fillet radius rejected
    wrong_op_fillet = deepcopy(op_fillet)
    wrong_op_fillet["radius_mm"] = 9.0  # actual was 3.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: fillet radius mismatch"):
        verify_node_topology(before, after_fillet, wrong_op_fillet, DummyGeo())

    # Regression: non-adjacent segments corrupted during fillet/chamfer rejected
    corrupt_fillet_seg = deepcopy(after_fillet)
    corrupt_fillet_seg[1]["segments"][3] = {
        "type": 1,
        "StartingControlPoint": (110.0, 110.0),
        "EndingControlPoint": (110.0, 115.0),
    }
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: non-adjacent segment"):
        verify_node_topology(before, corrupt_fillet_seg, op_fillet, DummyGeo())


def test_all_12_native_transitions_pass():
    """Verify that all 12 native transitions collected from CorelDRAW pass verify_node_topology."""
    if not TRANSITIONS_PATH.exists():
        pytest.skip(f"Transitions file not found: {TRANSITIONS_PATH}")

    with open(TRANSITIONS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    cases = data.get("cases", {})
    assert len(cases) == 12, f"Expected 12 cases, found {len(cases)}"

    geo = DummyGeo()
    for name, case in cases.items():
        before = case["before"]
        after = case["after"]
        op = case["op"]
        proof = verify_node_topology(before, after, op, geo)
        assert isinstance(proof, dict), f"Case {name} did not return a valid proof"
        assert "op" in proof, f"Case {name} proof missing 'op'"
        assert proof["unselected_subpaths_preserved"] >= 0


class MockCOMNode:
    def __init__(self, x, y, ntype=0, index=1):
        self.PositionX = float(x)
        self.PositionY = float(y)
        self.Type = int(ntype)
        self.Index = int(index)
        self.IsEnding = False
        self.deleted = False

    def Delete(self):
        self.deleted = True

    def BreakApart(self):
        pass

    def JoinWith(self, target):
        pass

    def Fillet(self, Radius=1.0, CombineSmoothSegments=True):
        return True

    def Chamfer(self, DistanceA=1.0, DistanceB=1.0, CombineSmoothSegments=True):
        return True


class MockCOMSegment:
    def __init__(self, seg_type=0, index=1, start_node=None, end_node=None):
        self.Type = int(seg_type)
        self.Index = int(index)
        self.StartNode = start_node
        self.EndNode = end_node
        self.StartingControlPointX = None
        self.StartingControlPointY = None
        self.EndingControlPointX = None
        self.EndingControlPointY = None

    def AddNodeAt(self, Offset=0.5, OffsetType=2):
        return MockCOMNode(5.0, 0.0)


class MockCOMSubPath:
    def __init__(self, nodes, closed=False, index=1):
        self.Closed = closed
        self.Index = index
        self._nodes = [MockCOMNode(x, y, index=i + 1) for i, (x, y) in enumerate(nodes)]
        self._update_endings()
        self._segments = [MockCOMSegment(index=i + 1) for i in range(len(nodes) - (0 if closed else 1))]

    def _update_endings(self):
        for i, n in enumerate(self._nodes):
            n.IsEnding = not self.Closed and (i == 0 or i == len(self._nodes) - 1)

    @property
    def Nodes(self):
        class NodesColl:
            def __init__(coll, nodes):
                coll._n = nodes
                coll.Count = len(nodes)
            def __call__(coll, idx):
                return coll._n[idx - 1]
            def __iter__(coll):
                return iter(coll._n)
        return NodesColl(self._nodes)

    @property
    def Segments(self):
        class SegsColl:
            def __init__(coll, segs):
                coll._s = segs
                coll.Count = len(segs)
            def __call__(coll, idx):
                return coll._s[idx - 1]
            def __iter__(coll):
                return iter(coll._s)
        return SegsColl(self._segments)

    def ReverseDirection(self):
        self._nodes.reverse()
        for i, n in enumerate(self._nodes):
            n.Index = i + 1


class MockCOMCurve:
    def __init__(self, subpaths):
        self._subpaths = subpaths

    @property
    def SubPaths(self):
        class SubPathsColl:
            def __init__(coll, subs):
                coll._subs = subs
                coll.Count = len(subs)
            def __call__(coll, idx):
                return coll._subs[idx - 1]
            def __iter__(coll):
                return iter(coll._subs)
        return SubPathsColl(self._subpaths)


class MockCOMShape:
    def __init__(self, subpaths):
        self.Type = 3  # cdrCurveShape
        self.Curve = MockCOMCurve(subpaths)


def test_mock_com_preflight():
    sub1 = MockCOMSubPath([(0, 0), (10, 0), (20, 0)], closed=False, index=1)
    sub2 = MockCOMSubPath([(100, 100), (120, 100), (120, 120), (100, 120)], closed=True, index=2)
    shape = MockCOMShape([sub1, sub2])

    assert preflight_node_topology(shape, {"op": "curve.node_delete", "subpath_index": 1, "node_index": 2}) is True
    assert preflight_node_topology(shape, {"op": "curve.segment_add_node", "subpath_index": 1, "segment_index": 1, "offset": 0.5}) is True
    assert preflight_node_topology(shape, {"op": "curve.subpath_reverse", "subpath_index": 1}) is True
    assert preflight_node_topology(shape, {"op": "curve.subpath_set_closed", "subpath_index": 1, "closed": True}) is True

    with pytest.raises(ValueError, match="subpath_index"):
        preflight_node_topology(shape, {"op": "curve.node_delete", "subpath_index": 5, "node_index": 1})
    with pytest.raises(ValueError, match="node_index"):
        preflight_node_topology(shape, {"op": "curve.node_delete", "subpath_index": 1, "node_index": 10})
    with pytest.raises(ValueError, match="segment_index"):
        preflight_node_topology(shape, {"op": "curve.segment_add_node", "subpath_index": 1, "segment_index": 9})
    with pytest.raises(ValueError, match="already in requested closed state"):
        preflight_node_topology(shape, {"op": "curve.subpath_set_closed", "subpath_index": 2, "closed": True})


def test_apply_node_topology_with_mock_com():
    """Verify apply_node_topology dispatches all operations to mock COM and returns valid receipts."""
    sub1 = MockCOMSubPath([(0, 0), (10, 0), (20, 0), (30, 0)], closed=False, index=1)
    sub2 = MockCOMSubPath([(100, 100), (120, 100), (120, 120), (100, 120)], closed=True, index=2)
    shape = MockCOMShape([sub1, sub2])
    geo = DummyGeo()

    # 1. node delete
    del_calls = 0
    def mock_read_curve_del(sh, g):
        nonlocal del_calls
        del_calls += 1
        if del_calls == 1:
            return make_sample_curve_state()
        return [
            {
                "closed": False,
                "nodes": [(0.0, 0.0), (20.0, 0.0), (30.0, 0.0)],
                "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}, {"index": 3, "type": 0}],
                "segments": [{"type": 0}, {"type": 0}],
            },
            {
                "closed": True,
                "nodes": [(100.0, 100.0), (120.0, 100.0), (120.0, 120.0), (100.0, 120.0)],
                "node_info": [{"index": i + 1, "type": 0} for i in range(4)],
                "segments": [{"type": 0} for _ in range(4)],
            },
        ]

    receipt_del = apply_node_topology(
        shape,
        {"op": "curve.node_delete", "subpath_index": 1, "node_index": 2},
        geo,
        mock_read_curve_del,
    )
    assert receipt_del["op"] == "curve.node_delete"
    assert receipt_del["deleted_node_index"] == 2

    # 2. segment add node
    add_calls = 0
    def mock_read_curve_add(sh, g):
        nonlocal add_calls
        add_calls += 1
        if add_calls == 1:
            return make_sample_curve_state()
        return [
            {
                "closed": False,
                "nodes": [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0)],
                "node_info": [{"index": i + 1, "type": 0} for i in range(5)],
                "segments": [
                    {"type": 0},
                    {"type": 0},
                    {"type": 1, "StartingControlPoint": (12.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
                    {"type": 0},
                ],
            },
            {
                "closed": True,
                "nodes": [(100.0, 100.0), (120.0, 100.0), (120.0, 120.0), (100.0, 120.0)],
                "node_info": [{"index": i + 1, "type": 0} for i in range(4)],
                "segments": [{"type": 0} for _ in range(4)],
            },
        ]

    receipt_add = apply_node_topology(
        shape,
        {"op": "curve.segment_add_node", "subpath_index": 1, "segment_index": 1, "offset": 0.5},
        geo,
        mock_read_curve_add,
    )
    assert receipt_add["op"] == "curve.segment_add_node"
    assert receipt_add["inserted_node_index"] == 2

    # 3. subpath reverse
    rev_calls = 0
    def mock_read_curve_rev(sh, g):
        nonlocal rev_calls
        rev_calls += 1
        if rev_calls == 1:
            return make_sample_curve_state()
        return [
            {
                "closed": False,
                "nodes": [(30.0, 0.0), (20.0, 0.0), (10.0, 0.0), (0.0, 0.0)],
                "node_info": [{"index": i + 1, "type": 0} for i in range(4)],
                "segments": [
                    {"type": 0},
                    {"type": 1, "StartingControlPoint": (18.0, 5.0), "EndingControlPoint": (12.0, 5.0)},
                    {"type": 0},
                ],
            },
            {
                "closed": True,
                "nodes": [(100.0, 100.0), (120.0, 100.0), (120.0, 120.0), (100.0, 120.0)],
                "node_info": [{"index": i + 1, "type": 0} for i in range(4)],
                "segments": [{"type": 0} for _ in range(4)],
            },
        ]

    receipt_rev = apply_node_topology(
        shape,
        {"op": "curve.subpath_reverse", "subpath_index": 1},
        geo,
        mock_read_curve_rev,
    )
    assert receipt_rev["op"] == "curve.subpath_reverse"
    assert receipt_rev["after_start_point"] == (30.0, 0.0)


def test_preservation_failures_across_all_operations():
    """Verify preservation guards reject corrupted unselected subpaths across all ops."""
    before = make_sample_curve_state()
    geo = DummyGeo()

    # Corrupt unselected subpath 2
    corrupt_after = deepcopy(before)
    corrupt_after[1]["closed"] = False

    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        verify_node_topology(before, corrupt_after, {"op": "curve.subpath_reverse", "subpath_index": 1}, geo)

    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        verify_node_topology(before, corrupt_after, {"op": "curve.subpath_set_closed", "subpath_index": 1, "closed": True}, geo)

    after_open_split = [
        {
            "closed": False,
            "nodes": [(0.0, 0.0), (10.0, 0.0)],
            "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}],
            "segments": [{"type": 0}],
        },
        {
            "closed": False,
            "nodes": [(10.0, 0.0), (20.0, 0.0), (30.0, 0.0)],
            "node_info": [{"index": 1, "type": 0}, {"index": 2, "type": 0}, {"index": 3, "type": 0}],
            "segments": [
                {"type": 1, "StartingControlPoint": (12.0, 5.0), "EndingControlPoint": (18.0, 5.0)},
                {"type": 0},
            ],
        },
        deepcopy(before[1]),
    ]
    after_open_split[2]["closed"] = False
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        verify_node_topology(before, after_open_split, {"op": "curve.node_break", "subpath_index": 1, "node_index": 2}, geo)
