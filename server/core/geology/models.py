"""Domain data models and configurations for geological computations and plans."""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field, replace
from numbers import Integral, Real
from typing import Any, Literal


def _finite_dimensions(*values):
    try:
        valid = all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in values)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("Plot origins and dimensions must be finite numbers")


class AzimuthType(str, enum.Enum):
    """Type of directional measurement in structural and sedimentological geology."""
    DIRECTIONAL = "directional"  # Unidirectional vectors (e.g. paleocurrents, wind, striae: 0..360)
    AXIAL = "axial"              # Non-polar lines (e.g. joint strikes, fault strikes, fold axes: period 180)


def rose_bin_count(width: float, azimuth_type: AzimuthType) -> int:
    """Validate both periods before any histogram or data arrays are allocated."""
    kind = AzimuthType(azimuth_type)
    if isinstance(width, bool) or not isinstance(width, Real) or not 0.1 <= width <= 180:
        raise ValueError("Rose bin width must be between 0.1 and 180 degrees")
    count = round(360 / width)
    if count > 3600 or not math.isclose(count * width, 360, rel_tol=0, abs_tol=1e-10):
        raise ValueError("Rose bin width must divide 360 degrees into at most 3600 bins")
    if kind == AzimuthType.AXIAL and count % 2:
        raise ValueError("Axial bin width must divide 180 degrees")
    return count


@dataclass
class RoseDiagramConfig:
    """Parameters for geological rose diagram computation and layout."""
    origin_x: float = 80.0       # Center X in page top-left mm
    origin_y: float = 80.0       # Center Y in page top-left mm
    radius_mm: float = 50.0      # Maximum petal radius in mm
    bin_width_deg: float = 10.0  # Angular sector bin width (e.g. 10, 15, 20 degrees)
    azimuth_type: AzimuthType = AzimuthType.DIRECTIONAL
    proportional_to: Literal["frequency", "area"] = "frequency"
    num_grid_rings: int = 4      # Concentric percentage / count rings
    petal_fill_rgb: tuple[int, int, int] = (80, 140, 200)
    petal_outline_rgb: tuple[int, int, int] = (30, 60, 100)
    grid_color_rgb: tuple[int, int, int] = (190, 190, 190)
    title: str = "Rose Diagram"
    layer_prefix: str = "Geology_Rose"

    def __post_init__(self):
        _finite_dimensions(self.origin_x, self.origin_y, self.radius_mm)
        self.azimuth_type = AzimuthType(self.azimuth_type)
        rose_bin_count(self.bin_width_deg, self.azimuth_type)
        if (isinstance(self.num_grid_rings, bool) or not isinstance(self.num_grid_rings, Integral)
                or not 1 <= self.num_grid_rings <= 50):
            raise ValueError("Choose 1 to 50 rose grid rings")
        if self.radius_mm <= 0 or self.proportional_to not in ("frequency", "area"):
            raise ValueError("Invalid rose radius or radial scaling")


@dataclass
class StratigraphicUnit:
    """A single geological unit / stratum with depth, lithology, and profile details."""
    unit_id: str
    formation: str
    lithology: str
    top_depth: float
    bottom_depth: float
    thickness: float | None = None
    depth_unit: str = "m"
    grain_size_class: str | None = None  # e.g. "clay", "silt", "sand_fine", "sand_coarse", "conglomerate"
    weathering_resistance: float | None = None  # 0.2 to 1.0 profile offset
    description: str = ""
    fill_color_rgb: tuple[int, int, int] | None = None

    def __post_init__(self):
        if not all(math.isfinite(v) for v in (self.top_depth,self.bottom_depth)) or self.bottom_depth <= self.top_depth:
            raise ValueError(f"Unit {self.unit_id}: bottom_depth ({self.bottom_depth}) < top_depth ({self.top_depth})")
        computed_th = self.bottom_depth - self.top_depth
        if not math.isfinite(computed_th):
            raise ValueError("Unit thickness must be finite")
        if self.thickness is None:
            self.thickness = computed_th
        elif not math.isfinite(self.thickness) or self.thickness <= 0 or abs(self.thickness - computed_th) > 1e-4:
            raise ValueError(f"Unit {self.unit_id}: explicit thickness {self.thickness} != {computed_th}")
        if not self.unit_id.strip() or self.depth_unit not in ('m','ft'):
            raise ValueError('A stable unit ID and declared m or ft depth unit are required')
        if self.weathering_resistance is not None and not .2<=self.weathering_resistance<=1:
            raise ValueError('An explicitly supplied profile width factor must be0.2..1')


@dataclass
class StratigraphicColumnConfig:
    """Parameters for rendering an editable stratigraphic graphic log."""
    origin_x: float = 25.0
    origin_y: float = 30.0
    column_width_mm: float = 45.0
    scale_mm_per_unit: float = 8.0  # mm on page per depth unit (e.g. 8 mm/m)
    depth_unit: str = "m"
    show_ruler: bool = True
    ruler_tick_interval: float = 1.0
    show_header: bool = True
    header_height_mm: float = 14.0
    show_legend: bool = True
    title: str = "Stratigraphic Column"
    layer_prefix: str = "Geology_Strat"
    page_width_mm: float = 210.0
    page_height_mm: float = 297.0
    margin_mm: float = 10.0

    def __post_init__(self):
        _finite_dimensions(
            self.origin_x, self.origin_y, self.column_width_mm, self.scale_mm_per_unit,
            self.ruler_tick_interval, self.header_height_mm, self.page_width_mm, self.page_height_mm, self.margin_mm,
        )
        if self.depth_unit not in ('m','ft') or self.scale_mm_per_unit<=0 or self.ruler_tick_interval<=0:
            raise ValueError('Declare a positive depth scale and tick interval in m or ft')
        if self.margin_mm < 0 or 2 * self.margin_mm >= min(self.page_width_mm, self.page_height_mm):
            raise ValueError("Page margins must leave room for the column")
        if self.column_width_mm <= 0 or (self.show_header and self.header_height_mm < 13):
            raise ValueError("Use a positive log width and at least 13 mm for the title and headers")


_MISSING_ASSAYS = {"nan", "none", "na", "null", "-"}


@dataclass
class AnalyteValue:
    """Geochemical analyte concentration preserving detection limit, censoring and units."""
    value: float | None
    censored: bool = False
    detection_limit: float | None = None
    raw_str: str = ""
    unit: str | None = None

    def __post_init__(self):
        if not isinstance(self.censored, bool):
            raise ValueError("Assay censored must be a boolean")
        for number in (self.value, self.detection_limit):
            if number is not None and (isinstance(number, bool) or not isinstance(number, Real)
                                       or not math.isfinite(number)):
                raise ValueError("Assay values and detection limits must be finite numbers or missing")
        if self.censored != (self.detection_limit is not None):
            raise ValueError("A censored assay requires a detection limit and vice versa")
        if self.censored and (self.value is not None or self.detection_limit <= 0):
            raise ValueError("Censored assays need a positive limit and no exact concentration")
        if not isinstance(self.raw_str, str) or (self.unit is not None and not isinstance(self.unit, str)):
            raise ValueError("Raw assay text and units must be strings")
        label = self.raw_str.strip()
        if label.startswith("<"):
            if not self.censored or float(label[1:]) != self.detection_limit:
                raise ValueError("Raw censored assay disagrees with the explicit fields")
        elif label:
            try:
                measured = None if label.lower() in _MISSING_ASSAYS else float(label)
            except ValueError:
                # Preserve opaque lab annotations alongside explicit validated fields.
                return
            if self.censored or measured != self.value:
                raise ValueError("Raw assay disagrees with the explicit fields")

    @classmethod
    def parse(cls, raw: Any) -> AnalyteValue:
        """Use one validator for raw assays and explicit field dictionaries."""
        if isinstance(raw, dict):
            data = dict(raw)
            if "raw" in data:
                if "raw_str" in data:
                    raise ValueError("Supply raw or raw_str only once")
                data["raw_str"] = data.pop("raw")
            if "value" not in data and "raw_str" in data:
                label = data.pop("raw_str")
                if not isinstance(label, str) or data.keys() - {"unit"}:
                    raise ValueError("Supply either raw assay text or explicit assay fields")
                return replace(cls.parse(label), **data)
            if "value" not in data and data.get("censored") is True:
                data["value"] = None
            try:
                return cls(**data)
            except TypeError as exc:
                raise ValueError("Invalid explicit assay fields") from exc
        if raw is None:
            return cls(value=None, censored=False, raw_str="")
        if isinstance(raw,bool):raise ValueError('Boolean is not an assay concentration')
        if isinstance(raw, Real):
            if math.isnan(raw):
                return cls(value=None, censored=False, raw_str="NaN")
            value = float(raw)
            return cls(value=value, censored=False, raw_str=str(raw) if isinstance(raw, (int, float)) else str(value))
        if not isinstance(raw, str):
            raise ValueError("Use a number, raw text or explicit assay fields")
        s = raw.strip()
        if not s or s.lower() in _MISSING_ASSAYS:
            return cls(value=None, censored=False, raw_str=s)
        if s.startswith("<"):
            try:
                lim = float(s[1:].strip())
                return cls(value=None, censored=True, detection_limit=lim, raw_str=s)
            except ValueError:
                raise ValueError('Invalid censored assay: '+s)
        try:
            v = float(s)
            return cls(value=v, censored=False, raw_str=s)
        except ValueError:
            raise ValueError('Unrecognized assay concentration: '+s)

    def is_valid_positive(self) -> bool:
        """Scientific log transforms require strictly positive uncensored values."""
        return (self.value is not None) and (not self.censored) and (self.value > 0.0)


@dataclass
class SampleGeochem:
    """Geochemical assay for a single sample."""
    sample_id: str
    analytes: dict[str, AnalyteValue]
    unit: str = "ppm"  # "ppm", "ppb", "wt%"
    rock_type: str = ""
    stroke_rgb: tuple[int, int, int] = (40, 80, 160)
    marker_rgb: tuple[int, int, int] = (40, 80, 160)

    def __post_init__(self):
        if not self.sample_id.strip():raise ValueError('Every assay must retain its sample ID')
        self.analytes = {
            element: value if isinstance(value, AnalyteValue) else AnalyteValue.parse(value)
            for element, value in self.analytes.items()
        }


@dataclass
class REESeriesConfig:
    """Parameters for REE and multi-element spider normalized diagrams."""
    origin_x: float = 30.0
    origin_y: float = 30.0
    plot_width_mm: float = 130.0
    plot_height_mm: float = 85.0
    reference_model: str = "Chondrite_MS95"
    diagram_type: Literal["ree", "spider"] = "ree"
    log_min: float | None = None
    log_max: float | None = None
    show_legend: bool = True
    title: str | None = None
    layer_prefix: str = "Geology_REE"

    def __post_init__(self):
        _finite_dimensions(self.origin_x, self.origin_y, self.plot_width_mm, self.plot_height_mm)
        _finite_dimensions(*(v for v in (self.log_min, self.log_max) if v is not None))
        if self.title is None:
            self.title = "Multi-Element Spider Diagram" if self.diagram_type == "spider" else "REE Normalized Diagram"
        if self.diagram_type not in ('ree','spider') or self.plot_width_mm<=0 or self.plot_height_mm<=0:
            raise ValueError('Invalid geochemical diagram kind or dimensions')
        if self.log_min is not None and self.log_max is not None and self.log_min>=self.log_max:
            raise ValueError('The logarithmic axis maximum must exceed its minimum')


@dataclass
class StructuralFeature:
    """A planar or linear geological feature for stereonet projection."""
    feature_id: str
    feature_type: Literal["plane", "lineation", "pole"]
    strike: float | None = None         # Right-hand rule strike (0..360)
    dip: float | None = None            # Dip angle (0..90)
    dip_direction: float | None = None  # Dip direction (0..360)
    trend: float | None = None          # Trend / azimuth of line/pole (0..360)
    plunge: float | None = None         # Plunge of line/pole (0..90)
    label: str = ""
    stroke_rgb: tuple[int, int, int] = (50, 50, 50)
    marker_rgb: tuple[int, int, int] = (200, 50, 50)

    def __post_init__(self):
        if not self.feature_id.strip() or self.feature_type not in ('plane','lineation','pole'):
            raise ValueError('A structure needs its stable ID and known feature type')
        for key in ('strike','dip','dip_direction','trend','plunge'):
            v=getattr(self,key)
            if v is not None and not math.isfinite(v):raise ValueError('Structural angles must be finite')
        if self.dip is not None and not 0<=self.dip<=90:raise ValueError('Dip must be0..90')
        if self.plunge is not None and not 0<=self.plunge<=90:raise ValueError('Lower-hemisphere plunge must be0..90')
        if self.feature_type=='plane' and (self.dip is None or self.strike is None and self.dip_direction is None):
            raise ValueError('Plane needs dip and RHR strike or dip direction')
        if self.strike is not None and self.dip_direction is not None and abs((self.strike+90-self.dip_direction+180)%360-180)>1e-8:
            raise ValueError('RHR strike and supplied dip direction disagree')
        if self.feature_type in ('lineation','pole') and (self.trend is None or self.plunge is None):
            raise ValueError('A lineation or explicit pole needs trend and plunge')


@dataclass
class StereonetConfig:
    """Parameters for geological stereonet projection (Schmidt or Wulff)."""
    origin_x: float = 80.0
    origin_y: float = 80.0
    radius_mm: float = 45.0
    projection: Literal["equal_area", "equal_angle"] = "equal_area"  # Schmidt vs Wulff
    hemisphere: Literal["lower", "upper"] = "lower"
    plot_great_circles: bool = True
    plot_poles: bool = True
    show_grid: bool = True
    title: str | None = None
    layer_prefix: str = "Geology_Stereonet"

    def __post_init__(self):
        _finite_dimensions(self.origin_x, self.origin_y, self.radius_mm)
        if (self.hemisphere != "lower" or self.projection not in ("equal_area", "equal_angle")
                or self.radius_mm <= 0):
            raise ValueError('Select lower hemisphere, a known projection and positive radius')


@dataclass
class GeologyBatchPlan:
    """A validated plan of CorelDRAW BATCH operations partitioned into <=250-op batches."""
    batches: list[list[dict[str, Any]]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    @property
    def total_operations(self) -> int:
        return sum(len(b) for b in self.batches)

    def validate(self) -> list[list[dict[str, Any]]]:
        """Validate every batch against the server's core.contracts.validate_batch."""
        from core.contracts import validate_batch

        validated_batches = []
        for i, batch in enumerate(self.batches):
            try:
                v = validate_batch(batch)
                validated_batches.append(v)
            except Exception as e:
                raise ValueError(f"Batch {i+1}/{len(self.batches)} validation failed: {e}") from e
        return validated_batches

    def flatten_operations(self) -> list[dict[str, Any]]:
        out = []
        for b in self.batches:
            out.extend(b)
        return out
