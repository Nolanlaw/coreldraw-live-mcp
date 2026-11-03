"""Geological computation and editable CorelDRAW operation-plan backend.

This package provides pure-Python domain computation, normalization, and
validated CorelDRAW BATCH operation-plan generation for:
1. Geological rose diagrams (directional and axial azimuths)
2. Stratigraphic columns (real depth/thickness units and weathering profile)
3. REE & spider trace-element normalization series (preserving censoring/missingness)
4. Stereonet plane and pole projections (lower-hemisphere equal-area and equal-angle)
"""

__version__ = "0.1.0"

from .models import (
    AzimuthType,
    RoseDiagramConfig,
    StratigraphicUnit,
    StratigraphicColumnConfig,
    AnalyteValue,
    SampleGeochem,
    REESeriesConfig,
    StructuralFeature,
    StereonetConfig,
    GeologyBatchPlan,
)
from .rose_diagram import build_rose_diagram_plan, calculate_circular_stats
from .stratigraphic_column import build_stratigraphic_column_plan
from .ree_series import (
    build_ree_spider_plan,
    normalize_geochem_series,
    calculate_anomalies,
    CHONDRITE_MS95,
    PM_SM89,
)
from .stereonet import (
    build_stereonet_plan,
    plane_to_pole,
    great_circle_path,
    project_lower_hemisphere_equal_area,
    project_lower_hemisphere_equal_angle,
)
from .plan_builder import GeologyPlanBuilder

__all__ = [
    "AzimuthType",
    "RoseDiagramConfig",
    "StratigraphicUnit",
    "StratigraphicColumnConfig",
    "AnalyteValue",
    "SampleGeochem",
    "REESeriesConfig",
    "StructuralFeature",
    "StereonetConfig",
    "GeologyBatchPlan",
    "build_rose_diagram_plan",
    "calculate_circular_stats",
    "build_stratigraphic_column_plan",
    "build_ree_spider_plan",
    "normalize_geochem_series",
    "calculate_anomalies",
    "CHONDRITE_MS95",
    "PM_SM89",
    "build_stereonet_plan",
    "plane_to_pole",
    "great_circle_path",
    "project_lower_hemisphere_equal_area",
    "project_lower_hemisphere_equal_angle",
    "GeologyPlanBuilder",
]
