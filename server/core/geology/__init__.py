"""Geological computation and editable CorelDRAW operation-plan backend.

This package provides pure-Python domain computation, normalization, and
validated CorelDRAW BATCH operation-plan generation for:
1. Geological rose diagrams (directional and axial azimuths)
2. Stratigraphic columns (real depth/thickness units and weathering profile)
3. REE & spider trace-element normalization series (preserving censoring/missingness)
4. Stereonet plane and pole projections (lower-hemisphere equal-area and equal-angle)
"""

from importlib import import_module

__version__ = "0.1.0"

_EXPORTS = {
    "AzimuthType": "models",
    "RoseDiagramConfig": "models",
    "StratigraphicUnit": "models",
    "StratigraphicColumnConfig": "models",
    "AnalyteValue": "models",
    "SampleGeochem": "models",
    "REESeriesConfig": "models",
    "StructuralFeature": "models",
    "StereonetConfig": "models",
    "GeologyBatchPlan": "models",
    "bin_azimuth_data": "rose_diagram",
    "bin_azimuths": "rose_diagram",
    "compute_rose_bins": "rose_diagram",
    "build_rose_diagram_plan": "rose_diagram",
    "calculate_circular_stats": "rose_diagram",
    "build_stratigraphic_column_plan": "stratigraphic_column",
    "ReferenceModelRegistry": "ree_series",
    "build_ree_series_plan": "ree_series",
    "build_ree_spider_plan": "ree_series",
    "normalize_sample": "ree_series",
    "normalize_geochem_series": "ree_series",
    "calculate_geochem_anomalies": "ree_series",
    "calculate_anomalies": "ree_series",
    "CHONDRITE_MS95": "ree_series",
    "CHONDRITE_SM89": "ree_series",
    "CHONDRITE_BOYNTON84": "ree_series",
    "PM_SM89": "ree_series",
    "PM_SM89_PLOTTING": "ree_series",
    "build_stereonet_plan": "stereonet",
    "plane_to_pole": "stereonet",
    "great_circle_path": "stereonet",
    "project_line_to_stereonet": "stereonet",
    "project_lower_hemisphere_equal_area": "stereonet",
    "project_lower_hemisphere_equal_angle": "stereonet",
    "GeologyPlanBuilder": "plan_builder",
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
