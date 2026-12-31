"""Compatibility surface for core.dimensions."""
from __future__ import annotations

import sys
import types
from . import dimension_models as _dimension_models
from . import dimension_readback as _dimension_readback
from . import dimension_apply as _dimension_apply
from . import dimension_proofs as _dimension_proofs
import math
from .dimension_apply import _apply_dimension, apply_dimension
from .dimension_models import (
    ANGULAR_FIELDS, ANGULAR_STYLE_UNITS, ANGULAR_UNITS, COMMON_FIELDS, CreateAngularDimension,
    CreateLinearDimension, DIMENSION_DETACH, DIMENSION_OPS, DetachDimension, DimensionAppearance,
    LINEAR_FIELDS, LINEAR_STYLE_UNITS, LINEAR_TYPES, LINEAR_UNITS, PLACEMENTS, PORTS, STYLES, STYLE_FIELDS,
    STYLE_PLACEMENTS, SetDimensionOptions, SnapReference, requested_style,
)
from .dimension_proofs import (
    _ANGULAR_LABELS, _LINEAR_LABELS, label_format_signature, verify_dimension_detach,
    verify_dimension_graph, verify_dimension_number, verify_dimension_requested,
)
from .dimension_readback import (
    _outline_state, _point_state, _scalars, guard_dimension_freeze, preflight_dimension, read_dimension,
)
from core.contract_base import Model, Target
from pydantic import Field, model_validator
from typing import Literal


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _dimension_models,
                _dimension_readback,
                _dimension_apply,
                _dimension_proofs,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
