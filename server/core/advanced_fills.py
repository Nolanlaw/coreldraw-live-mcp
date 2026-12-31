"""Native v21 pattern fills, exact fill copy and real palette-based spot inks.

This module receives resolved native shapes. Document/session transactions,
scope protection, resource ownership and save/reopen belong to the caller.
"""
from __future__ import annotations
import hashlib
import gc
import json
import math
import re
import struct
import tempfile
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile
from typing import Literal,Annotated
from pydantic import Field,model_validator
from core.contract_base import Target
from core.special_fills import SPECIAL_FILL_OPS,preflight_special_fill,apply_special_fill,read_special_fill

RGB=tuple[Annotated[int,Field(ge=0,le=255)],Annotated[int,Field(ge=0,le=255)],Annotated[int,Field(ge=0,le=255)]]
PATTERNS={'two_color':0,'vector':1,'bitmap':2}


class PatternFill(Target):
    op:Literal['fill.set_pattern']='fill.set_pattern'
    kind:Literal['two_color','vector','bitmap']='two_color'
    preset_index:int=Field(default=1,ge=1)
    canvas_rows:list[str]|None=Field(default=None,min_length=1,max_length=256)
    resource_path:str|None=None
    resource_sha256:str|None=Field(default=None,pattern='^[a-fA-F0-9]{64}$')
    tile_width_mm:float=Field(default=5,gt=0)
    tile_height_mm:float=Field(default=5,gt=0)
    origin_x_mm:float=0
    origin_y_mm:float=0
    rotation_degrees:float=0
    skew_degrees:float=Field(default=0,gt=-89,lt=89)
    mirror_x:bool=False
    mirror_y:bool=False
    transform_with_shape:bool=True
    foreground_rgb:RGB=(0,0,0)
    background_rgb:RGB=(255,255,255)

    @model_validator(mode='after')
    def resource_and_canvas(self):
        if self.kind!='two_color' and not self.resource_path:raise ValueError('Vector/bitmap patterns require a resource_path')
        if self.kind=='two_color' and self.resource_path:raise ValueError('Use a two-color preset or canvas_rows')
        if self.resource_sha256 and not self.resource_path:raise ValueError('Resource SHA requires resource_path')
        if self.canvas_rows is not None:
            if self.kind!='two_color':raise ValueError('canvas_rows requires two_color')
            width=len(self.canvas_rows[0])
            if not 1<=width<=256 or any(len(row)!=width or set(row)-{'0','1'} for row in self.canvas_rows):
                raise ValueError('Canvas rows must be equally sized binary strings')
        return self


class CopyFill(Target):
    op:Literal['fill.copy']='fill.copy'
    source_id:str=Field(min_length=1)


class SpotFill(Target):
    op:Literal['fill.set_spot']='fill.set_spot'
    palette_identifier:str=Field(min_length=1)
    color_name:str=Field(min_length=1)
    tint:int=Field(default=100,ge=0,le=100)


ADVANCED_FILL_OPS={'fill.set_pattern','fill.copy','fill.set_spot'}|SPECIAL_FILL_OPS


def pattern_resource(op:dict) -> dict|None:
    value=op.get('resource_path')
    if not value:return None
    path=Path(value)
    if not path.is_absolute() or not path.is_file():raise ValueError('Pattern resource must be an existing absolute file')
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):digest.update(block)
    sha=digest.hexdigest()
    if op.get('resource_sha256') and sha!=op['resource_sha256'].lower():raise ValueError('Pattern resource SHA mismatch')
    return {'path':str(path),'sha256':sha,'bytes':path.stat().st_size}


def native_fill_style(shape):
    return json.loads(str(shape.Style.GetPropertyAsString('fill')))


def read_spot(color):
    return {'type':int(color.Type),'is_spot':bool(color.IsSpot),'palette_identifier':str(color.PaletteIdentifier),
        'spot_id':int(color.SpotColorID),'spot_name':str(color.SpotColorName),'tint':int(color.Tint),
        'serialized':str(color.ToString())}


def make_spot(app,op):
    color=app.CreateColor()
    color.SpotAssignByName(op['palette_identifier'],op['color_name'],op['tint'])
    verify_spot(read_spot(color),op)
    return color


def verify_spot(actual,op):
    if (actual['type']!=25 or not actual['is_spot'] or actual['palette_identifier']!=op['palette_identifier']
            or actual['spot_name']!=op['color_name'] or actual['tint']!=op['tint']):
        raise RuntimeError('READBACK_FAILED: real spot identity or tint differs')


def embedded_resource_digest(archive,name,*,generated_mask=False):
    """Hash the complete embedded native resource, without extracting paths."""
    if generated_mask and name is None:
        # v21 can store a generated mask as one indexed bmp record instead of
        # a styles/*.colorbitmap file. CDRParser::readBmp reads its image ID
        # separately; the remaining UI/RI payload is the same image format.
        member='content/data/Bitmaps.dat'
        data=archive.read(member) if member in archive.namelist() else b''
        if (len(data)<118 or struct.unpack_from('<I',data,0)[0]==0
                or struct.unpack_from('<I',data,4)[0]!=1):
            raise RuntimeError('RESOURCE_READBACK_FAILED: no unique supported embedded bitmap mask')
        resource=generated_mask_digest(data[8:])
        if resource['format']!='cdr_generated_ri_mask_v1':
            raise RuntimeError('RESOURCE_READBACK_FAILED: indexed bitmap mask layout is not verified')
        return resource
    member='styles/'+name
    if not name or '/'in name or '\\'in name or member not in archive.namelist():
        raise RuntimeError('READBACK_FAILED: native pattern resource is missing')
    if generated_mask:return generated_mask_digest(archive.read(member))
    digest=hashlib.sha256();size=0
    with archive.open(member) as source:
        for block in iter(lambda:source.read(1024*1024),b''):
            digest.update(block);size+=len(block)
    if not size:raise RuntimeError('READBACK_FAILED: native pattern resource is empty')
    return {'format':'cdr_embedded_pattern_v1','bytes':size,'sha256':digest.hexdigest()}


def generated_mask_digest(data):
    """Hash the entire known grayscale RI mask, with only row padding zeroed.

    RI image field order follows libcdr CommonParser::readRImage. The exact
    UI/RI wrapper and 8-bit model 99 layout were checked on native v21 copies.
    Corel leaves DWORD row padding uninitialized; pixels and all header bytes
    remain protected. Unknown layouts retain the complete raw-byte identity.
    https://github.com/LibreOffice/libcdr/blob/master/src/lib/CommonParser.cpp
    """
    result={'format':'cdr_embedded_pattern_v1','bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    if len(data)<110 or data[:4]!=b'UI\0\0' or data[32:34]!=b'RI':return result
    field=lambda offset:struct.unpack_from('<I',data,offset)[0]
    width,height,stride,size=(field(offset) for offset in (54,58,70,74))
    if (field(4)!=len(data) or field(12)!=32 or field(34)!=len(data)-32
            or field(42)!=78 or field(46)!=99 or field(50)!=1 or field(62)!=1
            or field(66)!=8 or not width or not height or stride!=(width+3)//4*4
            or size!=stride*height or len(data)!=110+size):return result
    canonical=bytearray(data);padding=stride-width
    if padding:
        for row in range(height):
            start=110+row*stride+width
            canonical[start:start+padding]=b'\0'*padding
    return {'format':'cdr_generated_ri_mask_v1','bytes':len(data),
            'sha256':hashlib.sha256(canonical).hexdigest(),
            'width_px':width,'height_px':height,'row_padding_bytes':padding}


_GENERATED_BITMAP_NAME=re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\.\d+\.colorbitmap')


def generated_transparency_name(styles):
    transparency=(styles or {}).get('transparency') or {}
    name=(transparency.get('fill') or {}).get('fillName')
    return name if isinstance(name,str) and _GENERATED_BITMAP_NAME.fullmatch(name) else None


def bind_transparency_resource(styles,resource):
    """Bind only an internal generated alias to its complete embedded bytes."""
    if (generated_transparency_name(styles) is None or not isinstance(resource,dict)
            or resource.get('format') not in {'cdr_embedded_pattern_v1','cdr_generated_ri_mask_v1'}
            or type(resource.get('bytes')) is not int or resource['bytes']<=0
            or not re.fullmatch('[0-9a-f]{64}',str(resource.get('sha256','')))):
        raise RuntimeError('RESOURCE_READBACK_FAILED: generated bitmap identity lacks complete payload proof')
    if resource['format']=='cdr_generated_ri_mask_v1':
        width,height,padding=(resource.get(key) for key in ('width_px','height_px','row_padding_bytes'))
        if (any(type(value)is not int for value in (width,height,padding)) or width<=0 or height<=0
                or padding!=(-width)%4 or resource['bytes']!=110+(width+padding)*height):
            raise RuntimeError('RESOURCE_READBACK_FAILED: invalid generated RI mask layout')
    value=deepcopy(styles)
    value['transparency']['fill']['fillName']=dict(resource)
    return value


def read_transparency_resources(shapes,*,implicit_generated=False):
    """Read generated mask bytes through official temporary shape documents.

    v21 cannot CopyToLayer across documents and exposes no Transparency.Fill.
    CreateDocumentFrom(True) preserves the complete resource in an independent
    temporary document. The source file, Dirty state and undo history remain
    untouched; callers still compare complete source state around inspection.
    """
    shapes=list(shapes)
    if not shapes:return {}
    app=shapes[0].Application;active=app.ActiveDocument;page=active.ActivePage
    identity=(str(active.FilePath),str(active.Name),bool(active.Dirty))
    root=Path(__file__).resolve().parents[2]/'output'/'.pattern-readback';root.mkdir(parents=True,exist_ok=True)
    result={};scratch=None;copied=None
    try:
        with tempfile.TemporaryDirectory(prefix='mask-',dir=root) as folder:
            for number,shape in enumerate(shapes):
                try:
                    scratch=shape.CreateDocumentFrom(True)
                    names=[]
                    for copied in scratch.ActivePage.Shapes:
                        styles={'transparency':json.loads(str(copied.Style.GetPropertyAsString('transparency')))}
                        name=generated_transparency_name(styles)
                        if name is not None:names.append(name)
                    if len(names)!=1 and not (implicit_generated and not names):
                        raise RuntimeError('RESOURCE_READBACK_FAILED: temporary mask copy is not unique')
                    path=Path(folder)/f'mask-{number}.cdr'
                    scratch.SaveAs(str(path),app.CreateStructSaveAsOptions())
                    with ZipFile(path) as archive:
                        if not names:
                            names=[name[7:] for name in archive.namelist()
                                   if name.startswith('styles/') and _GENERATED_BITMAP_NAME.fullmatch(name[7:])]
                        if len(names)>1 or (not names and not implicit_generated):
                            raise RuntimeError(f'RESOURCE_READBACK_FAILED: copied generated mask payload count is {len(names)}')
                        result[str(shape.StaticID)]=embedded_resource_digest(archive,names[0] if names else None,generated_mask=True)
                finally:
                    copied=None
                    # pywin32 dispatch wrappers can form cycles that retain a
                    # closed scratch document's backing CDR on Windows.
                    gc.collect()
                    if scratch is not None:scratch.Dirty=False;scratch.Close();scratch=None
                    gc.collect()
                    active.Activate();page.Activate()
        if identity!=(str(active.FilePath),str(active.Name),bool(active.Dirty)):
            raise RuntimeError('RESOURCE_READBACK_FAILED: source document identity or Dirty state changed')
        return result
    finally:
        copied=None
        if scratch is not None:scratch.Dirty=False;scratch.Close()
        active.Activate();page.Activate()


def read_pattern_resources(shapes):
    """Copy fills into one owned scratch CDR to read their complete payloads.

    The native pattern interface exposes a transient source path and tiling but
    no bitmap/vector payload. CopyAssign keeps the original document and undo
    history untouched; the new scratch document alone is saved and closed.
    All requested resources share that one save, including nested objects.
    """
    shapes=list(shapes)
    if not shapes:return {}
    app=shapes[0].Application
    active=app.ActiveDocument if int(app.Documents.Count) else None
    active_page=active.ActivePage if active is not None else None
    root=Path(__file__).resolve().parents[2]/'output'/'.pattern-readback';root.mkdir(parents=True,exist_ok=True)
    scratch=None
    try:
        with tempfile.TemporaryDirectory(prefix='resource-',dir=root) as folder:
            copies=[];target=None
            try:
                scratch=app.CreateDocument()
                for shape in shapes:
                    target=scratch.ActiveLayer.CreateRectangle(0,2,2,0)
                    target.Fill.CopyAssign(shape.Fill);copies.append((str(shape.StaticID),target))
                path=Path(folder)/'resources.cdr'
                scratch.SaveAs(str(path),app.CreateStructSaveAsOptions())
                with ZipFile(path) as archive:
                    result={sid:embedded_resource_digest(archive,native_fill_style(target).get('fillName','')) for sid,target in copies}
            finally:
                # Native shape references keep their closed document's backing
                # file locked on Windows. Release them before Close and before
                # TemporaryDirectory removes the file, including failed reads.
                copies.clear();target=None
                if scratch is not None:
                    scratch.Dirty=False;scratch.Close();scratch=None
            return result
    finally:
        if scratch is not None:
            scratch.Dirty=False;scratch.Close()
        if active is not None:
            active.Activate();active_page.Activate()


def read_pattern(shape,geo,resource_digests=None):
    pattern=shape.Fill.Pattern
    result={'kind':next(key for key,value in PATTERNS.items() if value==int(pattern.Type)),
        'tile_width_mm':round(float(pattern.TileWidth)*geo.factor,5),
        'tile_height_mm':round(float(pattern.TileHeight)*geo.factor,5),
        'rotation_degrees':round(float(pattern.RotationAngle),5),'skew_degrees':round(float(pattern.SkewAngle),5),
        'mirror_x':bool(pattern.MirrorFillX),'mirror_y':bool(pattern.MirrorFillY),
        'transform_with_shape':bool(pattern.TransformWithShape),'tile_offset':int(pattern.TileOffset),
        'tile_offset_type':int(pattern.TileOffsetType)}
    # Native pattern origins are offsets from the object's lower-left corner.
    # Convert that point before applying either the page or master-local frame.
    x,y=geo.public_point(float(shape.LeftX)+float(pattern.OriginX),
                         float(shape.BottomY)+float(pattern.OriginY))
    result.update(origin_x_mm=round(x,5),origin_y_mm=round(y,5))
    if result['kind']=='two_color':
        result.update(foreground_rgb=[int(getattr(pattern.FrontColor,key)) for key in ('RGBRed','RGBGreen','RGBBlue')],
            background_rgb=[int(getattr(pattern.BackColor,key)) for key in ('RGBRed','RGBGreen','RGBBlue')],
            canvas={'width':int(pattern.Canvas.Width),'height':int(pattern.Canvas.Height),'data':str(pattern.Canvas.Data)})
    else:
        resources=read_pattern_resources([shape]) if resource_digests is None else resource_digests
        result['resource']=resources[str(shape.StaticID)]
    return result


def read_fill_details(shape,geo,resource_digests=None):
    try:
        kind=int(shape.Fill.Type)
        if kind == 2:
            from core.appearance import read_gradient
            return {'gradient': read_gradient(shape.Fill.Fountain)}
        if kind==9:return {'pattern':read_pattern(shape,geo,resource_digests)}
        if kind==1 and bool(shape.Fill.UniformColor.IsSpot):return {'spot':read_spot(shape.Fill.UniformColor)}
        if kind in {3,8,10}:return read_special_fill(shape,geo)
        return None
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return None  # Earlier non-COM fixtures have no native fill interface.


def verify_pattern(actual,op):
    for key in ('kind','mirror_x','mirror_y','transform_with_shape'):
        if actual[key]!=op[key]:raise RuntimeError('READBACK_FAILED: pattern '+key+' differs')
    if min(actual['tile_width_mm'],actual['tile_height_mm'])<=0:raise RuntimeError('READBACK_FAILED: native pattern tile is empty')
    for key in ('tile_width_mm','tile_height_mm','origin_x_mm','origin_y_mm'):
        if abs(float(actual[key])-op[key])>2e-5:raise RuntimeError('READBACK_FAILED: pattern '+key+' differs')
    # v21 stores tile-axis endpoints on its 0.0001 mm coordinate grid.
    # A 3 mm tile requested at 15 degrees reads 14.99883 degrees. Bound the
    # direction error by endpoint quantization rather than an arbitrary angle.
    axis_error=lambda length:math.degrees(math.asin(min(1,math.sqrt(2)*0.0001/length)))+1e-5
    angle_bound=axis_error(op['tile_width_mm'])
    angle_error=(actual['rotation_degrees']-op['rotation_degrees']+180)%360-180
    if abs(angle_error)>angle_bound:raise RuntimeError('READBACK_FAILED: pattern rotation exceeds native coordinate quantization')
    if abs(actual['skew_degrees']-op['skew_degrees'])>angle_bound+axis_error(op['tile_height_mm']):
        raise RuntimeError('READBACK_FAILED: pattern skew exceeds native coordinate quantization')
    if op['kind']=='two_color':
        for key in ('foreground_rgb','background_rgb'):
            if list(actual[key])!=list(op[key]):raise RuntimeError('READBACK_FAILED: pattern '+key+' differs')
        if not actual.get('canvas',{}).get('data'):raise RuntimeError('READBACK_FAILED: pattern canvas data missing')


def preflight_fill(shape,op,app,source=None):
    if bool(shape.Locked) or not bool(shape.Layer.Editable):raise ValueError('Fill target is locked')
    for item in (shape,source):
        if item is None:continue
        if int(item.Type) not in {1,2,3,4}:raise ValueError('Advanced fill requires a native vector source')
        if int(item.Effects.Count):raise ValueError('Inspect and resolve existing effects before changing an advanced fill')
    if op['op'] in SPECIAL_FILL_OPS:
        preflight_special_fill(shape,op);return
    if op['op']=='fill.set_pattern':
        pattern_resource(op)
        if op['kind']=='two_color' and op['preset_index']>int(app.PatternCanvases.Count):raise ValueError('Pattern preset index exceeds installed canvases')
    elif op['op']=='fill.set_spot':make_spot(app,op)
    else:
        if source is None or str(source.StaticID)==str(shape.StaticID):raise ValueError('Fill copy needs a distinct resolved source')


def apply_fill(shape,op,app,geo,source=None):
    preflight_fill(shape,op,app,source)
    name=op['op']
    if name in SPECIAL_FILL_OPS:return {'fill_details':apply_special_fill(shape,op,app,geo)}
    if name=='fill.copy':
        before=native_fill_style(source);shape.Fill.CopyAssign(source.Fill)
        if native_fill_style(shape)!=before or native_fill_style(source)!=before:
            raise RuntimeError('READBACK_FAILED: exact copied fill differs or source was modified')
        return {'source_shape_id':str(source.StaticID),'fill_style':before,'fill_details':read_fill_details(shape,geo)}
    if name=='fill.set_spot':
        shape.Fill.ApplyUniformFill(make_spot(app,op));actual=read_spot(shape.Fill.UniformColor);verify_spot(actual,op)
        return {'fill_details':{'spot':actual}}
    resource=pattern_resource(op)
    canvas=None
    if op.get('canvas_rows'):
        rows=op['canvas_rows'];canvas=app.CreatePatternCanvas()
        # v21 advertises a Custom enum but rejects Size=3. Set the actual
        # dimensions on the detached canvas before changing the target.
        canvas.Width=len(rows[0]);canvas.Height=len(rows);canvas.Clear()
        if int(canvas.Width)!=len(rows[0]) or int(canvas.Height)!=len(rows):
            raise RuntimeError('READBACK_FAILED: detached pattern canvas dimensions differ')
        for y,row in enumerate(rows):
            for x,value in enumerate(row):canvas.SetPixel(x,y,value=='1')
    pattern=shape.Fill.ApplyPatternFill(PATTERNS[op['kind']],op.get('resource_path') or '',op['preset_index'],
        app.CreateRGBColor(*op['foreground_rgb']),app.CreateRGBColor(*op['background_rgb']),op['transform_with_shape'])
    if canvas is not None:pattern.Canvas=canvas
    pattern.TileWidth=op['tile_width_mm']/geo.factor;pattern.TileHeight=op['tile_height_mm']/geo.factor
    origin_x,origin_y=geo.point(op['origin_x_mm'],op['origin_y_mm'])
    pattern.OriginX=origin_x-float(shape.LeftX)
    pattern.OriginY=origin_y-float(shape.BottomY)
    pattern.RotationAngle=op['rotation_degrees'];pattern.SkewAngle=op['skew_degrees']
    pattern.MirrorFillX=op['mirror_x'];pattern.MirrorFillY=op['mirror_y'];pattern.TransformWithShape=op['transform_with_shape']
    actual=read_pattern(shape,geo);verify_pattern(actual,op)
    if op.get('canvas_rows'):
        if any(bool(pattern.Canvas.Pixel(x,y))!=(value=='1') for y,row in enumerate(op['canvas_rows']) for x,value in enumerate(row)):
            raise RuntimeError('READBACK_FAILED: native pattern pixels differ')
    if resource!=pattern_resource(op):raise RuntimeError('PRESERVATION_FAILED: pattern resource changed during application')
    return {'fill_details':{'pattern':actual},'resource':resource}
