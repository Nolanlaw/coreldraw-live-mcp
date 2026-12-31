"""Text-on-path contracts, native adapters and verification."""
from __future__ import annotations

import sys
import types

import core.path_models as _path_models
import core.path_readback as _path_readback
import core.path_preflight as _path_preflight
import core.path_mutation as _path_mutation
import core.path_proofs as _path_proofs

import math
from typing import Any, Literal
from pydantic import Field, model_validator
from core.contract_base import Model, Target
from core.path_models import (
    _normalize_distances, FitTextToPath, TextPathOptions, DetachTextFromPath, CDR_TEXT_ON_PATH,
    CDR_ARTISTIC_TEXT, CDR_ARTISTIC_FITTED_TEXT, CDR_PARAGRAPH_TEXT, CDR_TEXT_SHAPE, FittedOrientation,
    ORIENTATION_TO_NATIVE, NATIVE_TO_ORIENTATION, FittedPlacement, PLACEMENT_TO_NATIVE,
    NATIVE_TO_PLACEMENT, FittedQuadrant, QUADRANT_TO_NATIVE, NATIVE_TO_QUADRANT, FittedVertPlacement,
    VERT_PLACEMENT_TO_NATIVE, NATIVE_TO_VERT_PLACEMENT, TEXT_PATH_OPERATIONS, TEXT_PATH_OP_NAMES,
)
from core.path_readback import (
    _normalize_op, _get_shape_id, _get_geo_factor, find_text_on_path_effect, _path_closed,
    read_text_path_state,
)
from core.path_preflight import preflight_fit_to_path, preflight_path_options, preflight_detach_from_path
from core.path_mutation import _apply_options, apply_fit_to_path, apply_path_options, apply_detach_from_path
from core.path_proofs import (
    verify_fit_to_path, verify_path_options, verify_detach_from_path, verify_text_path_patch,
)

_PARTS = (
    _path_models, _path_readback, _path_preflight, _path_mutation, _path_proofs,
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
