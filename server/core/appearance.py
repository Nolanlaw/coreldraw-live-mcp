"""Compatibility surface for core.appearance."""
from __future__ import annotations

import sys
import types
from . import style_values as _style_values
from . import style_native as _style_native
from . import style_runs as _style_runs
from . import style_paint as _style_paint
import json
import re
from .style_native import (
    read_control_range_paints, read_native_styles, text_paint_span, update_text_font_summary,
)
from .style_paint import (
    apply_gradient, apply_outline, apply_text_style, color_matches, read_gradient, style_field,
    verify_gradient,
)
from .style_runs import _paragraph_fallback_style, read_text_runs
from .style_values import (
    ALIGNMENTS, BLENDS, FONT_LINES, GRADIENTS, PARAGRAPH_DISTANCES, PARAGRAPH_FIELDS, TEXT_FIELDS,
    TEXT_ROUTING_FIELDS, TEXT_RUN_FIELDS, _resolved_native_style_reference, read_text_overflow,
    resolved_native_style,
)
from copy import deepcopy


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _style_values,
                _style_native,
                _style_runs,
                _style_paint,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
