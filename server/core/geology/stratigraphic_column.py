"""Compatibility surface for core.geology.stratigraphic_column."""
from __future__ import annotations

import sys
import types
from . import column_scale as _column_scale
from . import column_headers as _column_headers
from . import column_beds as _column_beds
from . import column_labels as _column_labels
import math
import numpy as np
from .column_labels import build_stratigraphic_column_plan
from .column_scale import (
    CHINESE_LITHOLOGY_ALIASES, DEFAULT_LITHOLOGY_COLORS, GRAIN_SIZE_WIDTH_FACTORS, _LITHOLOGY_MATCHES,
    _column_widths, _ruler_steps, _thin_bed_labels, get_lithology_color, get_profile_width_factor,
)
from .layout_avoidance import resolve_1d_vertical_labels
from .models import GeologyBatchPlan, StratigraphicColumnConfig, StratigraphicUnit
from .plan_builder import GeologyPlanBuilder
from dataclasses import asdict


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _column_scale,
                _column_headers,
                _column_beds,
                _column_labels,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
