"""Native table geometry, content and operation-specific permissions."""

import sys
import types

import core.table_grid as _table_grid
import core.table_runs as _table_runs
import core.table_permissions as _table_permissions

from bisect import bisect_left, bisect_right
from copy import deepcopy
from collections import defaultdict
from itertools import accumulate
import math
from core.tables import TABLE_OP_NAMES, preflight_table
from core.flow_runs import (
    _contiguous_extent, _interval_row, _paired_intervals, _utf16_slice, rich_text_difference,
    same_rich_text, slice_runs,
)
from core.table_grid import (
    _require, _close, _bounds, _utf16_length, _shape_index, _grid, _same_except, _same_shape,
    _merged_cell,
)
from core.table_runs import (
    _flow, _sized_native_style, _story_slicer, _replacement_runs, _native_inserted_font_resolution, _text,
    _measurements, _mapped,
)
from core.table_permissions import table_patch_permissions

_PARTS = (
    _table_grid, _table_runs, _table_permissions,
)


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
