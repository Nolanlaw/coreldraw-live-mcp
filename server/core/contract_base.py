"""Shared value models for independently importable operation families."""
from typing import Annotated,Literal,Union
from pydantic import BaseModel,ConfigDict,Field,model_validator,AfterValidator


def normalize_paragraphs(value:str)->str:
    """Corel stores paragraph separators as CR; preserve tabs/soft breaks/text."""
    return value.replace('\r\n','\r').replace('\n','\r')


ParagraphText=Annotated[str,AfterValidator(normalize_paragraphs)]


class Model(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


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
        if not (self.shape_id or self.target):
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
