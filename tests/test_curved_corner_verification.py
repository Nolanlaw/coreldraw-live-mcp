"""Tests for pure geometric curved corner verification.

Tests cover:
1. All 8 native CorelDRAW gold fixtures (open & closed first-corner wraps,
   curve-line, line-curve, curve-curve, multi-span fillets).
2. Negative perturbations (mutated controls, wrong radius/distance,
   swapped edges, non-adjacent corruption, wrong connector types,
   closure alteration, out-of-bounds indices, unsupported operations).
3. Independent analytic straight line-line fillet and chamfer cases.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import pytest

from core.curved_corner_verification import verify_curved_corner


@pytest.fixture(scope="module")
def native_fixtures() -> list[dict[str, Any]]:
    fixture_path = Path(__file__).parent / "fixtures" / "node-topology" / "native-curved-corners.json"
    with open(fixture_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["cases"]


# =============================================================================
# 1. Native CorelDRAW Gold Fixtures (8 Cases)
# =============================================================================


def test_native_gold_fillet_1(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 0: fillet-1 (curve-line, open, r=3mm)."""
    case = native_fixtures[0]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_fillet"
    assert proof["requested_radius_mm"] == 3.0
    assert proof["measured_radius_mm"] == pytest.approx(2.999759,abs=0.000001)
    assert proof["radial_bound_method"] == 'degree_six_Bernstein_subdivision'
    assert proof["connector_segment_count"] == 1
    assert proof["max_sampled_radial_error_mm"] < 0.003
    assert proof["center_offset_error_mm"] < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is None
    assert proof["tangent_alignment_in"] > 0.999
    assert proof["tangent_alignment_out"] > 0.999


def test_native_gold_fillet_2(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 1: fillet-2 (line-curve, open, r=3mm)."""
    case = native_fixtures[1]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_fillet"
    assert proof["requested_radius_mm"] == 3.0
    assert proof["connector_segment_count"] == 1
    assert proof["max_sampled_radial_error_mm"] < 0.003
    assert proof["center_offset_error_mm"] < 0.001
    assert proof["incoming_trim_t"] is None
    assert proof["outgoing_trim_t"] is not None
    assert proof["tangent_alignment_in"] > 0.999
    assert proof["tangent_alignment_out"] > 0.999


def test_native_gold_fillet_3(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 2: fillet-3 (curve-curve, open, r=3mm, multi-span: +2 nodes, 2 cubic spans)."""
    case = native_fixtures[2]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_fillet"
    assert proof["requested_radius_mm"] == 3.0
    assert proof["connector_segment_count"] == 2
    assert proof["max_sampled_radial_error_mm"] < 0.010
    assert proof["center_offset_error_mm"] < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is not None
    assert proof["radial_sample_count"] == 130
    assert proof["tangent_alignment_in"] > 0.999
    assert proof["tangent_alignment_out"] > 0.999


def test_native_gold_fillet_4(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 3: fillet-4 (curve-line, closed first-corner wrap ni=0, r=3mm)."""
    case = native_fixtures[3]
    ni = case["operation"]["node_index"] - 1
    assert ni == 0
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_fillet"
    assert proof["requested_radius_mm"] == 3.0
    assert proof["connector_segment_count"] == 1
    assert proof["max_sampled_radial_error_mm"] == pytest.approx(0.010276,abs=0.000001)
    assert proof["radial_bound_mm"] <= 0.015
    assert proof["center_offset_error_mm"] < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is None
    assert proof["tangent_alignment_in"] > 0.999
    assert proof["tangent_alignment_out"] > 0.999


def test_native_gold_chamfer_1(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 4: chamfer-1 (curve-line, open, da=4mm, db=6mm)."""
    case = native_fixtures[4]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_chamfer"
    assert proof["requested_distance_a_mm"] == 4.0
    assert proof["requested_distance_b_mm"] == 6.0
    assert abs(proof["measured_distance_a_mm"] - 4.0) < 0.001
    assert abs(proof["measured_distance_b_mm"] - 6.0) < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is None
    assert proof["connector_type"] == 0


def test_native_gold_chamfer_2(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 5: chamfer-2 (line-curve, open, da=4mm, db=6mm)."""
    case = native_fixtures[5]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_chamfer"
    assert proof["requested_distance_a_mm"] == 4.0
    assert proof["requested_distance_b_mm"] == 6.0
    assert abs(proof["measured_distance_a_mm"] - 4.0) < 0.001
    assert abs(proof["measured_distance_b_mm"] - 6.0) < 0.001
    assert proof["incoming_trim_t"] is None
    assert proof["outgoing_trim_t"] is not None
    assert proof["connector_type"] == 0


def test_native_gold_chamfer_3(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 6: chamfer-3 (curve-curve, open, da=4mm, db=6mm)."""
    case = native_fixtures[6]
    ni = case["operation"]["node_index"] - 1
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_chamfer"
    assert proof["requested_distance_a_mm"] == 4.0
    assert proof["requested_distance_b_mm"] == 6.0
    assert abs(proof["measured_distance_a_mm"] - 4.0) < 0.001
    assert abs(proof["measured_distance_b_mm"] - 6.0) < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is not None
    assert proof["connector_type"] == 0


def test_native_gold_chamfer_4(native_fixtures: list[dict[str, Any]]) -> None:
    """Case 7: chamfer-4 (curve-line, closed first-corner wrap ni=0, da=4mm, db=6mm)."""
    case = native_fixtures[7]
    ni = case["operation"]["node_index"] - 1
    assert ni == 0
    proof = verify_curved_corner(
        case["old_subpath"], case["new_subpath"], ni, case["operation"]
    )
    assert proof["op"] == "curve.node_chamfer"
    assert proof["requested_distance_a_mm"] == 4.0
    assert proof["requested_distance_b_mm"] == 6.0
    assert abs(proof["measured_distance_a_mm"] - 4.0) < 0.001
    assert abs(proof["measured_distance_b_mm"] - 6.0) < 0.001
    assert proof["incoming_trim_t"] is not None
    assert proof["outgoing_trim_t"] is None
    assert proof["connector_type"] == 0


# =============================================================================
# 2. Negative Perturbations (Strict Rejection Tests)
# =============================================================================


def test_reject_wrong_fillet_radius(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    op = dict(case["operation"])
    op["radius_mm"] = 5.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: fillet radius mismatch"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_negative_fillet_radius(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    op = dict(case["operation"])
    op["radius_mm"] = -3.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: non-positive fillet radius"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_wrong_chamfer_distance_a(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[4])
    op = dict(case["operation"])
    op["distance_a_mm"] = 5.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: chamfer distance A mismatch"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_wrong_chamfer_distance_b(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[4])
    op = dict(case["operation"])
    op["distance_b_mm"] = 7.0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: chamfer distance B mismatch"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_swapped_chamfer_distances(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[4])
    op = dict(case["operation"])
    op["distance_a_mm"], op["distance_b_mm"] = op["distance_b_mm"], op["distance_a_mm"]
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: chamfer distance A mismatch"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_mutated_trimmed_control_point(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    case["new_subpath"]["segments"][0]["StartingControlPoint"][0] += 0.05
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: incoming trimmed curve StartingControlPoint mismatch"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, case["operation"])


def test_reject_mutated_prior_node(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    case["new_subpath"]["nodes"][0][0] += 0.1
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: node 0 prior to corner changed position"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, case["operation"])


def test_reject_mutated_after_node(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    case["new_subpath"]["nodes"][3][0] += 0.1
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: node 2 after corner changed position"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, case["operation"])


def test_reject_mutated_nonadjacent_segment(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[3])  # closed triangle
    # segment 1 connects node 1 to node 2, non-adjacent to corner ni=0
    case["new_subpath"]["segments"][1]["type"] = 1
    case["new_subpath"]["segments"][1]["StartingControlPoint"] = [185.0, 90.0]
    case["new_subpath"]["segments"][1]["EndingControlPoint"] = [185.0, 110.0]
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED: non-adjacent segment .* corrupted"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 0, case["operation"])


def test_reject_wrong_connector_type_chamfer(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[4])
    case["new_subpath"]["segments"][1]["type"] = 1
    case["new_subpath"]["segments"][1]["StartingControlPoint"] = [60.0, 207.0]
    case["new_subpath"]["segments"][1]["EndingControlPoint"] = [63.0, 209.0]
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: chamfer connector is not a straight segment"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, case["operation"])


def test_reject_wrong_connector_type_fillet(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    case["new_subpath"]["segments"][1]["type"] = 0
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: fillet connector segment 1 lacks cubic arc"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, case["operation"])


def test_reject_changed_closure(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[3])
    case["new_subpath"]["closed"] = False
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: corner changed closure"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 0, case["operation"])


def test_reject_open_endpoint_corner(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED: cannot corner an endpoint of an open path"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 0, case["operation"])


def test_reject_out_of_bounds_node_index(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[3])  # closed 3 nodes
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED: node index 5 out of range"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 5, case["operation"])


def test_reject_unsupported_operation(native_fixtures: list[dict[str, Any]]) -> None:
    case = copy.deepcopy(native_fixtures[0])
    op = dict(case["operation"])
    op["op"] = "curve.node_break"
    with pytest.raises(RuntimeError, match="UNSUPPORTED_OPERATION: unknown operation 'curve.node_break'"):
        verify_curved_corner(case["old_subpath"], case["new_subpath"], 1, op)


def test_reject_degenerate_legs() -> None:
    # Incident leg with zero length
    old_sub = {
        "closed": False,
        "nodes": [[50.0, 50.0], [50.0, 50.0], [100.0, 50.0]],
        "segments": [{"type": 0}, {"type": 0}],
    }
    new_sub = {
        "closed": False,
        "nodes": [[50.0, 50.0], [50.0, 50.0], [60.0, 50.0], [100.0, 50.0]],
        "segments": [{"type": 0}, {"type": 0}, {"type": 0}],
    }
    op = {"op": "curve.node_chamfer", "distance_a_mm": 5.0, "distance_b_mm": 5.0}
    with pytest.raises(RuntimeError, match="GEOMETRY_FAILED: degenerate incoming leg"):
        verify_curved_corner(old_sub, new_sub, 1, op)


# =============================================================================
# 3. Independent Analytic Straight Line Cases
# =============================================================================


def test_analytic_straight_chamfer() -> None:
    """90-degree corner at [50, 50] with asymmetric distances da=10, db=15."""
    old_sub = {
        "closed": False,
        "nodes": [[0.0, 50.0], [50.0, 50.0], [50.0, 100.0]],
        "segments": [{"type": 0}, {"type": 0}],
    }
    new_sub = {
        "closed": False,
        "nodes": [[0.0, 50.0], [40.0, 50.0], [50.0, 65.0], [50.0, 100.0]],
        "segments": [{"type": 0}, {"type": 0}, {"type": 0}],
    }
    op = {
        "op": "curve.node_chamfer",
        "distance_a_mm": 10.0,
        "distance_b_mm": 15.0,
    }
    proof = verify_curved_corner(old_sub, new_sub, 1, op)
    assert proof["op"] == "curve.node_chamfer"
    assert proof["measured_distance_a_mm"] == 10.0
    assert proof["measured_distance_b_mm"] == 15.0
    assert proof["incoming_trim_t"] is None
    assert proof["outgoing_trim_t"] is None
    assert abs(proof["connector_length_mm"] - math.hypot(10.0, 15.0)) < 1e-5


def test_analytic_straight_fillet() -> None:
    """90-degree corner at [50, 50] with radius=10 circular fillet."""
    k = 4.0 / 3.0 * (math.sqrt(2.0) - 1.0) * 10.0  # ~5.5228475
    old_sub = {
        "closed": False,
        "nodes": [[0.0, 50.0], [50.0, 50.0], [50.0, 100.0]],
        "segments": [{"type": 0}, {"type": 0}],
    }
    new_sub = {
        "closed": False,
        "nodes": [[0.0, 50.0], [40.0, 50.0], [50.0, 60.0], [50.0, 100.0]],
        "segments": [
            {"type": 0},
            {
                "type": 1,
                "StartingControlPoint": [40.0 + k, 50.0],
                "EndingControlPoint": [50.0, 60.0 - k],
            },
            {"type": 0},
        ],
    }
    op = {"op": "curve.node_fillet", "radius_mm": 10.0}
    proof = verify_curved_corner(old_sub, new_sub, 1, op)
    assert proof["op"] == "curve.node_fillet"
    assert proof["requested_radius_mm"] == 10.0
    assert proof["measured_radius_mm"] == 10.0
    assert proof["center_offset_error_mm"] < 1e-6
    assert proof["fillet_center"] == [40.0, 60.0]
    assert proof["max_sampled_radial_error_mm"] < 0.003
    assert proof["tangent_alignment_in"] > 0.999
    assert proof["tangent_alignment_out"] > 0.999
