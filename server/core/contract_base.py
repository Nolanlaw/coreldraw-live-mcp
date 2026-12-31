"""Shared value models for independently importable operation families."""
from typing import Annotated,Literal,Union
from pydantic import BaseModel,ConfigDict,Field,model_validator,AfterValidator,field_validator


def normalize_paragraphs(value:str)->str:
    """Corel stores paragraph separators as CR; preserve tabs/soft breaks/text."""
    return value.replace('\r\n','\r').replace('\n','\r')


ParagraphText=Annotated[str,AfterValidator(normalize_paragraphs)]


class Model(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)

    @field_validator("rgb", "cmyk", "foreground_rgb", "background_rgb", "fill_rgb",
                     "color_rgb", "second_color_rgb", "shading_color_rgb", "outline_rgb",
                     "text_rgb", "base_rgb", mode="before", check_fields=False)
    @classmethod
    def color_channels(cls, value):
        # Validate before Pydantic coerces True to 1. The field's own type
        # enforces the channel count and range for its particular paint model.
        if value is not None and (not isinstance(value, (list, tuple)) or any(
                type(n) is not int and not (type(n) is float and n.is_integer()) for n in value)):
            raise ValueError("Color channels must be integer numbers")
        return value


class Bounds(Model):
    x:float
    y:float
    width:float=Field(gt=0)
    height:float=Field(gt=0)


class Target(Model):
    shape_id:str|None=None
    target:str|None=None

    @model_validator(mode='after')
    def has_target(self):
        if not (self.shape_id or self.target) or any(
                value is not None and not value.strip() for value in (self.shape_id, self.target)):
            raise ValueError('Operation needs a nonempty shape_id or target')
        return self


class Line(Model):
    kind:Literal['line']
    end:tuple[float,float]


class Cubic(Model):
    kind:Literal['cubic']
    end:tuple[float,float]
    c1:tuple[float,float]
    c2:tuple[float,float]


class Subpath(Model):
    start:tuple[float,float]
    segments:list[Annotated[Union[Line,Cubic],Field(discriminator='kind')]]=Field(min_length=1,max_length=2000)
    closed:bool=False
