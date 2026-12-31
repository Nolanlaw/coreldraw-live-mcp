"""Common state, corner proof and routing."""
from __future__ import annotations

from .topology_geometry import _assert_subpath_preserved
from .topology_models import _normalize_op
from .topology_nodes import _prove_delete, _prove_split
from .topology_paths import _prove_break, _prove_closure, _prove_join_paths, _prove_reverse
from typing import Any


def verify_node_topology(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    op: Any,
    geo: Any = None,
) -> dict[str, Any]:
    """Verify before/after curve readback states against requested topology operation."""
    op_dict = _normalize_op(op)
    op_name = op_dict.get("op", "")
    pi = op_dict.get("subpath_index", 1) - 1

    if not before:
        raise RuntimeError("READBACK_FAILED: before state is empty")
    if not after:
        raise RuntimeError("READBACK_FAILED: after state is empty")

    # Global no-op check
    if before == after:
        raise RuntimeError("NO_OP_FAILED: topology operation produced no change in curve state")

    if op_name in {"curve.node_delete", "node_delete"}:
        return _prove_delete(before, after, op_dict, pi)
    elif op_name in {"curve.segment_add_node", "curve.node_add_on_segment", "segment_add_node"}:
        return _prove_split(before, after, op_dict, pi)
    elif op_name in {"curve.node_break", "node_break"}:
        return _prove_break(before, after, op_dict, pi)
    elif op_name in {"curve.nodes_join", "curve.subpaths_join", "nodes_join"}:
        return _prove_join_paths(before, after, op_dict, pi)
    elif op_name in {"curve.subpath_reverse", "subpath_reverse"}:
        return _prove_reverse(before, after, op_dict, pi)
    elif op_name in {"curve.subpath_set_closed", "curve.subpath_close", "subpath_set_closed"}:
        return _prove_closure(before, after, op_dict, pi)
    # Corner geometry uses independent trims and permits native multiple spans.
    elif op_name in {'curve.node_fillet','node_fillet','curve.node_chamfer','node_chamfer'}:
        from core.curved_corner_verification import verify_curved_corner
        ni=op_dict['node_index']-1
        if len(after)!=len(before):raise RuntimeError('TOPOLOGY_FAILED: corner changed subpath count')
        preserved=0
        for i in range(len(before)):
            if i!=pi:
                _assert_subpath_preserved(before[i],after[i],str(i+1))
                preserved+=1
        proof=verify_curved_corner(before[pi],after[pi],ni,op_dict)
        result={**proof,'subpath_index':pi+1,'node_index':ni+1,
                'after_node_count':len(after[pi]['nodes']),'unselected_subpaths_preserved':preserved}
        if 'fillet' in op_name:
            result.update(radius_mm=op_dict['radius_mm'],actual_radius_mm=proof['measured_radius_mm'])
        else:
            result.update(distance_a_mm=op_dict['distance_a_mm'],
                distance_b_mm=op_dict.get('distance_b_mm') or op_dict['distance_a_mm'],
                actual_distance_a_mm=proof['measured_distance_a_mm'],actual_distance_b_mm=proof['measured_distance_b_mm'])
        return result

    else:
        raise RuntimeError(f"Unknown operation: {op_name}")
