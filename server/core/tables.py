"""Native table operations, SDK binding and readback."""

import sys
import types

import core.table_models as _table_models
import core.table_binding as _table_binding
import core.table_readback as _table_readback
import core.table_mutation as _table_mutation

import math
from functools import lru_cache
from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Bounds, Model, Target, ParagraphText
from core.constants import SOURCE
from core.fonts import validate_native_text
from core.table_models import (
    CreateTable, CellTarget, SetTableCellText, InsertTableRow, DeleteTableRow, SetTableRowHeight,
    InsertTableColumn, DeleteTableColumn, SetTableColumnWidth, MergeTableCells, UnmergeTableCells,
    SplitTableCell, SetTableCellMargins, SetTableCellFill, SetTableCellAlignment, DistributeTableRows,
    DistributeTableColumns, TABLE_MODELS, TABLE_OP_NAMES,
)
from core.table_binding import _table_class, table_api, _items, _mm
from core.table_readback import read_table, read_table_graph
from core.table_mutation import preflight_table, apply_table

_PARTS = (
    _table_models, _table_binding, _table_readback, _table_mutation,
)
_BINDING_FILE = _table_binding.__file__
_FACADE_FILE = __file__


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if name == "__file__":
            _table_binding.__file__ = _BINDING_FILE if value == _FACADE_FILE else value
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
