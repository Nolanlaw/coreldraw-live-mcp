# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Text, fill, outline and gradient models."""
from __future__ import annotations

from typing import Literal
from pydantic import Field, model_validator, field_validator
from core.contract_base import Bounds, Model, Target, ParagraphText
from core.paragraph_effects import ParagraphEffect, validate_effect_paragraphs


class CreateText(Model):
    op: Literal["text.create_frame", "text.create_artistic"]
    bounds: Bounds
    text: ParagraphText
    name: str = ""
    layer: str = ""
    font_family: str = "Microsoft YaHei"
    fallback_font_family: str | None = None
    font_size_pt: float = Field(default=11, gt=0)
    bold: bool = False
    paragraph_effects:list[ParagraphEffect]|None=Field(default=None,max_length=256,description='Create native bullets/drop caps in a paragraph frame; use this frame creation in its own batch')

    @model_validator(mode='after')
    def valid_paragraph_effects(self):
        if self.paragraph_effects:
            if self.op!='text.create_frame':raise ValueError('Paragraph effects require a paragraph text frame')
            validate_effect_paragraphs(self.text,[e.model_dump() for e in self.paragraph_effects])
        return self


class TextContent(Target):
    op: Literal["text.set_content"]
    value: ParagraphText


class TextStyle(Target):
    op: Literal["text.set_style"]
    font_family: str | None = None
    fallback_font_family: str | None = None
    font_size_pt: float | None = Field(default=None, gt=0)
    bold: bool | None = None
    italic: bool | None = None
    underline: Literal['none','single','double'] | None = None
    strikethrough: Literal['none','single','double'] | None = None
    position: Literal['normal','subscript','superscript'] | None = None
    horizontal_shift: int | None = Field(default=None,description='Native TextRange.HorizShift units; read back without an assumed physical conversion')
    vertical_shift: int | None = Field(default=None,description='Native TextRange.VertShift units; read back without an assumed physical conversion')
    alignment: Literal['left','right','center','justify','force_justify'] | None = None
    character_spacing: float | None = None
    word_spacing: float | None = Field(default=None,ge=0)
    line_spacing: float | None = Field(default=None,gt=0)
    start: int | None = Field(default=None,ge=0,description='Zero-based Unicode code point offset; native UTF-16 conversion is automatic. Omitted styles the whole story')
    count: int | None = Field(default=None,gt=0)

    @model_validator(mode="after")
    def fallback_has_primary(self):
        if self.fallback_font_family and not self.font_family:
            raise ValueError("fallback_font_family requires an explicit primary font_family")
        if (self.start is None)!=(self.count is None):
            raise ValueError('Character start and count must be supplied together')
        if self.start is not None and any(x is not None for x in (self.alignment,self.word_spacing,self.line_spacing)):
            raise ValueError('Paragraph alignment/spacing requires a whole-story style operation')
        return self


class Fill(Target):
    op: Literal["fill.set_rgb", "fill.set_cmyk", "fill.remove"]
    value: list[int] | None = None

    @field_validator("value", mode="before")
    @classmethod
    def integer_channels(cls, value):
        return cls.color_channels(value)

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
    line_caps: Literal['butt','round','square'] | None = None
    line_join: Literal['miter','round','bevel'] | None = None
    dash_pattern: list[float] | None = Field(default=None,max_length=64,description='Alternating dash/gap lengths in native outline-style units; [] selects solid')
    start_arrow: int | None = Field(default=None,ge=0)
    end_arrow: int | None = Field(default=None,ge=0)

    @model_validator(mode="after")
    def valid_rgb(self):
        if any(not 0 <= n <= 255 for n in self.rgb):
            raise ValueError("RGB channels must be in 0..255")
        if self.dash_pattern and (len(self.dash_pattern)%2 or any(x<=0 for x in self.dash_pattern)):
            raise ValueError('A dash pattern needs positive dash/gap pairs')
        if self.dash_pattern and any(not float(x).is_integer() for x in self.dash_pattern):
            raise ValueError('Native outline dash/gap lengths require integers')
        return self


class GradientStop(Model):
    position: int = Field(ge=0,le=100)
    rgb: tuple[int,int,int]

    @model_validator(mode='after')
    def valid_rgb(self):
        if any(not 0<=c<=255 for c in self.rgb):raise ValueError('RGB channels must be in 0..255')
        return self


class Gradient(Target):
    op: Literal['fill.set_gradient']
    stops: list[GradientStop] = Field(min_length=2,max_length=100)
    kind: Literal['linear','radial','conical','square'] = 'linear'
    angle_degrees: float = 0
    center_x: float = 0
    center_y: float = 0

    @model_validator(mode='after')
    def ordered_stops(self):
        positions=[s.position for s in self.stops]
        if positions[0]!=0 or positions[-1]!=100 or any(a>=b for a,b in zip(positions,positions[1:])):
            raise ValueError('Gradient stops must increase strictly from 0 to 100')
        return self


class Transparency(Target):
    op: Literal['transparency.set_uniform','transparency.remove']
    percent: int = Field(default=0,ge=0,le=100)
    blend_mode: Literal['normal','multiply','screen','overlay','difference','darken','lighten'] = 'normal'
