"""Quantization, hatch, texture and PostScript."""
from __future__ import annotations

from .fill_readback import _parameter_type
from core.contract_base import Model, Target
from pydantic import Field, StrictInt, model_validator
from typing import Annotated, Literal


RGB = tuple[
    Annotated[int, Field(ge=0, le=255)],
    Annotated[int, Field(ge=0, le=255)],
    Annotated[int, Field(ge=0, le=255)],
]

SPECIAL_FILL_OPS = {
    'fill.set_hatch',
    'fill.set_texture',
    'fill.set_postscript',
}


def quantize_texture_rgb_channel(c: int) -> int:
    """Canonical 8-bit RGB channel quantization for texture parameters.

    CorelDRAW texture parameters store integer percentages:
    p = (100 * c + 127) // 255
    q = (255 * p + 50) // 100
    """
    p = (100 * c + 127) // 255
    return (255 * p + 50) // 100


def quantize_texture_rgb(rgb: tuple[int, int, int] | list[int]) -> tuple[int, int, int]:
    return (
        quantize_texture_rgb_channel(rgb[0]),
        quantize_texture_rgb_channel(rgb[1]),
        quantize_texture_rgb_channel(rgb[2]),
    )


class HatchLine(Model):
    angle_degrees: float
    spacing_mm: float = Field(gt=0)
    shift_mm: float = 0.0
    origin_x_mm: float = Field(default=0.0,description='Native hatch pattern offset in mm, not a page position')
    origin_y_mm: float = Field(default=0.0,description='Native hatch pattern offset in mm; positive Y follows native hatch coordinates')
    width_mm: float = Field(default=0.1, gt=0)
    rgb: RGB = (0, 0, 0)
    dash_pattern: list[StrictInt] = Field(default_factory=list,max_length=64)

    @model_validator(mode='after')
    def validate_dash_pattern(self):
        if len(self.dash_pattern) % 2 != 0:
            raise ValueError("dash_pattern must contain an even number of values (dash/gap pairs)")
        for val in self.dash_pattern:
            if val <= 0:
                raise ValueError("dash_pattern values must be positive integers")
        return self


class HatchFill(Target):
    op: Literal['fill.set_hatch'] = 'fill.set_hatch'
    patterns: list[HatchLine] = Field(min_length=1, max_length=64)
    background_rgb: RGB | None = None
    fill_scale_x: float = Field(default=1.0, gt=0)
    fill_scale_y: float = Field(default=1.0, gt=0)
    line_scale: float = Field(default=1.0, gt=0)
    rotation_degrees: float = 0.0
    skew_degrees: float = Field(default=0,gt=-89,lt=89)
    transform_with_shape: bool = True
    scale_lines_with_shape: bool = True
    use_world_coordinates: bool = False


class TextureParameter(Model):
    name: str = Field(min_length=1)
    index: int | None = Field(default=None, ge=1)
    number: StrictInt | None = None
    rgb: RGB | None = None
    cmyk: tuple[
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
    ] | None = None
    hsb: tuple[
        Annotated[int, Field(ge=0, le=360)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
    ] | None = None

    @model_validator(mode='after')
    def exactly_one_value(self):
        if self.number is not None and (not isinstance(self.number, int) or isinstance(self.number, bool)):
            raise ValueError("Texture parameter number must be an integer")
        provided = [k for k in ('number', 'rgb', 'cmyk', 'hsb') if getattr(self, k) is not None]
        if len(provided) != 1:
            raise ValueError(f"TextureParameter requires exactly one value among (number, rgb, cmyk, hsb), got {provided}")
        return self


class TextureFill(Target):
    op: Literal['fill.set_texture'] = 'fill.set_texture'
    library_name: str = Field(min_length=1)
    texture_name: str = Field(min_length=1)
    parameters: list[TextureParameter] = Field(default_factory=list)
    tile_width_mm: float = Field(default=5.0, gt=0)
    tile_height_mm: float = Field(default=5.0, gt=0)
    origin_x_mm: float = 0.0
    origin_y_mm: float = 0.0
    rotation_degrees: float = 0.0
    skew_degrees: float = Field(default=0.0, gt=-89, lt=89)
    mirror_x: bool = False
    mirror_y: bool = False
    transform_with_shape: bool = True
    resolution_dpi: int = Field(default=300, gt=0)
    tile_offset_percent: int = Field(default=0, ge=0, le=100)
    tile_offset_type: Literal['rows', 'columns'] = 'rows'

    @model_validator(mode='after')
    def check_parameters(self):
        keys = [(p.name, _parameter_type(p), p.index) for p in self.parameters]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate texture parameter selectors are rejected")
        return self


class PostScriptFill(Target):
    op: Literal['fill.set_postscript'] = 'fill.set_postscript'
    preset_index: int = Field(ge=1)
    parameters: list[StrictInt] | None = None

    @model_validator(mode='after')
    def check_parameters(self):
        if self.parameters is not None:
            for p in self.parameters:
                if not isinstance(p, int) or isinstance(p, bool) or not (-2147483648 <= p <= 2147483647):
                    raise ValueError("PostScript parameters must be signed 32-bit integers")
        return self
