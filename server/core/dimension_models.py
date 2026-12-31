"""Enums, snaps, options and requested styles."""
from __future__ import annotations

from core.contract_base import Model, Target
from pydantic import Field, model_validator
from typing import Literal


PORTS={'top_right':1,'top':2,'top_left':3,'left':4,'bottom_left':5,
       'bottom':6,'bottom_right':7,'right':8,'center':9}
LINEAR_TYPES={'horizontal':0,'vertical':1,'slanted':2}
LINEAR_UNITS={'in_symbol':0,'in':1,'inches':2,'ft_symbol':3,'ft':4,
    'mi':5,'miles':6,'yd':7,'yards':8,'m':9,'meters':10,'km':11,
    'kilometers':12,'cm':13,'centimeters':14,'mm':15,'millimeters':16,
    'picas':17,'points':18,'ciceros':19,'didots':20}
ANGULAR_UNITS={'degrees':0,'radians':1,'gradians':2,'degree_symbol':3}
STYLES={'decimal':0,'fractional':1,'engineering':2,'architectural':3}
PLACEMENTS={'above':0,'within':1,'below':2}


class SnapReference(Model):
    shape_id:str=Field(min_length=1)
    port:Literal['top','right','bottom','left','center','top_left','top_right','bottom_left','bottom_right']


class DimensionAppearance(Model):
    text_x:float
    text_y:float
    precision:int=Field(default=2,ge=0,le=10)
    show_units:bool=True
    boxed_text:bool=False
    leading_zero:bool=True
    prefix:str=''
    suffix:str=''
    outline_width_mm:float=Field(default=0.2,gt=0)
    outline_rgb:tuple[int,int,int]=(0,0,0)
    font_family:str=Field(default='Arial',min_length=1)
    font_size_pt:float=Field(default=11,gt=0)
    text_rgb:tuple[int,int,int]=(0,0,0)
    dynamic_text:bool=True
    text_centered:bool=False
    name:str=''
    layer:str=''

    @model_validator(mode='after')
    def valid_colors(self):
        if any(not 0<=c<=255 for rgb in (self.outline_rgb,self.text_rgb) for c in rgb):
            raise ValueError('Dimension RGB channels must be in 0..255')
        return self


class CreateLinearDimension(DimensionAppearance):
    op:Literal['dimension.create_linear']
    point1:SnapReference
    point2:SnapReference
    kind:Literal['horizontal','vertical','slanted']='horizontal'
    units:Literal[tuple(LINEAR_UNITS)]='mm'
    style:Literal['decimal','fractional','engineering','architectural']='decimal'
    placement:Literal['above','within','below']='within'
    horizontal_text:bool=False


class CreateAngularDimension(DimensionAppearance):
    op:Literal['dimension.create_angular']
    center:SnapReference
    point1:SnapReference
    point2:SnapReference
    units:Literal['degrees','radians','gradians','degree_symbol']='degree_symbol'
    clockwise:bool=False


class SetDimensionOptions(Target):
    op:Literal['dimension.set_options']
    precision:int|None=Field(default=None,ge=0,le=10)
    show_units:bool|None=None
    boxed_text:bool|None=None
    leading_zero:bool|None=None
    prefix:str|None=None
    suffix:str|None=None
    dynamic_text:bool|None=None
    text_x:float|None=None
    text_y:float|None=None
    text_centered:bool|None=None
    horizontal_text:bool|None=None
    placement:Literal['above','within','below']|None=None
    units:Literal[tuple((*LINEAR_UNITS,*ANGULAR_UNITS))]|None=None
    style:Literal['decimal','fractional','engineering','architectural']|None=None
    clockwise:bool|None=None
    extension_lines_visible:bool|None=None
    inner_extension_lines_visible:bool|None=None
    gap_on_free_extension_visible:bool|None=None
    distance_from_object_mm:float|None=Field(default=None,ge=0)
    overhang_mm:float|None=Field(default=None,ge=0)
    text_label_gap_mm:float|None=Field(default=None,ge=0)

    @model_validator(mode='after')
    def requested_options(self):
        if (self.text_x is None)!=(self.text_y is None):
            raise ValueError('Dimension label coordinates require both text_x and text_y')
        if not any(v is not None for k,v in self.model_dump().items() if k not in {'op','shape_id','target'}):
            raise ValueError('A dimension edit requires a requested option')
        return self


class DetachDimension(Target):
    """Remove association while retaining native curves and editable label text."""
    op:Literal['dimension.detach']


DIMENSION_DETACH='dimension.detach'
DIMENSION_OPS={'dimension.create_linear','dimension.create_angular','dimension.set_options',DIMENSION_DETACH}

# The native Style enumeration is different from the legacy IVGDimension enum.
# All 21 length and four angle mappings were read back on v21.0.0.593.
LINEAR_STYLE_UNITS={'in_symbol':0,'in':1,'inches':2,'mm':3,'millimeters':4,
    'picas':5,'points':6,'ciceros':7,'didots':8,'ft_symbol':9,'ft':10,
    'yd':11,'yards':12,'mi':13,'miles':14,'cm':15,'centimeters':16,
    'm':17,'meters':18,'km':19,'kilometers':20}
ANGULAR_STYLE_UNITS={'degrees':0,'degree_symbol':1,'radians':2,'gradians':3}
STYLE_PLACEMENTS={'above':0,'below':1,'within':2}
COMMON_FIELDS=('Type','BoxedText','DistanceFromObject','DynamicText','ExtensionLinesVisible',
    'GapOnFreeExtensionVisible','HorizontalText','InnerExtensionLinesVisible','LeadingZero',
    'Overhang','Placement','Precision','Prefix','ShowUnits','Suffix','TextCentered','TextLabelGap',
    'UseDistanceFromObject','UseOverhang','UseTextLabelGap')
LINEAR_FIELDS=('AutoReverseTerminators','HorizontalText','InnerDimensionLineVisible',
    'Placement','ReverseTerminatorLength','ReverseTerminators','ShowUnits','Style','TextCentered',
    'Type','Units','UseReverseTerminatorLength')
ANGULAR_FIELDS=('Clockwise','InnerExtensionLinesVisible','ShowUnits','Units')
STYLE_FIELDS={'precision':'precision','show_units':'showUnits','boxed_text':'boxAroundText',
    'leading_zero':'showLeadingZero','prefix':'prefix','suffix':'suffix','dynamic_text':'dynamicText',
    'text_centered':'centerText','horizontal_text':'horizontalText',
    'extension_lines_visible':'showExtLines','inner_extension_lines_visible':'showInnerExtensionLines'}


def requested_style(op,kind):
    """A finite local style patch; never write document defaults or arbitrary keys."""
    wanted={field:(int(op[key]) if isinstance(op[key],bool) else op[key])
            for key,field in STYLE_FIELDS.items() if key in op}
    if 'placement'in op:wanted['textPlacement']=STYLE_PLACEMENTS[op['placement']]
    if 'style'in op:wanted['textStyle']=STYLES[op['style']]
    if 'units'in op:
        units=ANGULAR_STYLE_UNITS if kind==1 else LINEAR_STYLE_UNITS
        if op['units'] not in units:raise ValueError('Dimension unit does not match its native kind')
        wanted['angularUnits' if kind==1 else 'units']=units[op['units']]
    if 'gap_on_free_extension_visible'in op:
        wanted['hideGapOnFreeExtension']=int(not op['gap_on_free_extension_visible'])
    for key,field,use_default in (
            ('distance_from_object_mm','anchorGap','useDefaultAnchorGap'),
            ('overhang_mm','overhang','useDefaultOverhang'),
            ('text_label_gap_mm','labelGap','useDefaultLabelGap')):
        if key in op:wanted.update({field:round(op[key]*10000),use_default:0})
    if kind==1 and any(k in op for k in ('style','placement','horizontal_text')):
        raise ValueError('Linear-only dimension options were requested for an angular dimension')
    if kind==0 and 'clockwise'in op:raise ValueError('clockwise requires an angular dimension')
    return wanted
