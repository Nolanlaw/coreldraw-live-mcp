"""Models, subpath and node addressing."""
from __future__ import annotations

from core.contract_base import Target
from pydantic import Field
from typing import Any, Literal


class NodeDelete(Target):
    op: Literal["curve.node_delete"] = "curve.node_delete"
    subpath_index: int = Field(default=1, ge=1)
    node_index: int = Field(ge=1)


class SegmentAddNode(Target):
    op: Literal["curve.segment_add_node"] = "curve.segment_add_node"
    subpath_index: int = Field(default=1, ge=1)
    segment_index: int = Field(ge=1)
    offset: float = Field(default=0.5, gt=0.0, lt=1.0)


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
