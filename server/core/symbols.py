"""Compatibility surface for core.symbols."""
from __future__ import annotations

import sys
import types
from . import symbol_models as _symbol_models
from . import symbol_library as _symbol_library
from . import symbol_define as _symbol_define
from . import symbol_instances as _symbol_instances
import math
from .symbol_define import apply_define_symbol, preflight_define_symbol
from .symbol_instances import (
    _resolve_target_layer, apply_create_symbol_instance, apply_detach_symbol, apply_symbol,
    preflight_create_symbol_instance, preflight_detach_symbol, preflight_symbol,
)
from .symbol_library import _find_definition, read_symbol_library, read_symbol_state
from .symbol_models import (
    CreateSymbolInstance, DefineSymbol, DetachSymbol, SYMBOL_OPERATIONS, SYMBOL_OP_NAMES,
    SymbolCreateInstance, SymbolDefine, SymbolDetach, _editable, _extract_nested_names, _get_shape_id,
    _normalize_op, _optional, _resolve_geometry,
)
from core.constants import cdr
from core.contract_base import Model, Target
from core.coordinates import PageGeometry
from pydantic import Field
from typing import Any, Literal


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _symbol_models,
                _symbol_library,
                _symbol_define,
                _symbol_instances,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
