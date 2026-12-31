# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compatibility bindings for shapes tools."""

import sys
import types
from tools import shape_lookup, shape_create, shape_transform, shape_arrange, shape_selection

from core.connection import get_connection
from core.models import ToolResult
from core.coordinates import top_left_to_corel_bounds
from tools.shape_lookup import (
    _static_id, _shape_matches, _create_shape_range, _find_shape, _shape_info, find_shape_by_name,
    _ALIGN_DIRECTIONS, _Z_ORDER_ACTIONS, _CDR_MILLIMETER, _get_shape_bounds, _get_page_size,
)
from tools.shape_create import create_rectangle, create_ellipse, create_line, import_svg, import_image
from tools.shape_transform import (
    set_shape_size, set_shape_position, _BOOLEAN_OPS, boolean_operation, convert_to_curves, group_shapes,
    set_z_order, delete_shape, rotate_shape, ungroup_shapes, scale_shape,
)
from tools.shape_arrange import align_shapes, distribute_shapes
from tools.shape_selection import select_shapes, powerclip

_CHILDREN = (
    shape_lookup, shape_create, shape_transform, shape_arrange, shape_selection,
)


class _FacadeModule(types.ModuleType):
    """Keep the historical patch points shared by all implementation modules."""

    def __setattr__(self, name, value):
        if not name.startswith("__"):
            for child in _CHILDREN:
                if name in vars(child):
                    setattr(child, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
