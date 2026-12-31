"""Compatibility surface for core.node_topology."""
from __future__ import annotations

import sys
import types
from . import topology_models as _topology_models
from . import topology_guards as _topology_guards
from . import topology_geometry as _topology_geometry
from . import topology_nodes as _topology_nodes
from . import topology_paths as _topology_paths
from . import topology_verify as _topology_verify
from . import topology_apply as _topology_apply
import math
from .topology_apply import (
    add_node_on_segment, apply_node_topology, break_node, chamfer_node, delete_node, fillet_node,
    join_endpoints, reverse_subpath, set_subpath_closed,
)
from .topology_geometry import (
    _assert_subpath_preserved, _cyclic_equal, _de_casteljau, _edges, _pt_close, _reversed_edges,
    _segments_equal, _subpath_signature, _verify_join, node_topology_state,
)
from .topology_guards import preflight_node_topology
from .topology_models import (
    CORNER_OP_NAMES, NODE_TOPOLOGY_OPERATIONS, NODE_TOPOLOGY_OP_NAMES, NodeBreak, NodeChamfer, NodeDelete,
    NodeFillet, NodesJoin, SegmentAddNode, SubPathReverse, SubPathSetClosed, _normalize_op,
    corner_parameters, resolve_node, resolve_segment, resolve_subpath,
)
from .topology_verify import verify_node_topology
from core.contract_base import Model, Target
from pydantic import Field
from typing import Annotated, Any, Literal


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _topology_models,
                _topology_guards,
                _topology_geometry,
                _topology_nodes,
                _topology_paths,
                _topology_verify,
                _topology_apply,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
