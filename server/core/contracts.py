"""Typed operation contract. Validate the entire batch before touching Corel."""
from __future__ import annotations

from typing import Annotated, Literal, Union
from pydantic import Field, TypeAdapter, model_validator
from core.contract_base import Bounds,Model,Target,Line,Cubic,Subpath,ParagraphText
from core.node_topology import (NodeDelete,SegmentAddNode,NodeBreak,NodesJoin,
    SubPathReverse,SubPathSetClosed,NodeFillet,NodeChamfer)
from core.bitmaps import RasterizeVector,ResampleBitmap,ConvertBitmapMode,CropBitmap
from core.advanced_fills import PatternFill,CopyFill,SpotFill
from core.mesh_fills import CreateMeshFill,SetMeshGrid,SetMeshTransparency
from core.mesh_nodes import SetMeshNodes
from core.artistic_media import CreateCalligraphicStroke
from core.artistic_media_edit import SetCalligraphicStroke
from core.special_fills import HatchFill,TextureFill,PostScriptFill
from core.text_flow import LinkFrames,UnlinkFrame
from core.codes import CodeSymbol
from core.dimensions import CreateLinearDimension,CreateAngularDimension,SetDimensionOptions,DetachDimension
from core.text_path import FitTextToPath,TextPathOptions,DetachTextFromPath
from core.clones import CreateClone,SetCloneLinks,RestoreCloneLinks
from core.symbols import DefineSymbol,CreateSymbolInstance,DetachSymbol
from core.repetition import StepRepeat
from core.layout import LayerRename,LayerDelete,LayerOrder,DocumentBackground
from core.pages import DuplicatePage,DeletePage,MovePage,ReorderPages
from core.master_conversion import LayerMaster
from core.paragraph_formatting import ParagraphFormat
from core.paragraph_effects import ParagraphEffect,validate_effect_paragraphs
from core.named_styles import (NamedStyleCreate,NamedStyleApply,NamedStyleFill,NamedStyleRename,
    NamedStyleDelete,ColorStyleCreate,ColorStyleApply,ColorStyleUpdate,ColorStyleRename,ColorStyleDelete)
from core.tables import (CreateTable,SetTableCellText,InsertTableRow,DeleteTableRow,
    SetTableRowHeight,InsertTableColumn,DeleteTableColumn,SetTableColumnWidth,
    MergeTableCells,UnmergeTableCells,SplitTableCell,SetTableCellMargins,SetTableCellFill,
    SetTableCellAlignment,DistributeTableRows,DistributeTableColumns)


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


class Contour(Target):
    op: Literal['effect.create_contour']
    direction: Literal['inside','outside'] = 'outside'
    offset_mm: float = Field(gt=0)
    steps: int = Field(default=1,ge=1,le=100)
    fill_rgb: list[Annotated[int,Field(ge=0,le=255)]] = Field(default=[200,50,30],min_length=3,max_length=3)


RGB = Annotated[list[Annotated[int,Field(ge=0,le=255)]],Field(min_length=3,max_length=3)]


class BlendEffect(Target):
    op: Literal['effect.create_blend']
    other_shape_id: str = Field(min_length=1)
    steps: int = Field(default=10,ge=1,le=100)


class LensEffect(Target):
    op: Literal['effect.create_lens']
    mode: Literal['magnify','fish_eye','wireframe','color_limit','color_add','invert','brighten','tinted_grayscale','heat_map','transparency','custom_color_map']
    amount: float = Field(default=50,gt=0,le=100)
    color_rgb: RGB = [200,50,30]
    second_color_rgb: RGB = [30,50,200]


class EnvelopeEffect(Target):
    op: Literal['effect.create_envelope']
    template_id: str = Field(min_length=1)
    mode: Literal['horizontal','original','putty','vertical'] = 'putty'
    keep_lines: bool = False


class ExtrudeEffect(Target):
    op: Literal['effect.create_extrude']
    kind: Literal['small_back','small_front','big_back','big_front','back_parallel','front_parallel'] = 'small_back'
    vanishing_point_x: float
    vanishing_point_y: float
    depth: int = Field(default=20,ge=1,le=99)
    shading: Literal['object','solid','color'] = 'object'
    color_rgb: RGB = [40,110,190]
    shading_color_rgb: RGB = [200,50,30]


class ShadowEffect(Target):
    op: Literal['effect.create_shadow']
    kind: Literal['flat','bottom','top','left','right'] = 'flat'
    opacity: int = Field(default=50,ge=0,le=100)
    feather: int = Field(default=15,ge=0,le=100)
    offset_x_mm: float = 0
    offset_y_mm: float = 0
    color_rgb: RGB = [0,0,0]
    feather_type: Literal['inside','middle','outside','average','gaussian'] = 'gaussian'
    feather_edge: Literal['linear','squared','flat','inverse_squared','mesa','gaussian'] = 'linear'
    perspective_angle_degrees: float = -45
    perspective_stretch: float = Field(default=1,gt=0)
    fade: int = Field(default=1,ge=0,le=100)
    blend_mode: Literal['normal','multiply','screen','overlay','difference','darken','lighten'] = 'normal'


class DistortionOrigin(Target):
    origin_x: float
    origin_y: float


class PushPullEffect(DistortionOrigin):
    op: Literal['effect.create_push_pull']
    amplitude: int = Field(ge=0,le=100)


class ZipperEffect(DistortionOrigin):
    op: Literal['effect.create_zipper']
    amplitude: int = Field(ge=0,le=100)
    frequency: int = Field(ge=0,le=100)
    random: bool = False
    smooth: bool = False
    local: bool = False


class TwisterEffect(DistortionOrigin):
    op: Literal['effect.create_twister']
    angle_degrees: float


class PerspectiveEffect(Target):
    op: Literal['effect.create_perspective']
    horizontal_x: float | None = None
    horizontal_y: float | None = None
    vertical_x: float | None = None
    vertical_y: float | None = None
    point_tolerance_mm: float = Field(default=0.001,gt=0,le=1,
        description='Maximum accepted native vanishing-point readback error. v21 projective coordinates can be quantized; actual coordinates remain visible in inspection')

    @model_validator(mode='after')
    def complete_points(self):
        for axis in ('horizontal','vertical'):
            if (getattr(self,axis+'_x') is None)!=(getattr(self,axis+'_y') is None):
                raise ValueError('A vanishing point needs both x and y coordinates')
        if self.horizontal_x is None and self.vertical_x is None:
            raise ValueError('Perspective requires at least one vanishing point')
        return self


class EffectSelection(Target):
    effect_index: int = Field(default=1,ge=1)


class EffectParameterChange(EffectSelection):
    @model_validator(mode='after')
    def requested_parameter(self):
        if not self.model_dump(exclude_none=True,exclude={
                'op','shape_id','target','effect_index','point_tolerance_mm'}):
            raise ValueError('Effect edit requires a requested parameter')
        return self


class ShadowChange(EffectParameterChange):
    op: Literal['effect.set_shadow']
    kind: Literal['flat','bottom','top','left','right'] | None = None
    opacity: int | None = Field(default=None,ge=0,le=100)
    feather: int | None = Field(default=None,ge=0,le=100)
    offset_x_mm: float | None = None
    offset_y_mm: float | None = None
    color_rgb: RGB | None = None
    feather_type: Literal['inside','middle','outside','average','gaussian'] | None = None
    feather_edge: Literal['linear','squared','flat','inverse_squared','mesa','gaussian'] | None = None
    perspective_angle_degrees: float | None = None
    perspective_stretch: float | None = Field(default=None,gt=0)
    fade: int | None = Field(default=None,ge=0,le=100)
    blend_mode: Literal['normal','multiply','screen','overlay','difference','darken','lighten'] | None = None


class DistortionChange(EffectParameterChange):
    origin_x: float | None = None
    origin_y: float | None = None

    @model_validator(mode='after')
    def complete_origin(self):
        if (self.origin_x is None)!=(self.origin_y is None):
            raise ValueError('A distortion origin needs both x and y coordinates')
        return self


class PushPullChange(DistortionChange):
    op: Literal['effect.set_push_pull']
    amplitude: int | None = Field(default=None,ge=0,le=100)


class ZipperChange(DistortionChange):
    op: Literal['effect.set_zipper']
    amplitude: int | None = Field(default=None,ge=0,le=100)
    frequency: int | None = Field(default=None,ge=0,le=100)
    random: bool | None = None
    smooth: bool | None = None
    local: bool | None = None


class TwisterChange(DistortionChange):
    op: Literal['effect.set_twister']
    angle_degrees: float | None = None


class PerspectiveChange(EffectParameterChange):
    op: Literal['effect.set_perspective']
    horizontal_x: float | None = None
    horizontal_y: float | None = None
    vertical_x: float | None = None
    vertical_y: float | None = None
    use_horizontal: bool | None = None
    use_vertical: bool | None = None
    point_tolerance_mm: float = Field(default=0.001,gt=0,le=1,
        description='Maximum native readback error for active vanishing points, including points reapplied during a projection-mode reset; actual coordinates remain visible')

    @model_validator(mode='after')
    def complete_perspective_edit(self):
        for axis in ('horizontal','vertical'):
            if (getattr(self,axis+'_x') is None)!=(getattr(self,axis+'_y') is None):
                raise ValueError('A vanishing point needs both x and y coordinates')
            if getattr(self,'use_'+axis) is False and getattr(self,axis+'_x') is not None:
                raise ValueError('A disabled vanishing point cannot have requested coordinates')
        if self.use_horizontal is False and self.use_vertical is False:
            raise ValueError('Perspective requires at least one active vanishing point')
        return self


class ContourChange(EffectSelection):
    op: Literal['effect.set_contour']
    direction: Literal['inside','outside'] | None = None
    offset_mm: float | None = Field(default=None,gt=0)
    steps: int | None = Field(default=None,ge=1,le=100)
    fill_rgb: RGB | None = None

    @model_validator(mode='after')
    def nonempty_change(self):
        if not any(getattr(self,k) is not None for k in ('direction','offset_mm','steps','fill_rgb')):
            raise ValueError('Contour edit requires a requested parameter')
        return self


class BlendChange(EffectSelection):
    op: Literal['effect.set_blend_steps']
    steps: int = Field(ge=1,le=100)


class ExtrudeChange(EffectSelection):
    op: Literal['effect.set_extrude_depth']
    depth: int = Field(ge=1,le=99)


class EnvelopeChange(EffectSelection):
    op: Literal['effect.set_envelope_mode']
    mode: Literal['horizontal','original','putty','vertical']


class LensChange(EffectSelection):
    op: Literal['effect.set_lens_amount']
    amount: float = Field(gt=0,le=100)


class EffectLifecycle(EffectSelection):
    op: Literal['effect.remove','effect.separate','effect.bake']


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
    horizontal: Literal['left','center','right'] | None = None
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


class PDFOptions(Model):
    bleed_mm: float = Field(default=0,ge=0)
    crop_marks: bool = False
    multi_page: bool = False
    pdfx_version: Literal['','PDFX1a','PDFX3','PDFX4'] = ''
    color_profile: Literal['','composite','separation'] = ''
    color_mode: Literal['native','rgb','cmyk','grayscale'] = 'native'
    text_as_curves: bool = False
    embed_fonts: bool = True
    complex_fills_as_bitmaps: bool | None = Field(default=None,description='Render complex fills for PDF appearance compatibility; native CDR fills stay editable. Omitted preserves the current PDF setting')


Operation = Annotated[Union[
    CreatePrimitive, CreateText, TextContent, TextStyle, SetBounds, Move, Resize,
    Fill, Outline, Rotate, Delete, CreateCurve, EditCurve, Layer, MoveToLayer, ImportBitmap, TraceBitmap, BooleanShape,
    Group, Connector, ConnectorPorts, AppendPage,DuplicatePage,DeletePage,MovePage,ReorderPages,
    Gradient,Transparency,Duplicate,Flip,Skew,Order,LayerFlags,Polygon,Spiral,
    PowerClipAdd,PowerClipExtract,Ungroup,Align,
    CreateArc,NodeMove,NodeType,Contour,BlendEffect,LensEffect,EnvelopeEffect,ExtrudeEffect,
    ShadowEffect,PushPullEffect,ZipperEffect,TwisterEffect,PerspectiveEffect,
    ShadowChange,PushPullChange,ZipperChange,TwisterChange,PerspectiveChange,
    ContourChange,BlendChange,ExtrudeChange,EnvelopeChange,LensChange,EffectLifecycle,
    NodeDelete,SegmentAddNode,NodeBreak,NodesJoin,SubPathReverse,SubPathSetClosed,NodeFillet,NodeChamfer,
    RasterizeVector,ResampleBitmap,ConvertBitmapMode,CropBitmap,
    PatternFill,CopyFill,SpotFill,CreateMeshFill,SetMeshGrid,SetMeshTransparency,SetMeshNodes,CreateCalligraphicStroke,SetCalligraphicStroke,
    HatchFill,TextureFill,PostScriptFill,
    LinkFrames,UnlinkFrame,CodeSymbol,
    CreateLinearDimension,CreateAngularDimension,SetDimensionOptions,DetachDimension,
    FitTextToPath,TextPathOptions,DetachTextFromPath,
    CreateClone,SetCloneLinks,RestoreCloneLinks,
    DefineSymbol,CreateSymbolInstance,DetachSymbol,
    StepRepeat,
    CreateTable,SetTableCellText,InsertTableRow,DeleteTableRow,SetTableRowHeight,
    LayerRename,LayerDelete,LayerOrder,DocumentBackground,
    LayerMaster,
    ParagraphFormat,
    NamedStyleCreate,NamedStyleApply,NamedStyleFill,NamedStyleRename,NamedStyleDelete,
    ColorStyleCreate,ColorStyleApply,ColorStyleUpdate,ColorStyleRename,ColorStyleDelete,
    InsertTableColumn,DeleteTableColumn,SetTableColumnWidth,MergeTableCells,
    UnmergeTableCells,SplitTableCell,SetTableCellMargins,SetTableCellFill,
    SetTableCellAlignment,DistributeTableRows,DistributeTableColumns,
], Field(discriminator="op")]
BATCH = TypeAdapter(list[Operation])


def validate_batch(operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 250:
        raise ValueError("A batch needs 1..250 operations")
    return [item.model_dump(exclude_none=True) for item in BATCH.validate_python(operations)]
