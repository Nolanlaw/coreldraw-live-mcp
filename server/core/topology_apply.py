"""Native mutations."""
from __future__ import annotations

from .topology_geometry import node_topology_state
from .topology_guards import preflight_node_topology
from .topology_models import _normalize_op, resolve_node, resolve_segment, resolve_subpath
from .topology_verify import verify_node_topology
from typing import Any


def delete_node(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    node = resolve_node(shape, op_dict["subpath_index"], op_dict["node_index"])
    node.Delete()
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def add_node_on_segment(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    seg = resolve_segment(shape, op_dict["subpath_index"], op_dict["segment_index"])
    offset = op_dict.get("offset", 0.5)
    seg.AddNodeAt(Offset=offset, OffsetType=2)  # cdrParamSegmentOffset = 2
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def break_node(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    node = resolve_node(shape, op_dict["subpath_index"], op_dict["node_index"])
    node.BreakApart()
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def join_endpoints(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    node1 = resolve_node(shape, op_dict["subpath_index"], op_dict["node_index"])
    target_pi = op_dict.get("target_subpath_index", op_dict["subpath_index"])
    node2 = resolve_node(shape, target_pi, op_dict["target_node_index"])
    node1.JoinWith(node2)
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def reverse_subpath(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    sub = resolve_subpath(shape, op_dict["subpath_index"])
    sub.ReverseDirection()
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def set_subpath_closed(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    sub = resolve_subpath(shape, op_dict["subpath_index"])
    sub.Closed = bool(op_dict.get("closed", True))
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def fillet_node(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    node = resolve_node(shape, op_dict["subpath_index"], op_dict["node_index"])
    radius = op_dict["radius_mm"] / geo.factor
    combine = bool(op_dict.get("combine_smooth_segments", True))
    ret = node.Fillet(Radius=radius, CombineSmoothSegments=combine)
    if ret is False:
        raise RuntimeError(f"Fillet failed: node {op_dict['node_index']} could not be filleted with radius {radius}")
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def chamfer_node(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    op_dict = _normalize_op(op)
    preflight_node_topology(shape, op_dict, geo)
    before = node_topology_state(shape, geo, read_curve)
    node = resolve_node(shape, op_dict["subpath_index"], op_dict["node_index"])
    dist_a = op_dict["distance_a_mm"] / geo.factor
    dist_b = (op_dict.get("distance_b_mm") or op_dict["distance_a_mm"]) / geo.factor
    combine = bool(op_dict.get("combine_smooth_segments", True))
    ret = node.Chamfer(DistanceA=dist_a, DistanceB=dist_b, CombineSmoothSegments=combine)
    if ret is False:
        raise RuntimeError(f"Chamfer failed: node {op_dict['node_index']} could not be chamfered")
    after = node_topology_state(shape, geo, read_curve)
    return verify_node_topology(before, after, op_dict, geo)


def apply_node_topology(shape: Any, op: Any, geo: Any, read_curve: Any) -> dict[str, Any]:
    """Unified dispatcher for all native node topology and subpath operations."""
    op_dict = _normalize_op(op)
    op_name = op_dict.get("op", "")

    dispatch_table = {
        "curve.node_delete": delete_node,
        "node_delete": delete_node,
        "curve.segment_add_node": add_node_on_segment,
        "curve.node_add_on_segment": add_node_on_segment,
        "segment_add_node": add_node_on_segment,
        "curve.node_break": break_node,
        "node_break": break_node,
        "curve.nodes_join": join_endpoints,
        "curve.subpaths_join": join_endpoints,
        "nodes_join": join_endpoints,
        "curve.subpath_reverse": reverse_subpath,
        "subpath_reverse": reverse_subpath,
        "curve.subpath_set_closed": set_subpath_closed,
        "curve.subpath_close": set_subpath_closed,
        "subpath_set_closed": set_subpath_closed,
        "curve.node_fillet": fillet_node,
        "node_fillet": fillet_node,
        "curve.node_chamfer": chamfer_node,
        "node_chamfer": chamfer_node,
    }

    handler = dispatch_table.get(op_name)
    if not handler:
        raise ValueError(f"Unknown node topology operation: {op_name}")

    return handler(shape, op_dict, geo, read_curve)
