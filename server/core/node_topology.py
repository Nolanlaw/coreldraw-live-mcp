"""Native CorelDRAW local node topology and subpath operations.

Provides reusable native operations for:
- curve.node_delete: Deletes a selected node and merges adjacent segments.
- curve.segment_add_node: Adds a new node at a parametric offset on a segment.
- curve.node_break: Breaks a node (opening a closed path or splitting an open path).
- curve.nodes_join: Joins two open endpoints (closing a loop or joining two subpaths).
- curve.subpath_reverse: Reverses the direction and node order of a subpath.
- curve.subpath_set_closed: Closes or opens a subpath.
- curve.node_fillet: Creates a native tangent fillet on a cusp node.
- curve.node_chamfer: Creates a native chamfer on a cusp node.

Guarantees:
- 1-based local subpath, node, and segment indices.
- Exact local preservation: all unselected subpaths and non-adjacent segments are protected.
- Preflight validation without mutating host state.
- Rejection of no-op and foreign/unrelated mutations.
"""
from __future__ import annotations
import math
from typing import Annotated, Any, Literal
from pydantic import Field
from core.contract_base import Model, Target


class NodeDelete(Target):
    op: Literal["curve.node_delete"] = "curve.node_delete"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)


class SegmentAddNode(Target):
    op: Literal["curve.segment_add_node"] = "curve.segment_add_node"
    subpath_index: int = Field(default=1, ge=1)
    segment_index: int = Field(ge=1)
    offset: float = Field(default=0.5, ge=0.0, le=1.0)


class NodeBreak(Target):
    op: Literal["curve.node_break"] = "curve.node_break"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)


class NodesJoin(Target):
    op: Literal["curve.nodes_join"] = "curve.nodes_join"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)
    target_subpath_index: int = Field(default=1, ge=1)
    target_node_index: int = Field(ge=1)


class SubPathReverse(Target):
    op: Literal["curve.subpath_reverse"] = "curve.subpath_reverse"
    subpath_index: int = Field(default=1, ge=1)


class SubPathSetClosed(Target):
    op: Literal["curve.subpath_set_closed"] = "curve.subpath_set_closed"
    subpath_index: int = Field(default=1, ge=1)
    closed: bool = True


class NodeFillet(Target):
    op: Literal["curve.node_fillet"] = "curve.node_fillet"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)
    radius_mm: float = Field(gt=0)
    combine_smooth_segments: bool = True


class NodeChamfer(Target):
    op: Literal["curve.node_chamfer"] = "curve.node_chamfer"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)
    distance_a_mm: float = Field(gt=0)
    distance_b_mm: float | None = Field(default=None,gt=0)
    combine_smooth_segments: bool = True


NODE_TOPOLOGY_OPERATIONS = (
    NodeDelete,
    SegmentAddNode,
    NodeBreak,
    NodesJoin,
    SubPathReverse,
    SubPathSetClosed,
    NodeFillet,
    NodeChamfer,
)
NODE_TOPOLOGY_OP_NAMES=frozenset(cls.model_fields['op'].default for cls in NODE_TOPOLOGY_OPERATIONS)
CORNER_OP_NAMES=frozenset({'curve.node_fillet','curve.node_chamfer'})


def corner_parameters(op):
    """Keep the measured corner proof tied to the caller's requested operation."""
    value={key:op.get(key,1) for key in ('subpath_index','node_index')}
    value.update(op=op['op'],combine_smooth_segments=op.get('combine_smooth_segments',True))
    if op['op']=='curve.node_fillet':value['radius_mm']=op['radius_mm']
    else:
        value.update(distance_a_mm=op['distance_a_mm'],
                     distance_b_mm=op.get('distance_b_mm') or op['distance_a_mm'])
    return value


def _normalize_op(op: Any) -> dict[str, Any]:
    if hasattr(op, "model_dump"):
        return op.model_dump()
    if hasattr(op, "dict"):
        return op.dict()
    return dict(op)


def resolve_subpath(shape: Any, subpath_index: int) -> Any:
    paths = shape.Curve.SubPaths
    count = int(paths.Count)
    if subpath_index < 1 or subpath_index > count:
        raise ValueError(f"subpath_index {subpath_index} out of range (1..{count})")
    return paths(subpath_index)


def resolve_node(shape: Any, subpath_index: int, node_index: int) -> Any:
    sub = resolve_subpath(shape, subpath_index)
    count = int(sub.Nodes.Count)
    if node_index < 1 or node_index > count:
        raise ValueError(f"node_index {node_index} out of range (1..{count})")
    return sub.Nodes(node_index)


def resolve_segment(shape: Any, subpath_index: int, segment_index: int) -> Any:
    sub = resolve_subpath(shape, subpath_index)
    count = int(sub.Segments.Count)
    if segment_index < 1 or segment_index > count:
        raise ValueError(f"segment_index {segment_index} out of range (1..{count})")
    return sub.Segments(segment_index)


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
        if offset < 0.0 or offset > 1.0:
            raise ValueError(f"offset {offset} must be between 0.0 and 1.0")

    elif op_name in {"curve.node_break", "node_break"}:
        ni = op_dict.get("node_index")
        if ni is None or ni < 1:
            raise ValueError("node_index must be >= 1")
        node = resolve_node(shape, pi, ni)
        if not bool(sub.Closed) and (ni == 1 or ni == int(sub.Nodes.Count) or getattr(node, "IsEnding", False)):
            raise ValueError(f"Cannot break an already open endpoint at node_index {ni}")

    elif op_name in {"curve.nodes_join", "curve.subpaths_join", "nodes_join"}:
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

    elif op_name in {"curve.subpath_reverse", "subpath_reverse"}:
        pass

    elif op_name in {"curve.subpath_set_closed", "curve.subpath_close", "subpath_set_closed"}:
        target_closed = bool(op_dict.get("closed", True))
        if bool(sub.Closed) == target_closed:
            raise ValueError(f"Subpath {pi} is already in requested closed state ({target_closed})")
        if target_closed and int(sub.Nodes.Count) < 2:
            raise ValueError(f"Subpath {pi} requires at least 2 nodes to close")

    elif op_name in {"curve.node_fillet", "node_fillet"}:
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
    else:
        raise ValueError(f"Unsupported node topology operation: {op_name}")

    if op_name in {'curve.node_fillet','curve.node_chamfer'}:
        ni=op_dict['node_index'];count=int(sub.Nodes.Count)
        if not sub.Closed and ni in {1,count}:raise ValueError('Corner operation requires two incident segments')
        previous=ni-1 if ni>1 else int(sub.Segments.Count)
        if any(int(sub.Segments(i).Type) not in {0,1} for i in (previous,ni)):
            raise ValueError('Corner operation requires native line or cubic incident segments')

    return True


def node_topology_state(shape: Any, geo: Any, read_curve: Any) -> list[dict[str, Any]]:
    """Read full curve geometry and ensure node_info exists on all subpaths."""
    state = read_curve(shape, geo)
    for item, path in zip(state, shape.Curve.SubPaths):
        if "node_info" not in item:
            item["node_info"] = [{"index": int(n.Index), "type": int(n.Type)} for n in path.Nodes]
    return state


def _subpath_signature(sub: dict[str, Any]) -> dict[str, Any]:
    return {
        "closed": bool(sub.get("closed")),
        "nodes": [tuple(round(float(c), 5) for c in pt) for pt in sub.get("nodes", [])],
        "node_types": [int(n.get("type", 0)) for n in sub.get("node_info", [])],
        "segments": [
            {
                "type": int(s.get("type", 0)),
                **{
                    k: tuple(round(float(c), 5) for c in s[k])
                    for k in ("StartingControlPoint", "EndingControlPoint")
                    if k in s
                },
            }
            for s in sub.get("segments", [])
        ],
    }


def _assert_subpath_preserved(old_sub: dict[str, Any], new_sub: dict[str, Any], sub_label: str = "") -> None:
    old_sig = _subpath_signature(old_sub)
    new_sig = _subpath_signature(new_sub)
    if old_sig != new_sig:
        raise RuntimeError(f"PRESERVATION_FAILED: unselected subpath {sub_label} changed: old={old_sig}, new={new_sig}")


def _pt_close(p1: Any, p2: Any, tol: float = 1e-5) -> bool:
    return abs(float(p1[0]) - float(p2[0])) <= tol and abs(float(p1[1]) - float(p2[1])) <= tol


def _segments_equal(s1: dict[str, Any], s2: dict[str, Any], tol: float = 1e-5) -> bool:
    if int(s1.get("type", 0)) != int(s2.get("type", 0)):
        return False
    for cp in ("StartingControlPoint", "EndingControlPoint"):
        if (cp in s1) != (cp in s2):
            return False
        if cp in s1:
            if not _pt_close(s1[cp], s2[cp], tol=tol):
                return False
    return True


def _reverse_segment(seg: dict[str, Any]) -> dict[str, Any]:
    res = {"type": int(seg.get("type", 0))}
    if "EndingControlPoint" in seg:
        res["StartingControlPoint"] = tuple(seg["EndingControlPoint"])
    if "StartingControlPoint" in seg:
        res["EndingControlPoint"] = tuple(seg["StartingControlPoint"])
    return res


def _de_casteljau(p0: Any, p1: Any, p2: Any, p3: Any, t: float) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    def lerp(a: Any, b: Any) -> tuple[float, float]:
        return (float(a[0]) + (float(b[0]) - float(a[0])) * t, float(a[1]) + (float(b[1]) - float(a[1])) * t)

    p01 = lerp(p0, p1)
    p12 = lerp(p1, p2)
    p23 = lerp(p2, p3)
    p012 = lerp(p01, p12)
    p123 = lerp(p12, p23)
    p0123 = lerp(p012, p123)
    return p0123, p01, p012, p123, p23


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

    # --- 1. curve.node_delete ---
    if op_name in {"curve.node_delete", "node_delete"}:
        ni = op_dict["node_index"] - 1
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: node delete changed subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        old_sub, new_sub = before[pi], after[pi]
        if len(new_sub["nodes"]) != len(old_sub["nodes"]) - 1:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: node delete did not decrease node count by 1: "
                f"before={len(old_sub['nodes'])}, after={len(new_sub['nodes'])}"
            )
        if len(new_sub["segments"]) != len(old_sub["segments"]) - 1:
            raise RuntimeError(
                f"TOPOLOGY_FAILED: node delete did not decrease segment count by 1: "
                f"before={len(old_sub['segments'])}, after={len(new_sub['segments'])}"
            )
        # Verify unselected nodes in the target subpath with 1e-5 tolerance
        for k in range(ni):
            if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k], tol=1e-5):
                raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} prior to deleted node changed position")
        for k in range(ni, len(new_sub["nodes"])):
            if not _pt_close(old_sub["nodes"][k + 1], new_sub["nodes"][k], tol=1e-5):
                raise RuntimeError(f"PRESERVATION_FAILED: node {k+2} after deleted node changed position")
        # Protect non-adjacent segments
        if not old_sub.get("closed"):
            for k in range(ni - 1):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                    raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
            for k in range(ni + 1, len(old_sub["segments"])):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k - 1]):
                    raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
        else:
            for k in range(ni - 1):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                    raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
            for k in range(ni + 1, len(old_sub["segments"])):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k - 1]):
                    raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} corrupted")
        return {
            "op": "curve.node_delete",
            "subpath_index": pi + 1,
            "deleted_node_index": ni + 1,
            "before_node_count": len(old_sub["nodes"]),
            "after_node_count": len(new_sub["nodes"]),
            "unselected_subpaths_preserved": preserved,
        }

    # --- 2. curve.segment_add_node ---
    elif op_name in {"curve.segment_add_node", "curve.node_add_on_segment", "segment_add_node"}:
        si = op_dict["segment_index"] - 1
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: segment add node changed subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        old_sub, new_sub = before[pi], after[pi]
        if len(new_sub["nodes"]) != len(old_sub["nodes"]) + 1:
            raise RuntimeError("TOPOLOGY_FAILED: segment add node did not increase node count by 1")
        if len(new_sub["segments"]) != len(old_sub["segments"]) + 1:
            raise RuntimeError("TOPOLOGY_FAILED: segment add node did not increase segment count by 1")
        inserted_ni = si + 1
        inserted_pt = new_sub["nodes"][inserted_ni]
        for k in range(inserted_ni):
            if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k], tol=1e-5):
                raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} prior to inserted node changed position")
        for k in range(inserted_ni, len(old_sub["nodes"])):
            if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k + 1], tol=1e-5):
                raise RuntimeError(f"PRESERVATION_FAILED: node {k+1} after inserted node changed position")
        # Protect non-adjacent segments
        for k in range(si):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} prior to split corrupted")
        for k in range(si + 1, len(old_sub["segments"])):
            if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k + 1]):
                raise RuntimeError(f"PRESERVATION_FAILED: non-adjacent segment {k+1} after split corrupted")
        # Verify inserted node position and split segment controls
        old_seg = old_sub["segments"][si]
        p0 = old_sub["nodes"][si]
        p3 = old_sub["nodes"][(si + 1) % len(old_sub["nodes"])]
        offset = float(op_dict.get("offset", 0.5))
        if int(old_seg.get("type", 0)) == 0:
            exp_pt = (p0[0] + (p3[0] - p0[0]) * offset, p0[1] + (p3[1] - p0[1]) * offset)
            if not _pt_close(inserted_pt, exp_pt, tol=1e-3):
                raise RuntimeError(f"GEOMETRY_FAILED: inserted node position mismatch: expected {exp_pt}, actual {inserted_pt}")
        else:
            p1 = old_seg["StartingControlPoint"]
            p2 = old_seg["EndingControlPoint"]
            p0123, p01, p012, p123, p23 = _de_casteljau(p0, p1, p2, p3, offset)
            if not _pt_close(inserted_pt, p0123, tol=1e-3):
                raise RuntimeError(f"GEOMETRY_FAILED: inserted node position mismatch: expected {p0123}, actual {inserted_pt}")
            seg1 = new_sub["segments"][si]
            seg2 = new_sub["segments"][si + 1]
            if (
                int(seg1.get("type", 0)) != 1
                or not _pt_close(seg1.get("StartingControlPoint", (0, 0)), p01, tol=2e-4)
                or not _pt_close(seg1.get("EndingControlPoint", (0, 0)), p012, tol=2e-4)
            ):
                raise RuntimeError("GEOMETRY_FAILED: split segment controls mismatch on first split segment")
            if (
                int(seg2.get("type", 0)) != 1
                or not _pt_close(seg2.get("StartingControlPoint", (0, 0)), p123, tol=2e-4)
                or not _pt_close(seg2.get("EndingControlPoint", (0, 0)), p23, tol=2e-4)
            ):
                raise RuntimeError("GEOMETRY_FAILED: split segment controls mismatch on second split segment")
        return {
            "op": "curve.segment_add_node",
            "subpath_index": pi + 1,
            "segment_index": si + 1,
            "inserted_node_index": inserted_ni + 1,
            "inserted_point_mm": inserted_pt,
            "before_node_count": len(old_sub["nodes"]),
            "after_node_count": len(new_sub["nodes"]),
            "unselected_subpaths_preserved": preserved,
        }

    # --- 3. curve.node_break ---
    elif op_name in {"curve.node_break", "node_break"}:
        ni = op_dict["node_index"] - 1
        old_sub = before[pi]
        if old_sub["closed"]:
            if len(after) != len(before):
                raise RuntimeError("TOPOLOGY_FAILED: break on closed path should not change subpath count")
            preserved = 0
            for i in range(len(before)):
                if i != pi:
                    _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                    preserved += 1
            new_sub = after[pi]
            if new_sub["closed"]:
                raise RuntimeError("TOPOLOGY_FAILED: broken closed subpath did not open")
            n_old = len(old_sub["nodes"])
            exp_nodes = [old_sub["nodes"][(ni + k) % n_old] for k in range(n_old)] + [old_sub["nodes"][ni]]
            if len(new_sub["nodes"]) != len(exp_nodes):
                raise RuntimeError("PATH_MUTATION_FAILED: broken closed path node count mismatch")
            for k in range(len(exp_nodes)):
                if not _pt_close(new_sub["nodes"][k], exp_nodes[k], tol=1e-5):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: broken closed path node {k+1} mismatch")
            exp_segs = [old_sub["segments"][(ni + k) % n_old] for k in range(n_old)]
            if len(new_sub["segments"]) != len(exp_segs):
                raise RuntimeError("PATH_MUTATION_FAILED: broken closed path segment count mismatch")
            for k in range(len(exp_segs)):
                if not _segments_equal(new_sub["segments"][k], exp_segs[k]):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: broken closed path segment {k+1} mismatch")
            return {
                "op": "curve.node_break",
                "subpath_index": pi + 1,
                "node_index": ni + 1,
                "was_closed": True,
                "now_closed": False,
                "subpaths_count_after": len(after),
                "unselected_subpaths_preserved": preserved,
            }
        else:
            if len(after) != len(before) + 1:
                raise RuntimeError("TOPOLOGY_FAILED: break on open path should split into two subpaths")
            preserved = 0
            for i in range(pi):
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
            for i in range(pi + 1, len(before)):
                _assert_subpath_preserved(before[i], after[i + 1], f"{i+1}")
                preserved += 1
            sub_a, sub_b = after[pi], after[pi + 1]
            if sub_a.get("closed") or sub_b.get("closed"):
                raise RuntimeError("PATH_MUTATION_FAILED: split subpaths must both be open")
            exp_nodes_a = old_sub["nodes"][: ni + 1]
            exp_nodes_b = old_sub["nodes"][ni :]
            if len(sub_a["nodes"]) != len(exp_nodes_a) or any(
                not _pt_close(a, b, tol=1e-5) for a, b in zip(sub_a["nodes"], exp_nodes_a)
            ):
                raise RuntimeError("PATH_MUTATION_FAILED: split subpath A nodes mismatch")
            if len(sub_b["nodes"]) != len(exp_nodes_b) or any(
                not _pt_close(a, b, tol=1e-5) for a, b in zip(sub_b["nodes"], exp_nodes_b)
            ):
                raise RuntimeError("PATH_MUTATION_FAILED: split subpath B nodes mismatch")
            exp_segs_a = old_sub["segments"][:ni]
            exp_segs_b = old_sub["segments"][ni:]
            if len(sub_a["segments"]) != len(exp_segs_a) or any(
                not _segments_equal(a, b) for a, b in zip(sub_a["segments"], exp_segs_a)
            ):
                raise RuntimeError("PATH_MUTATION_FAILED: split subpath A segments mismatch")
            if len(sub_b["segments"]) != len(exp_segs_b) or any(
                not _segments_equal(a, b) for a, b in zip(sub_b["segments"], exp_segs_b)
            ):
                raise RuntimeError("PATH_MUTATION_FAILED: split subpath B segments mismatch")
            return {
                "op": "curve.node_break",
                "subpath_index": pi + 1,
                "node_index": ni + 1,
                "was_closed": False,
                "now_closed": False,
                "subpaths_count_after": len(after),
                "unselected_subpaths_preserved": preserved,
            }

    # --- 4. curve.nodes_join ---
    elif op_name in {"curve.nodes_join", "curve.subpaths_join", "nodes_join"}:
        target_pi = op_dict.get("target_subpath_index", pi + 1) - 1
        if pi == target_pi:
            if len(after) != len(before):
                raise RuntimeError("TOPOLOGY_FAILED: join on same subpath should not change subpath count")
            preserved = 0
            for i in range(len(before)):
                if i != pi:
                    _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                    preserved += 1
            if not after[pi]["closed"]:
                raise RuntimeError("TOPOLOGY_FAILED: join on same open subpath did not close the path")
            old_sub, new_sub = before[pi], after[pi]
            # Interior nodes and segments must be preserved
            n_old = len(old_sub["nodes"])
            for k in range(1, n_old - 1):
                if not _pt_close(old_sub["nodes"][k], new_sub["nodes"][k], tol=1e-5):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: join changed interior node {k+1}")
            for k in range(len(old_sub["segments"])):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k]):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: join changed interior segment {k+1}")
            return {
                "op": "curve.nodes_join",
                "subpath_index": pi + 1,
                "closed_same_subpath": True,
                "subpaths_count_after": len(after),
                "unselected_subpaths_preserved": preserved,
            }
        else:
            if len(after) != len(before) - 1:
                raise RuntimeError("TOPOLOGY_FAILED: join between different subpaths should merge them")
            preserved = 0
            after_sigs = [_subpath_signature(s) for s in after]
            for i in range(len(before)):
                if i not in {pi, target_pi}:
                    old_sig = _subpath_signature(before[i])
                    if old_sig not in after_sigs:
                        raise RuntimeError(f"PRESERVATION_FAILED: unselected subpath {i+1} not preserved in after state")
                    preserved += 1
            # Merged subpath is the one that is not an unselected subpath
            merged_candidates = [s for s in after if _subpath_signature(s) not in [old_sig for j, old_sig in enumerate([_subpath_signature(before[k]) for k in range(len(before))]) if j not in {pi, target_pi}]]
            merged_sub = merged_candidates[0] if merged_candidates else after[0]
            # Verify that original segments from both subpaths are intact in merged_sub
            for seg in before[pi]["segments"]:
                if not any(_segments_equal(seg, m_seg) for m_seg in merged_sub["segments"]):
                    raise RuntimeError("PATH_MUTATION_FAILED: original segment from source subpath missing in merged subpath")
            for seg in before[target_pi]["segments"]:
                if not any(_segments_equal(seg, m_seg) for m_seg in merged_sub["segments"]):
                    raise RuntimeError("PATH_MUTATION_FAILED: original segment from target subpath missing in merged subpath")
            return {
                "op": "curve.nodes_join",
                "subpath_index": pi + 1,
                "target_subpath_index": target_pi + 1,
                "closed_same_subpath": False,
                "subpaths_count_after": len(after),
                "unselected_subpaths_preserved": preserved,
            }

    # --- 5. curve.subpath_reverse ---
    elif op_name in {"curve.subpath_reverse", "subpath_reverse"}:
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: reverse direction changed subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        old_sub, new_sub = before[pi], after[pi]
        if len(new_sub["nodes"]) != len(old_sub["nodes"]):
            raise RuntimeError("TOPOLOGY_FAILED: reverse changed node count")
        if not old_sub.get("closed"):
            exp_nodes = list(reversed(old_sub["nodes"]))
            for k in range(len(exp_nodes)):
                if not _pt_close(new_sub["nodes"][k], exp_nodes[k], tol=1e-5):
                    raise RuntimeError(f"READBACK_FAILED: reversed nodes do not match")
            exp_segs = [_reverse_segment(s) for s in reversed(old_sub["segments"])]
            for k in range(len(exp_segs)):
                if not _segments_equal(new_sub["segments"][k], exp_segs[k]):
                    raise RuntimeError("READBACK_FAILED: reversed segment controls do not match")
        else:
            opt1 = list(reversed(old_sub["nodes"]))
            opt2 = [old_sub["nodes"][0]] + list(reversed(old_sub["nodes"][1:]))
            match1 = len(new_sub["nodes"]) == len(opt1) and all(_pt_close(a, b, tol=1e-5) for a, b in zip(new_sub["nodes"], opt1))
            match2 = len(new_sub["nodes"]) == len(opt2) and all(_pt_close(a, b, tol=1e-5) for a, b in zip(new_sub["nodes"], opt2))
            if not (match1 or match2):
                raise RuntimeError("READBACK_FAILED: reversed nodes do not match")
            exp_segs = [_reverse_segment(s) for s in reversed(old_sub["segments"])]
            if not any(
                all(_segments_equal(new_sub["segments"][(k + shift) % len(exp_segs)], exp_segs[k]) for k in range(len(exp_segs)))
                for shift in range(len(exp_segs))
            ):
                raise RuntimeError("READBACK_FAILED: reversed segment controls do not match")
        return {
            "op": "curve.subpath_reverse",
            "subpath_index": pi + 1,
            "reversed_nodes_count": len(new_sub["nodes"]),
            "before_start_point": old_sub["nodes"][0],
            "after_start_point": new_sub["nodes"][0],
            "unselected_subpaths_preserved": preserved,
        }

    # --- 6. curve.subpath_set_closed ---
    elif op_name in {"curve.subpath_set_closed", "curve.subpath_close", "subpath_set_closed"}:
        target_closed = bool(op_dict.get("closed", True))
        if len(after) != len(before):
            raise RuntimeError("TOPOLOGY_FAILED: set closed changed subpath count")
        preserved = 0
        for i in range(len(before)):
            if i != pi:
                _assert_subpath_preserved(before[i], after[i], f"{i+1}")
                preserved += 1
        old_sub, new_sub = before[pi], after[pi]
        if new_sub["closed"] != target_closed:
            raise RuntimeError(f"READBACK_FAILED: subpath closed state is {new_sub['closed']}, expected {target_closed}")
        if target_closed:
            m = len(old_sub["nodes"])
            if len(new_sub["nodes"]) != m:
                raise RuntimeError("TOPOLOGY_FAILED: closing subpath changed node count")
            if len(new_sub["segments"]) != m:
                raise RuntimeError("TOPOLOGY_FAILED: closed subpath must have segment count equal to node count")
            matching_shift = None
            for s in range(m):
                if all(_pt_close(new_sub["nodes"][(k + s) % m], old_sub["nodes"][k], tol=1e-5) for k in range(m)):
                    matching_shift = s
                    break
            if matching_shift is None:
                raise RuntimeError("PATH_MUTATION_FAILED: closed subpath modified or rearranged nodes")
            for k in range(len(old_sub["segments"])):
                new_seg_idx = (k + matching_shift) % m
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][new_seg_idx], tol=1e-5):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: closed subpath modified segment {k+1}")
        else:
            exp_nodes = old_sub["nodes"] + [old_sub["nodes"][0]]
            for k in range(len(exp_nodes)):
                if not _pt_close(new_sub["nodes"][k], exp_nodes[k], tol=1e-5):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: opened subpath modified node {k+1}")
            for k in range(len(old_sub["segments"])):
                if not _segments_equal(old_sub["segments"][k], new_sub["segments"][k], tol=1e-5):
                    raise RuntimeError(f"PATH_MUTATION_FAILED: opened subpath modified segment {k+1}")
        return {
            "op": "curve.subpath_set_closed",
            "subpath_index": pi + 1,
            "before_closed": old_sub["closed"],
            "after_closed": new_sub["closed"],
            "unselected_subpaths_preserved": preserved,
        }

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
