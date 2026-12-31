"""Compatibility surface for core.effects."""
from __future__ import annotations

import sys
import types
from . import effect_readback as _effect_readback
from . import effect_edit as _effect_edit
from . import effect_proofs as _effect_proofs
import json
import math
from .effect_edit import edit_effect, selected_effect, separate_shadow
from .effect_proofs import (
    checked_effect_point, verify_baked_shape, verify_contour, verify_effect, verify_effect_edit,
    verify_lens_paint, verify_separated_shadow_part,
)
from .effect_readback import (
    BLEND_FIELDS, CONTOUR_FIELDS, CREATE_EFFECT_TYPES, DISTORTION_EDITS, DISTORTION_PROPERTIES,
    EFFECT_EDITS, EFFECT_LIFECYCLE, ENVELOPES, EXTRUDES, EXTRUDE_FIELDS, FEATHER_EDGES, FEATHER_TYPES,
    LENSES, SHADING, SHADOW_ENUMS, SHADOW_FIELDS, SHADOW_PROPERTIES, SHADOW_TYPES, _point, _values,
    read_effects,
)
from copy import deepcopy
from core.style_paint import color_matches
from core.style_values import BLENDS


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _effect_readback,
                _effect_edit,
                _effect_proofs,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
