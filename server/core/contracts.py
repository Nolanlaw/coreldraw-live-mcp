"""Typed operation contract. Validate the entire batch before touching Corel."""
from __future__ import annotations

from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Bounds(Model):
    x: float
    y: float
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class Target(Model):
    shape_id: str | None = None
    target: str | None = None

    @model_validator(mode="after")
    def has_target(self):
        if not (self.shape_id or self.target):
            raise ValueError("Operation needs a nonempty shape_id or target")
        return self


class CreatePrimitive(Model):
    op: Literal["shape.create_rectangle", "shape.create_ellipse"]
    bounds: Bounds
    name: str = ""
    layer: str = ""
    corner_radius: float = Field(default=0, ge=0, le=1)


class CreateText(Model):
    op: Literal["text.create_frame", "text.create_artistic"]
    bounds: Bounds
    text: str
    name: str = ""
    layer: str = ""
    font_family: str = "Microsoft YaHei"
    fallback_font_family: str | None = None
    font_size_pt: float = Field(default=11, gt=0)
    bold: bool = False


class TextContent(Target):
    op: Literal["text.set_content"]
    value: str


class TextStyle(Target):
    op: Literal["text.set_style"]
    font_family: str | None = None
    fallback_font_family: str | None = None
    font_size_pt: float | None = Field(default=None, gt=0)
    bold: bool | None = None

    @model_validator(mode="after")
    def fallback_has_primary(self):
        if self.fallback_font_family and not self.font_family:
            raise ValueError("fallback_font_family requires an explicit primary font_family")
        return self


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


class Fill(Target):
    op: Literal["fill.set_rgb", "fill.set_cmyk", "fill.remove"]
    value: list[float] | None = None

    @model_validator(mode="after")
    def valid_color(self):
        if self.op == "fill.remove":
            return self
        count, limit = (3, 255) if self.op == "fill.set_rgb" else (4, 100)
        if self.value is None or len(self.value) != count or any(not 0 <= n <= limit for n in self.value):
            raise ValueError(f"{self.op} needs {count} channels in 0..{limit}")
        return self


class Outline(Target):
    op: Literal["outline.set"]
    width_mm: float = Field(ge=0)
    rgb: tuple[int, int, int] = (35, 43, 50)

    @model_validator(mode="after")
    def valid_rgb(self):
        if any(not 0 <= n <= 255 for n in self.rgb):
            raise ValueError("RGB channels must be in 0..255")
        return self


class Rotate(Target):
    op: Literal["shape.rotate"]
    angle_degrees: float


class Delete(Target):
    op: Literal["shape.delete"]


class Line(Model):
    kind: Literal["line"]
    end: tuple[float, float]


class Cubic(Model):
    kind: Literal["cubic"]
    end: tuple[float, float]
    c1: tuple[float, float]
    c2: tuple[float, float]


class Subpath(Model):
    start: tuple[float, float]
    segments: list[Annotated[Union[Line, Cubic], Field(discriminator="kind")]] = Field(min_length=1, max_length=2000)
    closed: bool = False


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


class MoveToLayer(Target):
    op: Literal["shape.move_to_layer"]
    layer: str = Field(min_length=1)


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


Operation = Annotated[Union[
    CreatePrimitive, CreateText, TextContent, TextStyle, SetBounds, Move, Resize,
    Fill, Outline, Rotate, Delete, CreateCurve, EditCurve, Layer, MoveToLayer, ImportBitmap, TraceBitmap, BooleanShape,
    Group, Connector, ConnectorPorts, AppendPage,
], Field(discriminator="op")]
BATCH = TypeAdapter(list[Operation])


def validate_batch(operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 250:
        raise ValueError("A batch needs 1..250 operations")
    return [item.model_dump(exclude_none=True) for item in BATCH.validate_python(operations)]
