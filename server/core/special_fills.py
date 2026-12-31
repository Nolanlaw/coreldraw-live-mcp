"""Compatibility surface for core.special_fills."""
from __future__ import annotations

import sys
import types
from . import fill_models as _fill_models
from . import fill_readback as _fill_readback
from . import fill_apply as _fill_apply
from . import fill_proofs as _fill_proofs
import math
from .fill_apply import apply_special_fill, preflight_special_fill
from .fill_models import (
    HatchFill, HatchLine, PostScriptFill, RGB, SPECIAL_FILL_OPS, TextureFill, TextureParameter,
    quantize_texture_rgb, quantize_texture_rgb_channel,
)
from .fill_proofs import _verify_hatch, _verify_postscript, _verify_texture, verify_special_fill
from .fill_readback import (
    _parameter_index, _parameter_type, _read_hatch, _read_postscript, _read_texture, _texture_parameters,
    read_special_fill,
)
from core.contract_base import Model, Target
from core.style_values import resolved_native_style
from pydantic import Field, StrictInt, model_validator
from typing import Annotated, Any, Literal


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _fill_models,
                _fill_readback,
                _fill_apply,
                _fill_proofs,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
