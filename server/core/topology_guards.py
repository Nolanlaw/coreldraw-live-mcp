"""Edit preconditions."""
from __future__ import annotations

from .topology_models import _normalize_op, resolve_node, resolve_segment, resolve_subpath
from core.contract_base import Target
from typing import Any


def _guard_join(shape, op_dict, pi, sub):
    ni = op_dict.get("node_index")
    target_pi = op_dict.get("target_subpath_index", pi)
    target_ni = op_dict.get("target_node_index")
    if ni is None or target_ni is None:
        raise ValueError("node_index and target_node_index must both be provided")
    node1 = resolve_node(shape, pi, ni)
    target_sub = resolve_subpath(shape, target_pi)
    node2 = resolve_node(shape, target_pi, target_ni)
    if pi == target_pi and ni == target_ni:
        raise ValueError("Cannot join a node with itself")
    if bool(sub.Closed) or bool(target_sub.Closed):
        raise ValueError("Both nodes to join must belong to open subpaths")
    if not (ni == 1 or ni == int(sub.Nodes.Count) or getattr(node1, "IsEnding", False)):
        raise ValueError(f"Source node {ni} is an interior node; join requires an endpoint")
    if not (target_ni == 1 or target_ni == int(target_sub.Nodes.Count) or getattr(node2, "IsEnding", False)):
        raise ValueError(f"Target node {target_ni} is an interior node; join requires an endpoint")


def _guard_corner(shape, op_dict, pi, sub):
    op_name = op_dict["op"]
    if op_name in {"curve.node_fillet", "node_fillet"}:
        ni = op_dict.get("node_index")
        if ni is None or ni < 1:
            raise ValueError("node_index must be >= 1")
        node = resolve_node(shape, pi, ni)
        if int(getattr(node, "Type", 0)) != 0:
            raise ValueError(f"Fillet requires a cusp node (type 0); node {ni} has type {getattr(node, 'Type', None)}")
        radius = op_dict.get("radius_mm", 0.0)
        if radius <= 0:
            raise ValueError(f"radius_mm must be positive: {radius}")

    elif op_name in {"curve.node_chamfer", "node_chamfer"}:
        ni = op_dict.get("node_index")
        if ni is None or ni < 1:
            raise ValueError("node_index must be >= 1")
        node = resolve_node(shape, pi, ni)
        if int(getattr(node, "Type", 0)) != 0:
            raise ValueError(f"Chamfer requires a cusp node (type 0); node {ni} has type {getattr(node, 'Type', None)}")
        dist_a = op_dict.get("distance_a_mm", 0.0)
        if dist_a <= 0:
            raise ValueError(f"distance_a_mm must be positive: {dist_a}")
        dist_b = op_dict.get("distance_b_mm")
        if dist_b is not None and dist_b <= 0:
            raise ValueError(f"distance_b_mm must be positive: {dist_b}")

    if op_name in {'curve.node_fillet','curve.node_chamfer'}:
        ni=op_dict['node_index'];count=int(sub.Nodes.Count)
        if not sub.Closed and ni in {1,count}:raise ValueError('Corner operation requires two incident segments')
        previous=ni-1 if ni>1 else int(sub.Segments.Count)
        if any(int(sub.Segments(i).Type) not in {0,1} for i in (previous,ni)):
            raise ValueError('Corner operation requires native line or cubic incident segments')


def preflight_node_topology(shape: Any, op: Any, geo: Any = None) -> bool:
    """Validate operation arguments against native curve structure without mutation."""
    op_dict = _normalize_op(op)
    op_name = op_dict.get("op", "")

    if hasattr(shape, "Type") and int(shape.Type) != 3:  # 3 == cdrCurveShape
        raise ValueError("Target shape is not a curve")

    pi = op_dict.get("subpath_index", 1)
    sub = resolve_subpath(shape, pi)

    if op_name in {"curve.node_delete", "node_delete"}:
        ni = op_dict.get("node_index")
        if ni is None or ni < 1:
            raise ValueError("node_index must be >= 1")
        resolve_node(shape, pi, ni)
        node_count = int(sub.Nodes.Count)
        if bool(sub.Closed) and node_count <= 3:
            raise ValueError(f"Closed subpath {pi} requires at least 4 nodes to delete without degenerate collapse")
        if not bool(sub.Closed) and node_count <= 2:
            raise ValueError(f"Open subpath {pi} requires at least 3 nodes to delete without degenerate collapse")

    elif op_name in {"curve.segment_add_node", "curve.node_add_on_segment", "segment_add_node"}:
        si = op_dict.get("segment_index")
        if si is None or si < 1:
            raise ValueError("segment_index must be >= 1")
        resolve_segment(shape, pi, si)
        offset = op_dict.get("offset", 0.5)
        if not 0.0 < offset < 1.0:
            raise ValueError(f"offset {offset} must be between 0.0 and 1.0")

    elif op_name in {"curve.node_break", "node_break"}:
        ni = op_dict.get("node_index")
        if ni is None or ni < 1:
            raise ValueError("node_index must be >= 1")
        node = resolve_node(shape, pi, ni)
        if not bool(sub.Closed) and (ni == 1 or ni == int(sub.Nodes.Count) or getattr(node, "IsEnding", False)):
            raise ValueError(f"Cannot break an already open endpoint at node_index {ni}")

    elif op_name in {"curve.nodes_join", "curve.subpaths_join", "nodes_join"}:
        _guard_join(shape, op_dict, pi, sub)

    elif op_name in {"curve.subpath_reverse", "subpath_reverse"}:
        pass

    elif op_name in {"curve.subpath_set_closed", "curve.subpath_close", "subpath_set_closed"}:
        target_closed = bool(op_dict.get("closed", True))
        if bool(sub.Closed) == target_closed:
            raise ValueError(f"Subpath {pi} is already in requested closed state ({target_closed})")
        if target_closed and int(sub.Nodes.Count) < 2:
            raise ValueError(f"Subpath {pi} requires at least 2 nodes to close")

    elif op_name in {"curve.node_fillet", "node_fillet", "curve.node_chamfer", "node_chamfer"}:
        _guard_corner(shape, op_dict, pi, sub)
    else:
        raise ValueError(f"Unsupported node topology operation: {op_name}")
    return True
