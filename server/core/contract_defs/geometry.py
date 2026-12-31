# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Geometry, object management, import and connectors."""
from __future__ import annotations

from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Bounds, Model, Target, Subpath


class CreatePrimitive(Model):
    op: Literal["shape.create_rectangle", "shape.create_ellipse"]
    bounds: Bounds
    name: str = ""
    layer: str = ""
    corner_radius: float = Field(default=0, ge=0, le=1)


class CreateArc(Model):
    op: Literal['shape.create_arc','shape.create_pie']
    ellipse_bounds: Bounds = Field(description='Full ellipse frame in page top-left mm; an arc has a smaller visible bounding box')
    start_angle_degrees: float = Field(ge=0,lt=360)
    end_angle_degrees: float = Field(ge=0,le=360)
    clockwise: bool = False
    name: str = ''
    layer: str = ''

    @model_validator(mode='after')
    def nonempty_arc(self):
        if abs((self.end_angle_degrees-self.start_angle_degrees)%360)<0.000001:
            raise ValueError('Arc angles must describe a nonzero span smaller than a full ellipse')
        return self


class NodeMove(Target):
    op: Literal['curve.node_move']
    subpath_index: int = Field(default=1,ge=1)
    node_index: int = Field(ge=1)
    x: float
    y: float


class NodeType(Target):
    op: Literal['curve.node_set_type']
    subpath_index: int = Field(default=1,ge=1)
    node_index: int = Field(ge=1)
    node_type: Literal['cusp','smooth','symmetric']


class SetBounds(Target):
    op: Literal["shape.set_bounds"]
    bounds: Bounds


class Move(Target):
    op: Literal["shape.move"]
    x: float
    y: float


class Resize(Target):
    op: Literal["shape.resize"]
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class Duplicate(Target):
    op: Literal['shape.duplicate']
    name: str = Field(min_length=1)
    offset_x_mm: float = 0
    offset_y_mm: float = 0


class Flip(Target):
    op: Literal['shape.flip']
    axis: Literal['horizontal','vertical','both']


class Skew(Target):
    op: Literal['shape.skew']
    angle_x: float = Field(default=0,gt=-89,lt=89)
    angle_y: float = Field(default=0,gt=-89,lt=89)


class Order(Target):
    op: Literal['shape.order']
    position: Literal['front','back','forward','backward','front_of','behind']
    reference_id: str | None = None

    @model_validator(mode='after')
    def reference_required(self):
        if self.position in {'front_of','behind'} and not self.reference_id:raise ValueError('Relative order requires reference_id')
        return self


class LayerFlags(Model):
    op: Literal['layer.set_flags']
    layer: str = Field(min_length=1)
    visible: bool | None = None
    editable: bool | None = None
    printable: bool | None = None
    scope: Literal['page','master','page_master'] | None = None


class Polygon(Model):
    op: Literal['shape.create_polygon']
    bounds: Bounds
    sides: int = Field(ge=3,le=500)
    star: bool = False
    star_complexity: int = Field(default=50,ge=1,le=99)
    name: str = ''
    layer: str = ''


class Spiral(Model):
    op: Literal['shape.create_spiral']
    bounds: Bounds
    revolutions: int = Field(default=5,ge=1,le=1000)
    kind: Literal['symmetric','logarithmic'] = 'symmetric'
    growth_rate: int = Field(default=50,ge=1,le=100)
    name: str = ''
    layer: str = ''


class Rotate(Target):
    op: Literal["shape.rotate"]
    angle_degrees: float


class PowerClipAdd(Target):
    op: Literal['powerclip.add']
    container_id: str = Field(min_length=1)


class PowerClipExtract(Target):
    op: Literal['powerclip.extract']


class Ungroup(Target):
    op: Literal['shape.ungroup']
    recursive: bool = False


class Align(Target):
    op: Literal['shape.align']
    horizontal: Literal['left','right','center'] | None = None
    vertical: Literal['top','center','bottom'] | None = None
    reference: Literal['page','shape'] = 'page'
    reference_id: str | None = None

    @model_validator(mode='after')
    def valid_reference(self):
        if self.horizontal is None and self.vertical is None:raise ValueError('Select an alignment axis')
        if self.reference=='shape' and not self.reference_id:raise ValueError('Shape alignment needs reference_id')
        return self


class Delete(Target):
    op: Literal["shape.delete"]


class CreateCurve(Model):
    op: Literal["shape.create_curve"]
    paths: list[Subpath] = Field(min_length=1, max_length=100)
    name: str = ""
    layer: str = ""


class EditCurve(Target):
    op: Literal["curve.set_paths"]
    paths: list[Subpath] = Field(min_length=1, max_length=100)


class Layer(Model):
    op: Literal["layer.create"]
    name: str = Field(min_length=1)
    scope: Literal['page','master'] | None = None


class MoveToLayer(Target):
    op: Literal["shape.move_to_layer"]
    layer: str = Field(min_length=1)
    layer_scope: Literal['page','master'] | None = None


class ImportBitmap(Model):
    op: Literal["bitmap.import"]
    path: str = Field(min_length=1)
    bounds: Bounds
    name: str = ""
    layer: str = ""
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")


class TraceBitmap(Target):
    op: Literal["bitmap.trace"]
    trace_type: Literal["line_art", "logo", "detailed_logo", "clipart", "low_quality_image",
                        "high_quality_image", "technical", "line_drawing"] = "line_art"
    smoothing: int = Field(default=-1, ge=-1, le=100)
    detail_percent: int = Field(default=50, ge=0, le=100)
    remove_background: bool = False
    name: str = ""


class BooleanShape(Model):
    op: Literal["shape.boolean"]
    source_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    mode: Literal["union", "intersect", "subtract"]
    name: str = ""

    @model_validator(mode="after")
    def distinct_inputs(self):
        if self.source_id == self.target_id:
            raise ValueError("Boolean source and target must be distinct")
        return self


class Group(Model):
    op: Literal["shape.group"]
    shape_ids: list[str] = Field(min_length=2)
    name: str = ""


Port = Literal["top", "right", "bottom", "left", "center", "top_left", "top_right", "bottom_left", "bottom_right"]


class Connector(Model):
    op: Literal["connector.create"]
    source_id: str
    target_id: str
    source_port: Port = "right"
    target_port: Port = "left"
    name: str = ""
    layer: str = ""


class ConnectorPorts(Target):
    op: Literal["connector.set_ports"]
    source_port: Port | None = None
    target_port: Port | None = None


class AppendPage(Model):
    op: Literal["append_page", "page.append", "page.add", "add_page"]
    width_mm: float = Field(default=210, gt=0)
    height_mm: float = Field(default=297, gt=0)
