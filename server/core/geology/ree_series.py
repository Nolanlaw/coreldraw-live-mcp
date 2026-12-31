"""Compatibility surface for core.geology.ree_series."""
from __future__ import annotations

import sys
import types
from . import ree_registry as _ree_registry
from . import ree_normalize as _ree_normalize
from . import ree_axes as _ree_axes
from . import ree_plot as _ree_plot
import colorsys
import hashlib
import json
import math
import numpy as np
from .models import GeologyBatchPlan, REESeriesConfig, SampleGeochem
from .plan_builder import GeologyPlanBuilder
from .ree_normalize import (
    _ANOMALIES, _ANOMALY_ELEMENTS, _anomaly_columns, _anomaly_matrix, _concentrations, _normalized_matrix,
    _numeric_samples, _records, calculate_anomalies, calculate_geochem_anomalies,
    calculate_geochem_anomalies_batch, normalize_geochem_series, normalize_sample, normalize_samples_batch,
)
from .ree_plot import (
    _MARKERS, _PALETTE, _add_marker, _sample_style, build_ree_series_plan, build_ree_spider_plan,
)
from .ree_registry import (
    CHONDRITE_BOYNTON84, CHONDRITE_MS95, CHONDRITE_MS95_REE, CHONDRITE_SM89, PM_SM89, PM_SM89_PLOTTING,
    PM_SM89_SPIDER, REE_ORDER, ReferenceModelRegistry, SPIDER_ORDER, _load_references, _reference,
    unit_conversion_factor,
)
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _ree_registry,
                _ree_normalize,
                _ree_axes,
                _ree_plot,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
