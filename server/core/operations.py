# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native operations adapted from CubicDev1/corel-mcp (Apache-2.0).

Local changes: installed constants, true page edges/units, typed prevalidation,
native cubic paths, layer organization, and semantic readback.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from typing import Any

from core.constants import cdr, shape_type, SOURCE
from core.contracts import validate_batch
from core.codes import code_geometry
from core.dimensions import DIMENSION_OPS,read_dimension,preflight_dimension,apply_dimension,verify_dimension_number
from core.coordinates import Bounds, PageGeometry
from core.selection import selection_scope
from core.fonts import glyph_coverage, font_plan, apply_font_plan, preserve_text_format, validate_native_text
from core.appearance import read_native_styles,read_text_runs,read_text_overflow,apply_gradient,apply_outline,apply_text_style,BLENDS
from core.geometry import apply_node_edit,resolve_node,ellipse_parameters,native_curve as _native_curve
from core.color_context import read_color_context
from core.mesh_readback import read_mesh_resources
from core.mesh_placement import read_mesh_placement,MESH_AFFINE_OPS,verify_mesh_affine
from core.mesh_fills import MESH_FILL_OPS,preflight_mesh,apply_mesh
from core.mesh_node_native import MESH_NODE_OP,apply_mesh_node_plan
from core.artistic_media import ARTISTIC_CREATE,create_calligraphic,read_artistic_resources
from core.artistic_media_edit import ARTISTIC_EDIT,preflight_calligraphic,edit_calligraphic
from core.advanced_fills import (ADVANCED_FILL_OPS,preflight_fill,apply_fill,read_fill_details,read_pattern_resources,
    generated_transparency_name,read_transparency_resources,bind_transparency_resource)
from core.text_flow import (TEXT_FLOW_OP_NAMES,preflight_link_frames,preflight_unlink_frame,
    read_text_flow_state,apply_link_frames,apply_unlink_frame)
from core.node_topology import NODE_TOPOLOGY_OP_NAMES,CORNER_OP_NAMES,corner_parameters,preflight_node_topology,apply_node_topology
from core.clones import read_clone_state,CLONE_OP_NAMES,preflight_clone,apply_clone
from core.symbols import SYMBOL_OP_NAMES,preflight_symbol,apply_symbol
from core.symbol_readback import read_symbol_content
from core.repetition import preflight_repetition,apply_repetition
from core.layout import (LAYOUT_OP_NAMES,preflight_layout,apply_layout,resolve_layer,
                         layer_collection,unique_layer_name)
from core.named_styles import NAMED_STYLE_OPS,apply_named_style
from core.master_conversion import apply_master_conversion
from core.paragraph_formatting import apply_paragraph_change
from core.tables import read_table_graph,read_table,preflight_table,apply_table,TABLE_OP_NAMES
from core.pages import PAGE_OP_NAMES,apply_page_change
from core.text_path import (TEXT_PATH_OP_NAMES,preflight_fit_to_path,preflight_path_options,
    preflight_detach_from_path,apply_fit_to_path,apply_path_options,apply_detach_from_path,
    read_text_path_state)
from core.bitmaps import (inspect_bitmap,BITMAP_OPERATION_NAMES,preflight_bitmap,verify_bitmap_mutation,
    apply_rasterize_vector,apply_resample_bitmap,apply_convert_mode,apply_crop_bitmap,MODE_NAME_TO_ENUM,verify_monochrome_paint)
from core.effects import (read_effects,verify_contour,verify_effect,verify_lens_paint,
    selected_effect,edit_effect,verify_effect_edit,EFFECT_LIFECYCLE,LENSES,EXTRUDES,SHADING,ENVELOPES,
    CREATE_EFFECT_TYPES,SHADOW_TYPES,FEATHER_TYPES,FEATHER_EDGES)
from tools.text import _get_text_content, _set_text_bold, _set_text_content, _set_text_font, _set_text_size

PORTS = {"top":"cdrTopMiddle", "right":"cdrMiddleRight", "bottom":"cdrBottomMiddle", "left":"cdrMiddleLeft",
         "center":"cdrCenter", "top_left":"cdrTopLeft", "top_right":"cdrTopRight",
         "bottom_left":"cdrBottomLeft", "bottom_right":"cdrBottomRight"}
BITMAP_FILTERS = {'.png': 'cdrPNG', '.jpg': 'cdrJPEG', '.jpeg': 'cdrJPEG',
                  '.bmp': 'cdrBMP', '.tif': 'cdrTIFF', '.tiff': 'cdrTIFF'}
TRACE_TYPES = {'line_art': 'cdrTraceLineArt', 'logo': 'cdrTraceLogo',
               'detailed_logo': 'cdrTraceDetailedLogo', 'clipart': 'cdrTraceClipart',
               'low_quality_image': 'cdrTraceLowQualityImage', 'high_quality_image': 'cdrTraceHighQualityImage',
               'technical': 'cdrTraceTechnical', 'line_drawing': 'cdrTraceLineDrawing'}
NEW_EFFECTS=set(CREATE_EFFECT_TYPES)


def _bitmap_source(op):
    path = Path(op['path'])
    if not path.is_absolute() or not path.is_file() or path.suffix.lower() not in BITMAP_FILTERS:
        raise ValueError('Bitmap source must be an existing absolute PNG, JPEG, BMP or TIFF file')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    result = digest.hexdigest()
    if op.get('source_sha256') and result != op['source_sha256'].lower():
        raise ValueError('Bitmap source SHA-256 does not match')
    return result


def _safe_attr(obj: Any, name: str, default: Any = None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _walk_shapes(shapes, parent_path=None):
    for shape in shapes:
        sid = str(shape.StaticID)
        yield shape, parent_path or []
        children=_safe_attr(shape,'Shapes')
        if children is not None and int(children.Count):
            yield from _walk_shapes(children, [*(parent_path or []), sid])
        contents = _safe_attr(_safe_attr(shape, "PowerClip"), "Shapes")
        if contents is not None and int(contents.Count):
            yield from _walk_shapes(contents, [*(parent_path or []), sid, "powerclip"])


class ShapeIndex:
    def __init__(self, page):
        self.by_id = {}
        self.by_name = {}
        self.parent_paths = {}
        for shape, parent in _walk_shapes(page.Shapes):
            self.add(shape, parent)

    def add(self, shape, parent=None):
        sid = str(shape.StaticID)
        self.by_id[sid] = shape
        self.parent_paths[sid] = parent or []
        name = str(_safe_attr(shape, "Name", "") or "")
        if name:
            self.by_name.setdefault(name, []).append(shape)

    def resolve(self, target):
        target = str(target)
        for _ in range(len(getattr(self,'replacements',{}))):
            if target not in self.replacements:break
            target=self.replacements[target]
        if target in self.by_id:
            return self.by_id[target]
        matches = self.by_name.get(target, [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Ambiguous shape name on active page: {target}")
        raise ValueError(f"Shape not found on active page: {target}")


def _shape_type_name(shape):
    return shape_type(int(_safe_attr(shape, "Type", -1)))


@contextmanager
def _with_bottom_left_reference(doc):
    old = _safe_attr(doc, "ReferencePoint")
    try:
        doc.ReferencePoint = cdr("cdrBottomLeft")
        yield
    finally:
        if old is not None:
            doc.ReferencePoint = old


def _rounded(value):
    return round(float(value), 5)


def _color(color):
    if color is None:
        return None
    result = {}
    for name in ("Type", "Name", "RGBRed", "RGBGreen", "RGBBlue", "CMYKCyan", "CMYKMagenta", "CMYKYellow", "CMYKBlack"):
        value = _safe_attr(color, name)
        if isinstance(value, (str, int, float)):
            result[name] = value
    return result or None


def _curve_readback_reference(shape, geo, curve=None):
    curve=shape.Curve if curve is None else curve
    result = []
    for sub in curve.SubPaths:
        native_nodes=list(sub.Nodes)
        nodes = [tuple(_rounded(v) for v in geo.public_point(n.PositionX, n.PositionY)) for n in native_nodes]
        node_info=[{'index':int(n.Index),'type':int(n.Type)} for n in native_nodes]
        segments = []
        for seg in sub.Segments:
            item = {"type": int(seg.Type)}
            for stem in ("StartingControlPoint", "EndingControlPoint"):
                x, y = _safe_attr(seg, stem + "X"), _safe_attr(seg, stem + "Y")
                if x is not None and y is not None:
                    item[stem] = tuple(_rounded(v) for v in geo.public_point(x, y))
            segments.append(item)
        result.append({"closed": bool(sub.Closed), "nodes": nodes, "node_info":node_info,"segments": segments})
    return result


def _curve_elements_readback(elements,geo):
    """Decode the native ordered array without sampling nodes or control points."""
    result=[];current=None;controls=[];last_flags=0
    def finish():
        if current is None:return
        if controls:raise ValueError('Incomplete native cubic controls')
        if current['closed']:
            # GetCurveInfo repeats the starting node for the closing segment.
            if (not last_flags&8 or len(current['nodes'])<2
                or current['nodes'][-1]!=current['nodes'][0]):
                raise ValueError('Incomplete native closed path')
            current['nodes'].pop();current['node_info'].pop()
        result.append(current)
    for x,y,kind,node_type,flags in elements:
        point=tuple(_rounded(v) for v in geo.public_point(x,y))
        if kind==0:
            finish()
            current={'closed':bool(flags&8),'nodes':[point],
                     'node_info':[{'index':1,'type':node_type}],'segments':[]}
        elif kind==3:
            if current is None or len(controls)>=2:raise ValueError('Invalid native cubic controls')
            controls.append(point)
        elif kind in (1,2):
            if current is None or len(controls)!=(2 if kind==2 else 0):
                raise ValueError('Invalid native segment sequence')
            item={'type':kind-1}
            if controls:
                item.update(StartingControlPoint=controls[0],EndingControlPoint=controls[1])
                controls=[]
            current['segments'].append(item);current['nodes'].append(point)
            current['node_info'].append({'index':len(current['nodes']),'type':node_type})
        else:raise ValueError('Unknown native curve element type')
        last_flags=flags
    finish()
    return result


def _curve_readback(shape,geo,curve=None):
    """Use the complete native array when valid; retain full reference fallback."""
    curve=shape.Curve if curve is None else curve
    if hasattr(shape,'_oleobj_') and bool(shape.Layer.Master):
        return _curve_readback_reference(shape,geo,curve)
    getter=_safe_attr(curve,'GetCurveInfo')
    if getter is not None:
        try:
            elements=[(float(e.PositionX),float(e.PositionY),int(e.ElementType),int(e.NodeType),int(e.Flags))
                      for e in getter()]
            # pywin32 311 can alias every SAFEARRAY(RECORD) item to the first.
            if len(elements)>1 and all(e==elements[0] for e in elements[1:]):
                raise ValueError('Aliased native curve records')
            result=_curve_elements_readback(elements,geo)
            paths=curve.SubPaths
            if (len(result)!=int(paths.Count)
                or sum(len(p['nodes']) for p in result)!=int(curve.Nodes.Count)
                or sum(len(p['segments']) for p in result)!=int(curve.Segments.Count)):
                raise ValueError('Native curve counts differ from the array')
            for i,item in enumerate(result,1):
                sub=paths.Item(i)
                if (item['closed']!=bool(sub.Closed) or len(item['nodes'])!=int(sub.Nodes.Count)
                    or len(item['segments'])!=int(sub.Segments.Count)):
                    raise ValueError('Native subpath counts or closure differ')
            return result
        except Exception:
            # Array/adapter/version incompatibility never drops geometry.
            pass
    try:
        return _curve_readback_reference(shape,geo,curve)
    except Exception:
        from core.hidden_geometry import is_hidden_layer,read_hidden_geometry
        if is_hidden_layer(shape):return read_hidden_geometry(shape,detail=True)
        raise


def _curve_signature(shape, geo, curve=None):
    """Read every native curve element in one COM call, retaining controls/flags.

    No geometry is sampled. The signature covers the same 1e-5 mm precision as
    the detailed public inspection plus native node types and closure flags.
    Older hosts without GetCurveInfo retain the existing detailed reader.
    """
    curve=shape.Curve if curve is None else curve
    if hasattr(shape, '_oleobj_') and bool(shape.Layer.Master):
        # v21 can return the previous page's cached master DisplayCurve from
        # GetCurveInfo. Reuse the complete native node/segment reader, whose
        # coordinates resolve the correct page projection without an edit.
        return _curve_readback_reference(shape, geo, curve)
    getter = _safe_attr(curve, 'GetCurveInfo')
    if getter is None:
        return _curve_readback(shape, geo, curve)
    elements = []
    try:
        for item in getter():
            x, y = geo.public_point(item.PositionX, item.PositionY)
            elements.append([_rounded(x) + 0.0, _rounded(y) + 0.0,
                             int(item.ElementType), int(item.NodeType), int(item.Flags)])
    except Exception:
        from core.hidden_geometry import is_hidden_layer,read_hidden_geometry
        if is_hidden_layer(shape):return read_hidden_geometry(shape)
        raise
    # pywin32 311's SAFEARRAY(RECORD) bug aliases every entry to the first
    # record (upstream PR 2641, fixed in 312). Never trust that lossy array.
    # A real multi-element path has at least a start and a distinct element
    # type, even when all its coordinates coincide.
    if len(elements)>1 and all(value==elements[0] for value in elements[1:]):
        return _curve_readback(shape,geo,curve)
    encoded = json.dumps(elements, separators=(',', ':')).encode('ascii')
    return {'format':'corel_curve_elements_mm_v1', 'elements':len(elements),
            'sha256':hashlib.sha256(encoded).hexdigest()}


def _primitive_geometry(shape,geo,detail,native_kind=None):
    kind=int(shape.Type) if native_kind is None else int(native_kind)
    if kind not in (1,2,4,14):return {}
    if kind==14:
        # v21 returns a null DisplayCurve for a native dimension. Null is not
        # an instruction to call Shape.Curve, which is invalid for this type.
        curve=shape.DisplayCurve
        reader=lambda value,local:_curve_signature(shape,PageGeometry(0,0,geo.factor) if local else geo,value) if value is not None else None
        dimension=read_dimension(shape,geo,reader)
        dimension['display_curve_available']=curve is not None
        doc=shape.Page.Parent.Parent
        verify_dimension_number(dimension,str(shape.Dimension.TextShape.Text.Story.Text),
                                lambda value,unit:float(doc.Application.ConvertUnits(value,3,unit)))
        return {'display_curve':(_curve_readback(shape,geo,curve) if detail else _curve_signature(shape,geo,curve)) if curve is not None else None,
                'dimension':dimension}
    try:curve=shape.DisplayCurve
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return {}
    result={'display_curve':_curve_readback(shape,geo,curve) if detail else _curve_signature(shape,geo,curve)}
    if kind==4:
        result['native_shape']={name:int(getattr(shape.Polygon,name)) for name in ('Sides','Type','Sharpness')}
    elif kind==2:
        try:result['native_shape']=ellipse_parameters(shape,geo)
        except AttributeError:
            if hasattr(shape,'_oleobj_'):raise
    return result


_COLOR_FIELDS = ('Type','Name','RGBRed','RGBGreen','RGBBlue','CMYKCyan','CMYKMagenta','CMYKYellow','CMYKBlack')
def _color_query(path):
    fields=[]
    for name in _COLOR_FIELDS:
        value='.'+name
        if name.startswith('RGB'):
            value=f'iif(.Type=5,{value},null)'
        elif name.startswith('CMYK'):
            value=f'iif(.Type=2,{value},null)'
        fields.append(value)
    return path+'[array(' + ','.join(fields) + ')]'

# CQL executes these read-only, constant property queries inside Corel instead
# of making dozens of RPC calls per object. Unsupported channel getters return
# null, just as the legacy reader does. No model-supplied expression is run.
_SHAPE_QUERY = 'array(' + ','.join([
    '@com.StaticID','@com.Name','@com.Type','@com.Layer.Name',
    '@com.LeftX','@com.BottomY','@com.SizeWidth','@com.SizeHeight',
    '@com.Locked','@com.RotationAngle','@com.Fill.Type',
    _color_query('@com.Fill.UniformColor'), '@com.Outline.Type','@com.Outline.Width',
    _color_query('@com.Outline.Color'), 'iif(@com.Type=6,@com.Text.Contents,null)','iif(@com.Type=6,@com.Text.Story.Text,null)',
    'iif(@com.Type=6,array(@com.Text.Story.Font,@com.Text.Story.Size,@com.Text.Story.Bold,@com.Text.Story.Italic),null)',
    'iif(@com.Type=6,iif(@com.Text.Type=1 or @com.Text.Type=3,@com.Text.Overflow,false),false)','iif(@com.Type=3,@com.Curve.Nodes.Count,null)',
    '@com.Effects.Count']) + ')'
_SHAPE_QUERY = '@com[' + _SHAPE_QUERY.replace('@com.', '.') + ']'
_TEXT_PAINT_QUERY = '@com.Text.Story.Characters.Item(1,1)[array(' + ','.join([
    '.Start', '.Length', '.Fill.Type', _color_query('.Fill.UniformColor'),
    '.Outline.Type', '.Outline.Width', _color_query('.Outline.Color')]) + ')]'
_DIRECT_READ=object()


def _text_paint(shape, geo, story_text):
    """Use the real first character, not a paragraph frame's stale shape paint.

    Corel 2019 changes the aggregate Shape.Fill from CMYK to RGB merely when
    text flows into an empty frame. Character paint stays exact. All remaining
    character paints are independently retained by the complete run reader.
    An empty story has no character and retains its native object defaults.
    """
    if not story_text:return None
    from core.appearance import text_paint_span
    span=text_paint_span(shape)
    if span is None:return None
    if str(getattr(span,'Text',story_text[:1])).startswith(('\r','\n')) and hasattr(shape,'_oleobj_'):
        from core.appearance import read_control_range_paints
        basic=read_control_range_paints(shape,[span])[0]['basic']
        outline=basic['outline'];outline['width_mm']=_rounded(outline.pop('width_native')*geo.factor)
        if outline['type']==0:outline.update(width_mm=0,color=None)
        return basic
    evaluate=_safe_attr(shape,'Evaluate')
    if evaluate is not None:
        # v21's CQL indexed-property adapter reverses Count/Start. The direct
        # COM range above supplies the actual visible frame start.
        offset=int(getattr(span,'Start',0))
        try:values=evaluate(_TEXT_PAINT_QUERY.replace('Characters.Item(1,1)',f'Characters.Item(1,{offset+1})'))
        except Exception:values=None
        if isinstance(values,(tuple,list)) and len(values)==7 and tuple(values[:2])==(offset,1):
            fill_type,fill_color,outline_type,outline_width,outline_color=values[2:]
            color=lambda row:{k:v for k,v in zip(_COLOR_FIELDS,row) if isinstance(v,(str,int,float))} or None
            return {'fill':{'type':fill_type,'color':color(fill_color)},
                    'outline':{'type':outline_type,'width_mm':_rounded((outline_width or 0)*geo.factor),
                               'color':color(outline_color) if outline_type else None}}
    owner=span
    fill,outline=owner.Fill,owner.Outline
    def color(value):
        result=_color(value)
        if result:
            kind=result.get('Type')
            result={k:v for k,v in result.items() if not k.startswith(('RGB','CMYK'))
                    or (kind==5 and k.startswith('RGB')) or (kind==2 and k.startswith('CMYK'))}
        return result
    return {'fill':{'type':fill.Type,'color':color(_safe_attr(fill,'UniformColor'))},
            'outline':{'type':outline.Type,'width_mm':_rounded((outline.Width or 0)*geo.factor),
                       'color':color(_safe_attr(outline,'Color')) if outline.Type else None}}


def _walk_snapshot_shapes(shapes, parent_path=None):
    for shape in shapes:
        evaluate=_safe_attr(shape,'Evaluate')
        if evaluate is None:
            sid=str(shape.StaticID);kind=int(shape.Type);values=None
            contents=_safe_attr(_safe_attr(shape,'PowerClip'),'Shapes')
            clipped=int(contents.Count) if contents is not None else 0
        else:
            query=_SHAPE_QUERY[:-2]+',.PowerClip.Shapes.Count,.Shapes.Count)]'
            try:values=evaluate(query)
            except Exception:
                children=_safe_attr(shape,'Shapes')
                if children is None or not int(children.Count):raise
                # v21 contour groups have no uniform group colour. Their
                # generated child curves are read directly and fully below.
                sid=str(shape.StaticID);kind=int(shape.Type);values=_DIRECT_READ
                contents=_safe_attr(_safe_attr(shape,'PowerClip'),'Shapes')
                clipped=int(contents.Count) if contents is not None else 0
                child_count=int(children.Count)
            else:
                if not isinstance(values,(tuple,list)) or len(values)!=23:
                    raise RuntimeError('Native CQL traversal returned an unexpected structure')
                sid=str(values[0]);kind=int(values[2]);clipped=int(values[21] or 0)
                child_count=int(values[22] or 0)
                values=values[:21]
        yield shape,parent_path or [],values
        if evaluate is None:
            children=_safe_attr(shape,'Shapes');child_count=int(children.Count) if children is not None else 0
        if child_count:
            yield from _walk_snapshot_shapes(shape.Shapes,[*(parent_path or []),sid])
        if clipped:
            yield from _walk_snapshot_shapes(shape.PowerClip.Shapes,[*(parent_path or []),sid,'powerclip'])


def _batched_shape(shape, parent, page_index, geo, curve_detail, values=None,paint_cache=None,pattern_resources=None,table_metadata=None):
    if values is _DIRECT_READ:return None
    evaluate = _safe_attr(shape, 'Evaluate')
    if evaluate is None:
        return None
    v = evaluate(_SHAPE_QUERY) if values is None else values
    if not isinstance(v, (tuple,list)) or len(v) != 21:
        raise RuntimeError('Native CQL snapshot returned an unexpected structure')
    sid,name,kind,layer,left,bottom,width,height,locked,angle,fill_type,fill_color,outline_type,outline_width,outline_color,contents,story,style,overflow,node_count,effect_count=v
    # Connector relationship checks retain their existing reader.
    if int(kind) == cdr('cdrConnectorShape'):
        return None
    if fill_color[0] not in {0,2,5} or outline_color[0] not in {0,2,5}:
        return None
    color = lambda row: {key:value for key,value in zip(_COLOR_FIELDS,row) if isinstance(value,(str,int,float))} or None
    item={'shape_id':str(sid),'name':str(name or ''),'type':shape_type(int(kind)), 'native_type':int(kind),
          'page':page_index,'layer':str(layer or ''),'parent_path':parent,
          'bounds':{'x':_rounded((left-geo.left)*geo.factor),
                    'y':_rounded((geo.top-bottom-height)*geo.factor),
                    'width':_rounded(width*geo.factor),'height':_rounded(height*geo.factor)},
          'locked':bool(locked),'rotation_degrees':_rounded(angle or 0),
          'fill':{'type':fill_type,'color':color(fill_color)},
          'outline':{'type':outline_type,'width_mm':_rounded((outline_width or 0)*geo.factor),'color':color(outline_color)}}
    if item['type']=='text':
        item.update(text=str(contents if contents is not None else story or ''),editable_text=True,
                    text_style=dict(zip(('Font','Size','Bold','Italic'),style)),
                    text_overflow=bool(overflow) if isinstance(overflow,(bool,int)) and overflow in (0,1,-1) else None)
        paint=_text_paint(shape,geo,story)
        if paint is not None:item.update(paint)
        if item['outline']['type']==0:item['outline'].update(width_mm=0,color=None)
    if item['type']=='curve':
        item['curve']=_curve_readback(shape,geo) if curve_detail else _curve_signature(shape,geo)
        item['node_count']=int(node_count)
    if int(kind)==5:item.update(_bitmap_state(shape,geo))
    if int(kind) in {1,2,3,4,5,6}:
        fill_details=read_fill_details(shape,geo,pattern_resources)
        if fill_details is not None:item['fill_details']=fill_details
    clone=_clone_state(shape);item.update(clone);item.update(_symbol_state(shape))
    native_styles=(read_native_styles(shape,paint_cache,native_kind=kind,native_clone=True)
        if clone.get('clone',{}).get('parent_id') is not None else read_native_styles(shape,paint_cache,native_kind=kind))
    if native_styles is not None:item['native_styles']=native_styles
    if effect_count:item['effects']=read_effects(shape,geo,_color,int(effect_count),lambda curve:_curve_signature(shape,geo,curve))
    item.update(_primitive_geometry(shape,geo,curve_detail,native_kind=kind))
    runs=read_text_runs(shape,native_kind=kind)
    if runs is not None:
        item['text_runs']=runs
        from core.appearance import update_text_font_summary
        update_text_font_summary(item,runs)
        from core.paragraph_markers import marker_shape_metadata
        item.update(marker_shape_metadata(runs))
    item.update(_text_flow(shape,kind))
    table=table_metadata.get(str(sid)) if table_metadata is not None else None
    if table is not None:item['table']=table
    return item


def _bitmap_state(shape,geo):
    try:shape.Bitmap.Image
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return {}  # Earlier pure fixtures can omit the native image interface.
    value=inspect_bitmap(shape)
    for key in ('shape_id','name','geo'):value.pop(key,None)
    value.update(crop_curve=_curve_signature(shape,geo,shape.Bitmap.CropEnvelope),
                 source_frame=_curve_signature(shape,geo,shape.Bitmap.BoundingBoxPath))
    return {'bitmap':value}


def _text_flow(shape,native_kind):
    if int(native_kind)!=6:return {}
    try:text_type=int(shape.Text.Type)
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return {}
    if text_type not in {1,3}:return {'text_native_type':text_type}
    try:state=read_text_flow_state(shape)
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return {}  # Earlier non-COM text fixtures have no frame interface.
    state.pop('story_text');state.pop('text_runs')
    from core.text_flow import read_frame_properties
    properties=read_frame_properties(shape)
    if properties is not None:state['frame_properties']=properties
    return {'text_native_type':text_type,'text_flow':state}


def _clone_state(shape):
    state=read_clone_state(shape)
    if not state['is_clone'] and not state['clone_ids']:return {}
    return {'clone':{'parent_id':state['clone_parent_id'],'child_ids':state['clone_ids'],
        'links':None if not state['is_clone'] else {native:state[key] for key,native in (
            ('fill_linked','FillLinked'),('outline_linked','OutlineLinked'),('shape_linked','ShapeLinked'),
            ('transform_linked','TransformLinked'),('bitmap_color_mask_linked','BitmapColorMaskLinked'))}}}


def _symbol_state(shape):
    if int(shape.Type)!=23:return {}
    return {'symbol':{'definition_name':str(shape.Symbol.Definition.Name)}}


def inspect_document_raw(doc, page_index=0, include_shapes=True, max_shapes=1000,
                         *, curve_detail=True, shape_ids=None, text_query=None, use_native_batch=True,
                         region_mm=None,_geometry=None,_shapes=None,_style_names=None):
    page = doc.MasterPage if page_index == -1 else (doc.ActivePage if page_index == 0 else doc.Pages(page_index))
    geo = PageGeometry.read(doc, page) if _geometry is None else _geometry
    native_page_index=int(page.Index)
    items = []
    paint_cache={}
    truncated = False
    def append_shape(item,shape):
        if _style_names is not None:
            from core.named_style_readback import read_shape_style_links,read_style_set_paints
            links=read_shape_style_links(shape,allowed_names=_style_names)
            item['style_links']=[] if links is None else links
            if not item.get('clone'):
                paints=read_style_set_paints(shape,item['style_links'])
                if paints is not None:item.setdefault('native_styles',{}).update(paints)
        items.append(item)
    if include_shapes:
        # Corel's symbol editing layer exposes its shapes but has no native
        # Layer.Name. Keep that inapplicable field explicit and use the full
        # direct reader; the normal page CQL query asks for Layer.Name.
        if _shapes is not None:use_native_batch=False
        scoped = shape_ids is not None or text_query is not None or region_mm is not None
        collection=page.Shapes if _shapes is None else _shapes
        walker = _walk_snapshot_shapes(collection) if use_native_batch else (
            (shape,parent,None) for shape,parent in _walk_shapes(collection))
        walker=list(walker)
        table_metadata=read_table_graph(walker,geo)
        dimension_roots={str(values[0]) if values is not None and values is not _DIRECT_READ else str(candidate.StaticID)
                         for candidate,_,values in walker
                         if (int(values[2]) if values is not None and values is not _DIRECT_READ else int(candidate.Type))==14}
        embedded_patterns=[]
        artistic_groups={}
        for candidate,_,values in walker:
            if values is not None and values is not _DIRECT_READ:
                kind=int(values[2]);fill_type=int(values[10])
            else:
                kind=int(candidate.Type)
                fill_type=int(_safe_attr(_safe_attr(candidate,'Fill'),'Type',0) or 0)
            if kind==18:
                artistic_groups[str(candidate.StaticID)]=candidate
            if kind in {1,2,3,4,5,6} and fill_type==9 and int(candidate.Fill.Pattern.Type) in {1,2}:
                embedded_patterns.append(candidate)
        pattern_resources=read_pattern_resources(embedded_patterns)
        for shape, parent, cached_values in walker:
            # v21 regenerates associated dimension lines at its 0.0001mm
            # native grid on undo. Keep every node/control available for the
            # narrowly scoped restoration comparison; ordinary curves retain
            # their complete compact signatures.
            read_curve_detail=curve_detail or bool(dimension_roots.intersection(parent))
            if shape_ids is not None and str(shape.StaticID) not in shape_ids:
                continue
            if text_query is not None and (int(shape.Type) != cdr('cdrTextShape') or
                    text_query.casefold() not in _get_text_content(shape.Text).casefold()):
                continue
            if region_mm is not None:
                box = geo.read_bounds(shape)
                if (box.x + box.width < region_mm['x'] or box.y + box.height < region_mm['y'] or
                    box.x > region_mm['x'] + region_mm['width'] or box.y > region_mm['y'] + region_mm['height']):
                    continue
            if len(items) == max_shapes:
                truncated = True
                break
            if use_native_batch:
                batched = _batched_shape(shape, parent, native_page_index, geo, read_curve_detail, cached_values,paint_cache,pattern_resources,table_metadata)
                if batched is not None:
                    if hasattr(shape,'_oleobj_') and bool(shape.Layer.Master):
                        from core.master_geometry import resolve_master_geometry
                        resolve_master_geometry(batched)
                    append_shape(batched,shape)
                    continue
            b = geo.read_bounds(shape)
            item = {
                "shape_id": str(shape.StaticID), "name": str(_safe_attr(shape, "Name", "") or ""),
                "type": _shape_type_name(shape), "native_type": int(shape.Type),
                "page": int(page.Index), "layer": None if _shapes is not None else str(_safe_attr(_safe_attr(shape, "Layer"), "Name", "") or ""),
                "parent_path": parent, "bounds": {key: _rounded(value) for key, value in b.__dict__.items()},
                "locked": bool(_safe_attr(shape, "Locked", False)),
                "rotation_degrees": _rounded(_safe_attr(shape, "RotationAngle", 0) or 0),
            }
            fill = _safe_attr(shape, "Fill")
            item["fill"] = {"type": _safe_attr(fill, "Type"), "color": _color(_safe_attr(fill, "UniformColor"))}
            outline = _safe_attr(shape, "Outline")
            item["outline"] = {"type": _safe_attr(outline, "Type"),
                               "width_mm": _rounded((_safe_attr(outline, "Width", 0) or 0) * geo.factor),
                               "color": _color(_safe_attr(outline, "Color"))}
            if item["type"] == "text":
                item["text"] = _get_text_content(shape.Text)
                item["editable_text"] = True
                story = shape.Text.Story
                item["text_style"] = {name: _safe_attr(story, name) for name in ("Font", "Size", "Bold", "Italic")}
                item["text_overflow"] = read_text_overflow(shape)
                # Older pure fixtures can omit the character interface. Real
                # native read failures must never remove paint protection.
                if hasattr(story,'Characters'):
                    paint=_text_paint(shape,geo,str(story.Text))
                    if paint is not None:item.update(paint)
                if item['outline']['type']==0:item['outline'].update(width_mm=0,color=None)
            if item["type"] == "curve":
                curve = _safe_attr(shape, "Curve")
                if curve is not None:
                    item["curve"] = _curve_readback(shape, geo) if read_curve_detail else _curve_signature(shape, geo)
                    item["node_count"] = int(curve.Nodes.Count)
            if int(shape.Type)==5:item.update(_bitmap_state(shape,geo))
            if item["type"] == "connector":
                start, end = shape.Connector.StartPoint, shape.Connector.EndPoint
                item["connection"] = {
                    "source_id": str(start.Shape.StaticID), "target_id": str(end.Shape.StaticID),
                    "start": [_rounded(v) for v in geo.public_point(start.PositionX, start.PositionY)],
                    "end": [_rounded(v) for v in geo.public_point(end.PositionX, end.PositionY)],
                }
            clone=_clone_state(shape);item.update(clone);item.update(_symbol_state(shape))
            native_styles=(read_native_styles(shape,paint_cache,native_clone=True)
                if clone.get('clone',{}).get('parent_id') is not None else read_native_styles(shape,paint_cache))
            if native_styles is not None:item['native_styles']=native_styles
            if int(shape.Type) in {1,2,3,4,5,6}:
                fill_details=read_fill_details(shape,geo,pattern_resources)
                if fill_details is not None:item['fill_details']=fill_details
            effects=read_effects(shape,geo,_color,read_curve=lambda curve:_curve_signature(shape,geo,curve))
            if effects is not None:item['effects']=effects
            item.update(_primitive_geometry(shape,geo,curve_detail))
            runs=read_text_runs(shape)
            if runs is not None:
                item['text_runs']=runs
                from core.appearance import update_text_font_summary
                update_text_font_summary(item,runs)
                from core.paragraph_markers import marker_shape_metadata
                item.update(marker_shape_metadata(runs))
            item.update(_text_flow(shape,int(shape.Type)))
            table=table_metadata.get(str(shape.StaticID))
            if table is not None:item['table']=table
            append_shape(item,shape)
        masks={item['shape_id']:item for item in items if generated_transparency_name(item.get('native_styles')) is not None}
        shadow_groups={item['shape_id'] for item in items if item['native_type']==16}
        live_masks={item['shape_id']:item for item in items if item['native_type']==1
                    and item['parent_path'] and item['parent_path'][-1] in shadow_groups and item['shape_id'] not in masks}
        if masks or live_masks:
            native={str(shape.StaticID):shape for shape,_,_ in walker}
            resources=read_transparency_resources(native[sid] for sid in masks)
            resources.update(read_transparency_resources((native[sid] for sid in live_masks),implicit_generated=True))
            for sid,item in masks.items():item['native_styles']=bind_transparency_resource(item['native_styles'],resources[sid])
            for sid,item in {**masks,**live_masks}.items():item['embedded_mask_resource']=resources[sid]
        meshes = {item['shape_id']: item for item in items if item['native_type'] == 20}
        if meshes:
            native = {str(shape.StaticID): shape for shape, _, _ in walker}
            resources = read_mesh_resources(native[sid] for sid in meshes)
            for sid, item in meshes.items():
                item['mesh'] = resources[sid]
                item['mesh_placement'] = read_mesh_placement(native[sid],resources[sid],geo)
        artistic = {item['shape_id']: item for item in items if item['native_type'] == 18}
        if scoped and artistic_groups and any(item['native_type']==3 for item in items):
            inspected_ids={item['shape_id'] for item in items}
            artistic.update({sid:None for sid,group in artistic_groups.items() if sid not in artistic
                             and any(str(control.StaticID) in inspected_ids for control in group.GetLinkedShapes(6))})
        if artistic:
            native = {str(shape.StaticID): shape for shape, _, _ in walker}
            resources = read_artistic_resources(doc, (native[sid] for sid in artistic),
                                                lambda shape: _curve_readback(shape,geo))
            for item in items:
                if item['shape_id'] in resources:
                    item['artistic_media'] = resources[item['shape_id']]
    layers = []
    for layer in _safe_attr(page, "Layers", []) or []:
        layers.append({"name": str(layer.Name), "visible": bool(layer.Visible),
                       "editable": bool(layer.Editable), "printable": bool(layer.Printable)})
    if hasattr(doc,'_oleobj_'):
        from core.layout_readback import layer_record
        layers = [layer_record(layer) for layer in page.Layers]
    state = {
        "name": str(_safe_attr(doc, "FileName", "") or _safe_attr(doc, "Name", "Untitled")),
        "path": str(_safe_attr(doc, "FilePath", "") or ""), "modified": bool(_safe_attr(doc, "Dirty", _safe_attr(doc, "Modified", False))),
        "native_unit": int(_safe_attr(doc, "Unit", 3)), "reference_point": _safe_attr(doc, "ReferencePoint"),
        "pages": int(doc.Pages.Count), "current_page": int(page.Index),
        "canvas": {"width": _rounded(page.SizeWidth * geo.factor), "height": _rounded(page.SizeHeight * geo.factor),
                   "unit": "mm", "coordinate_space": "page_top_left", "x_axis": "right", "y_axis": "down",
                   "bounds_include_outline": False, "native_page_left": geo.left, "native_page_top": geo.top,
                   "native_units_to_mm": geo.factor},
        "layers": layers, "shape_count_returned": len(items), "truncated": truncated, "shapes": items,
    }
    context=read_color_context(doc)
    if context is not None:state['color_context']=context
    from core.layout_readback import native_page_layout
    state.update(native_page_layout(doc, page))
    return state


def _clone_native_proof(doc,parent,child,geo):
    """Read an actual clone in its parent's coordinate frame, without editing it."""
    pb,cb=geo.read_bounds(parent),geo.read_bounds(child)
    dx,dy=cb.x-pb.x,cb.y-pb.y
    shifted=PageGeometry(geo.left+dx/geo.factor,geo.top-dy/geo.factor,geo.factor)
    read=lambda shape,frame:inspect_document_raw(doc,shape_ids={str(shape.StaticID)},
        max_shapes=1,curve_detail=False,_geometry=frame)['shapes'][0]
    return {'parent_id':str(parent.StaticID),'child_id':str(child.StaticID),
        'source':read(parent,geo),'at_source':read(child,shifted),
        'source_native_styles':read_native_styles(parent,native_clone=True),
        'dx_mm':dx,'dy_mm':dy}


def _target_id(op):
    return str(op.get("shape_id") or op.get("target") or "")


def prepare_operations(doc, operations, *, index=None,style_plan=None,master_plan=None,paragraph_plan=None,page_plan=None):
    normalized = validate_batch(operations)
    index = ShapeIndex(doc.ActivePage) if index is None else index
    virtual = {}
    virtual_types = {}
    deleted = set()
    layers = {str(layer.Name) for layer in _safe_attr(doc.ActivePage, "AllLayers",
        _safe_attr(doc.ActivePage, 'Layers', [])) or []}
    new_layers = set()
    for op in normalized:
        name = op["op"]
        if name in PAGE_OP_NAMES:
            if len(normalized)!=1 or page_plan is None or page_plan.get('operation')!=op:
                raise ValueError('A page lifecycle operation requires its own complete document preflight')
        if name=='layer.set_master':
            if len(normalized)!=1:raise ValueError('Convert layer ownership in its own batch')
            if master_plan is None or master_plan.get('operation')!=op:
                raise ValueError('A complete layer ownership preflight is required')
        if name=='text.set_paragraph':
            if len(normalized)!=1:raise ValueError('Change paragraph formatting in its own batch')
            if paragraph_plan is None or paragraph_plan.get('operation')!=op:
                raise ValueError('A complete paragraph formatting preflight is required')
        if name in NAMED_STYLE_OPS:
            if len(normalized)!=1:raise ValueError('Change a document style in its own batch')
            if style_plan is None or style_plan.get('operation')!=op:
                raise ValueError('A complete document style preflight is required before this transaction')
        if name in {'text.create_frame','text.create_artistic','table.set_cell_text'}:
            validate_native_text(op['text'],SOURCE.get('major'))
        elif name=='text.set_content':
            validate_native_text(op['value'],SOURCE.get('major'))
        elif name.startswith('dimension.'):
            for key in ('prefix','suffix'):
                if key in op:validate_native_text(op[key],SOURCE.get('major'))
        target = _target_id(op)
        native_type = virtual_types.get(target)
        if name == ARTISTIC_CREATE:
            if len(normalized) != 1:
                raise ValueError('Create a native calligraphic stroke in its own batch')
            if op.get('layer') and op['layer'] not in layers:
                raise ValueError('Layer does not exist')
            if not bool(_layer(doc.ActivePage,op.get('layer','')).Editable):
                raise ValueError('Target artistic-media layer is locked')
            if op.get('name') and any(value in index.by_name for value in (op['name'],op['name']+' control')):
                raise ValueError('New artistic-media object names must be unique within the page')
        if name in TABLE_OP_NAMES:
            if len(normalized)!=1:raise ValueError('Change a table in its own batch')
            source=index.resolve(target) if target else None
            if name!='table.create' and (source is None or index.parent_paths[str(source.StaticID)]):
                raise ValueError('Inspect an existing top-level table before editing it')
            state=read_table(source,PageGeometry.read(doc,doc.ActivePage)) if source is not None else None
            preflight_table(op,state)
            if op.get('name') and op['name'] in index.by_name:
                raise ValueError('New object names must be unique within the page')
            if op.get('layer') and op['layer'] not in layers:raise ValueError('Layer does not exist')
            if name=='table.create' and not bool(_layer(doc.ActivePage,op.get('layer','')).Editable):
                raise ValueError('Target table layer is locked')
        if name in SYMBOL_OP_NAMES:
            if len(normalized)!=1:raise ValueError('Change symbol relationships in their own batch')
            source=index.resolve(target) if target else None
            if source is not None and index.parent_paths[str(source.StaticID)]:
                raise ValueError('Symbol operations require a top-level source')
            preflight_symbol(source,op,doc,PageGeometry.read(doc,doc.ActivePage))
            if op.get('name') and op['name'] in index.by_name:raise ValueError('New object names must be unique within the page')
            if op.get('layer') and op['layer'] not in layers:raise ValueError('Layer does not exist')
        if target:
            if target in deleted:
                raise ValueError(f"Target was deleted earlier in this batch: {target}")
            shape = virtual.get(target) if target in virtual else index.resolve(target)
            if shape is not None and name.startswith('text.') and name!='text.set_paragraph':
                from core.paragraph_markers import has_inline_markers
                if has_inline_markers(shape):
                    raise ValueError('PARAGRAPH_MARKER_EDIT_UNSUPPORTED: inspect paragraph_markers; ordinary text ranges do not address synthetic bullet/drop-cap characters')
            if name == ARTISTIC_EDIT:
                if len(normalized) != 1 or shape is None:
                    raise ValueError('Edit an existing native calligraphic stroke in its own batch')
                pair=preflight_calligraphic(shape,doc,lambda value:_curve_signature(value,PageGeometry.read(doc,doc.ActivePage)))
                if any(str(value.StaticID) not in index.by_id or index.parent_paths[str(value.StaticID)] for value in pair):
                    raise ValueError('Inspect a top-level calligraphic group and its control on the bound page')
                for value in pair:
                    relation=read_clone_state(value)
                    if relation['is_clone'] or relation['clone_ids']:
                        raise ValueError('Resolve clone relationships before editing this native stroke')
            if name in MESH_FILL_OPS or name == MESH_NODE_OP:
                if len(normalized) != 1 or shape is None or index.parent_paths[str(shape.StaticID)]:
                    raise ValueError('Change an existing top-level Mesh target in its own batch')
                preflight_mesh(shape, op)
            if shape is not None and any(int(index.by_id[p].Type)==23 for p in index.parent_paths[str(shape.StaticID)] if p in index.by_id):
                raise ValueError('Edit a symbol definition rather than its generated instance contents')
            if name=='shape.step_repeat':
                if len(normalized)!=1 or shape is None or index.parent_paths[str(shape.StaticID)]:
                    raise ValueError('Repeat an existing top-level object in its own batch')
                preflight_repetition([s for s,_ in _walk_shapes([shape])],op,index.by_name,current_count=len(index.by_id))
            if name in CLONE_OP_NAMES:
                if len(normalized)!=1 or shape is None:raise ValueError('Inspect existing objects and change clone relationships in their own batch')
                preflight_clone(shape,op,doc,PageGeometry.read(doc,doc.ActivePage))
                if int(shape.Type)==7:raise ValueError('Inspect and validate nested clone components before cloning a group')
                if index.parent_paths[str(shape.StaticID)]:raise ValueError('Clone operations require a top-level target')
            if shape is not None:
                relation=read_clone_state(shape)
                related=[*relation['clone_ids'],*([relation['clone_parent_id']] if relation['is_clone'] else [])]
                if (name in MESH_FILL_OPS or name == MESH_NODE_OP) and related:
                    raise ValueError('Resolve clone relationships before Mesh conversion or regridding')
                if any(key not in index.by_id for key in related):
                    raise ValueError('Inspect clone relationships on other pages before this edit')
                if name=='shape.delete' and related:raise ValueError('Resolve linked clone relationships before deleting a participant')
            if name in TEXT_PATH_OP_NAMES:
                if len(normalized)!=1:raise ValueError('Change a text-path relationship in its own batch')
                if shape is None:raise ValueError('Inspect existing text and path objects before fitting')
                if name=='text.fit_to_path':
                    other=index.resolve(op.get('path_shape_id') or op.get('path_target'))
                    preflight_fit_to_path(shape,other,op,doc)
                    op['path_shape_id']=str(other.StaticID)
                    if int(shape.Effects.Count) or int(other.Effects.Count):
                        raise ValueError('Inspect and resolve existing effects before fitting text')
                else:
                    validator=preflight_path_options if name=='text.path_options' else preflight_detach_from_path
                    validator(shape,op,doc)
                    relationship=read_text_path_state(shape,doc,PageGeometry.read(doc,doc.ActivePage))
                    other=index.resolve(relationship['path_shape_id'])
                    controls=[e for e in other.Effects if int(e.Type)==4]
                    if int(shape.Effects.Count)!=1 or int(other.Effects.Count)!=1 or len(controls)!=1 or int(controls[0].ControlPath.Effects.Count)!=1:
                        raise ValueError('Resolve compound effects or multiple path labels before this edit')
                participants=(str(shape.StaticID),str(other.StaticID))
                if any(key not in index.by_id or index.parent_paths[key] for key in participants):
                    raise ValueError('Text-path operations require top-level objects on the bound page')
                if str(shape.Layer.Name)!=str(other.Layer.Name):raise ValueError('Text and path must share a layer')
                if bool(other.Locked) or not bool(other.Layer.Editable):raise ValueError('Controlling path is locked')
                if name=='text.detach_from_path' and int(other.Type)==3 and int(other.Curve.SubPaths.Count)!=1:
                    raise ValueError('Separating a compound path also splits its subpaths; inspect it first')
            if name in TEXT_FLOW_OP_NAMES:
                if len(normalized)!=1:raise ValueError('Perform a text link or detach in its own batch')
                if shape is None:raise ValueError('Inspect existing paragraph frames before linking')
                if name=='text.link_frames':
                    other=index.resolve(op['target_shape_id']);preflight_link_frames(shape,other)
                else:preflight_unlink_frame(shape)
                participants=read_text_flow_state(shape)['chain_shape_ids']
                if name=='text.link_frames':participants.append(str(other.StaticID))
                if any(key not in index.by_id or index.parent_paths[key] for key in participants):
                    raise ValueError('Text flow currently requires top-level frames on the bound page')
            if shape is not None:
                native_type = int(shape.Type)
                if bool(_safe_attr(shape, "Locked", False)):
                    raise ValueError(f"Target is locked: {target}")
                if not bool(_safe_attr(shape.Layer,'Editable',True)):
                    raise ValueError(f'Target layer is locked: {target}')
                if name.startswith("text.") and int(shape.Type) != cdr("cdrTextShape"):
                    raise ValueError(f"Target is not editable text: {target}")
                if name in {"curve.set_paths","curve.node_move","curve.node_set_type"} and int(shape.Type) != cdr("cdrCurveShape"):
                    raise ValueError(f"Target is not a curve: {target}")
                if name in {'curve.node_move','curve.node_set_type'}:resolve_node(shape,op)
                if name in NODE_TOPOLOGY_OP_NAMES:preflight_node_topology(shape,op)
                if name in BITMAP_OPERATION_NAMES:
                    preflight_bitmap(shape,op)
                    if index.parent_paths[str(shape.StaticID)]:raise ValueError('Bitmap edits require a top-level source')
                if name in ADVANCED_FILL_OPS and not (name=='fill.copy' and op['source_id'] in virtual):
                    preflight_fill(shape,op,doc.Application,index.resolve(op['source_id']) if name=='fill.copy' else None)
                if name in EFFECT_LIFECYCLE:
                    chosen_effect=selected_effect(shape,op)
                    if name=='effect.bake' and index.parent_paths[str(shape.StaticID)]:
                        raise ValueError('Bake a top-level deformation source')
                    if name=='effect.separate' and int(chosen_effect.Type)==5:
                        if len(normalized)!=1 or index.parent_paths[str(shape.StaticID)]:
                            raise ValueError('Separate a top-level shadow in its own batch')
                if name=='effect.create_contour' or name in NEW_EFFECTS:
                    if native_type not in {1,2,3,4} or index.parent_paths[str(shape.StaticID)]:
                        raise ValueError('Effect requires a top-level rectangle, ellipse, polygon or curve')
                    if int(shape.Effects.Count):raise ValueError('Target already has an effect; inspect and resolve its existing effects first')
                    if name=='effect.create_envelope' and native_type!=3:raise ValueError('Envelope currently requires a native curve source')
                if name == "connector.set_ports" and int(shape.Type) != cdr("cdrConnectorShape"):
                    raise ValueError(f"Target is not a connector: {target}")
                if name == "shape.move_to_layer":
                    if index.parent_paths[str(shape.StaticID)]:
                        raise ValueError("Move the containing group instead of extracting a nested object")
                    if not bool(_safe_attr(shape.Layer, "Editable", True)):
                        raise ValueError(f"Source layer is locked: {target}")
                if name == "bitmap.trace":
                    if int(shape.Type) != cdr("cdrBitmapShape"):
                        raise ValueError("Native trace requires a bitmap object")
                    if index.parent_paths[str(shape.StaticID)]:
                        raise ValueError("Native trace requires a top-level bitmap")
                    if not bool(_safe_attr(shape.Layer, "Editable", True)):
                        raise ValueError("Bitmap source layer is locked")
            if name == "outline.set" and native_type == cdr("cdrConnectorShape") and SOURCE.get("major") == 21:
                raise ValueError("HOST_LIMITATION: Corel 2019 connector outline setters report faults after partial changes; keep its default style")
            if name == "shape.delete":
                try:effects=shape.Effects if shape is not None else ()
                except AttributeError:
                    if hasattr(shape,'_oleobj_'):raise
                    effects=()  # Older pure fixtures have no native effects interface.
                if any(int(e.Type) in {3,4} for e in effects):
                    raise ValueError('Detach path text before deleting either participant')
                if native_type!=14:
                    for candidate in index.by_id.values():
                        if int(candidate.Type)!=14 or str(candidate.StaticID) in deleted:continue
                        d=candidate.Dimension;sub=d.Angular if int(d.Type) else d.Linear
                        refs=[sub.Point1,sub.Point2]+([sub.Center] if int(d.Type) else [])
                        if any(p.Shape is not None and str(p.Shape.StaticID)==str(shape.StaticID) for p in refs):
                            raise ValueError('Delete the associated dimension before deleting its source')
                deleted.add(target)
        if name.startswith(("shape.create_","text.create_","dimension.create_")) or name in {"connector.create", "shape.group", "bitmap.import","shape.duplicate","bitmap.rasterize_vector"}:
            if op.get("name"):
                if op["name"] in virtual or op["name"] in index.by_name:
                    raise ValueError("New object names must be unique within the page")
                virtual[op["name"]] = None
                virtual_types[op["name"]] = (cdr("cdrConnectorShape") if name == "connector.create" else
                    14 if name.startswith('dimension.create_') else
                    cdr("cdrTextShape") if name.startswith("text.create_") else
                    cdr("cdrGroupShape") if name in {"shape.group","shape.create_code"} else
                    cdr("cdrCurveShape") if name in {"shape.create_curve","shape.create_spiral"} else
                    cdr("cdrBitmapShape") if name in {"bitmap.import","bitmap.rasterize_vector"} else
                    native_type if name in {'shape.duplicate','shape.create_clone'} else
                    cdr('cdrPolygonShape') if name == 'shape.create_polygon' else
                    cdr("cdrEllipseShape") if name in {"shape.create_ellipse","shape.create_arc","shape.create_pie"} else cdr("cdrRectangleShape"))
            if op.get("layer") and op["layer"] not in layers:
                raise ValueError(f"Layer does not exist: {op['layer']}")
        if name == "layer.create":
            if op.get('scope') == 'master':
                if len(normalized) != 1:raise ValueError('Create a master layer in its own batch')
                unique_layer_name(doc,doc.ActivePage,op['name'],'master')
            if op["name"] in layers:
                raise ValueError("Layer already exists")
            layers.add(op["name"])
            new_layers.add(op["name"])
        if name in LAYOUT_OP_NAMES:
            if len(normalized) != 1:raise ValueError('Manage layer structure or document background in its own batch')
            preflight_layout(doc,doc.ActivePage,op)
        if name == 'shape.create_code':
            # Resolve dependencies, checksums and encoder capacity before the
            # command group starts, including when an earlier op creates a layer.
            code_geometry(op)
        if name in DIMENSION_OPS:
            if len(normalized)!=1:raise ValueError('Create or edit an associative dimension in its own batch')
            if name.startswith('dimension.create_') and op.get('name') and op['name']+' label' in index.by_name:
                raise ValueError('Generated dimension label name already exists')
            preflight_dimension(op,index,PageGeometry.read(doc,doc.ActivePage))
        if name=='effect.bake' and len(normalized)!=1:raise ValueError('Bake a deformation in its own batch')
        if name in NEW_EFFECTS:
            for key in ('other_shape_id','template_id'):
                reference=op.get(key)
                if reference and reference not in virtual:
                    other=index.resolve(reference)
                    if target and shape is not None and str(other.StaticID)==str(shape.StaticID):raise ValueError('Effect source and reference must differ')
                    if bool(other.Locked) or not bool(other.Layer.Editable):raise ValueError('Effect reference is locked')
                    if index.parent_paths[str(other.StaticID)] or int(other.Effects.Count):raise ValueError('Effect reference must be a top-level object without effects')
                    if key=='template_id' and (int(other.Type)!=3 or int(other.Curve.SubPaths.Count)!=1 or not other.Curve.SubPaths(1).Closed or int(other.Curve.Nodes.Count)!=4):
                        raise ValueError('Envelope template must be a closed four-node curve')
        if name == "shape.move_to_layer":
            if op["layer"] not in layers:
                raise ValueError(f"Layer does not exist: {op['layer']}")
            if op["layer"] not in new_layers:
                _layer(doc.ActivePage, op["layer"],op.get('layer_scope'))
        if name == 'layer.set_flags':
            if len(normalized)!=1:raise ValueError('Change layer flags in their own batch')
            resolve_layer(doc,doc.ActivePage,op['layer'],op.get('scope') or 'page')
        if name == 'shape.duplicate' and target not in virtual:
            if index.parent_paths[str(shape.StaticID)]:raise ValueError('Duplicate a top-level object or its containing group')
            if int(shape.Type)==cdr('cdrGroupShape') and len(normalized)!=1:raise ValueError('Duplicate a group in its own batch')
        if name == 'shape.order' and len(normalized)!=1:
            raise ValueError('Change object order in its own batch')
        if name == 'shape.order' and op.get('reference_id'):
            reference=index.resolve(op['reference_id'])
            if str(reference.StaticID)==str(shape.StaticID):raise ValueError('Ordering needs a distinct reference')
            if index.parent_paths[str(shape.StaticID)]!=index.parent_paths[str(reference.StaticID)] or str(shape.Layer.Name)!=str(reference.Layer.Name):
                raise ValueError('Relative order requires objects in the same parent/layer')
        if name == 'text.set_style' and shape is not None and 'start' in op:
            if op['start']+op['count']>len(str(shape.Text.Story.Text)):raise ValueError('Character range exceeds story')
        if name in {'powerclip.add','powerclip.extract','shape.ungroup'}:
            if len(normalized)!=1:raise ValueError('Change hierarchy in its own batch')
            if index.parent_paths[str(shape.StaticID)]:raise ValueError('Hierarchy operations require a top-level target')
            if name=='powerclip.add':
                container=index.resolve(op['container_id'])
                if str(container.StaticID)==str(shape.StaticID):raise ValueError('A PowerClip cannot contain itself')
                if int(container.Type) not in (1,2,3,4) or index.parent_paths[str(container.StaticID)]:
                    raise ValueError('PowerClip container must be a top-level native vector shape')
                if bool(container.Locked) or not bool(container.Layer.Editable):raise ValueError('PowerClip container is locked')
                if str(shape.Layer.Name)!=str(container.Layer.Name):raise ValueError('PowerClip inputs must share a layer')
            elif name=='powerclip.extract':
                clip=_safe_attr(shape,'PowerClip')
                if clip is None or int(clip.Shapes.Count)==0:raise ValueError('Target has no PowerClip contents')
            elif int(shape.Type)!=cdr('cdrGroupShape'):raise ValueError('Ungroup requires a native group')
        if name=='shape.align' and op['reference']=='shape':
            reference=index.resolve(op['reference_id'])
            if str(reference.StaticID)==str(shape.StaticID):raise ValueError('Alignment needs a distinct reference')
        if name == "bitmap.import":
            _bitmap_source(op)
            if op.get("layer") and op["layer"] not in new_layers:
                _layer(doc.ActivePage, op["layer"])
        if name == "bitmap.trace":
            if len(normalized) != 1:
                raise ValueError("Trace a bitmap in its own batch")
            if op.get("name") and op["name"] in index.by_name:
                raise ValueError("Trace output name must be unique within the page")
        if name == "shape.boolean":
            if len(normalized) != 1:
                raise ValueError("Perform a boolean operation in its own batch")
            source, target_shape = index.resolve(op['source_id']), index.resolve(op['target_id'])
            if str(source.StaticID) == str(target_shape.StaticID):
                raise ValueError('Boolean source and target must be distinct')
            supported = {cdr('cdrRectangleShape'), cdr('cdrEllipseShape'), cdr('cdrCurveShape'), cdr('cdrPolygonShape')}
            for item in (source, target_shape):
                if int(item.Type) not in supported or index.parent_paths[str(item.StaticID)]:
                    raise ValueError('Boolean inputs must be top-level vector shapes')
                if bool(_safe_attr(item, 'Locked', False)) or not bool(_safe_attr(item.Layer, 'Editable', True)):
                    raise ValueError('Boolean inputs and their layers must be editable')
            if op.get('name') and op['name'] in index.by_name:
                raise ValueError('Boolean output name must be unique within the page')
        if name == "shape.group":
            for sid in op["shape_ids"]:
                if sid not in virtual:
                    index.resolve(sid)
        if name == "connector.create":
            for target in (op["source_id"], op["target_id"]):
                if target not in virtual:
                    index.resolve(target)
        if name in {"text.create_frame", "text.create_artistic"}:
            font_plan(op["font_family"], op["text"], op.get("fallback_font_family"))
            if op.get('paragraph_effects'):
                if len(normalized)!=1:raise ValueError('Create a paragraph-effect frame in its own batch')
                from core.paragraph_effects import preflight_effect_creation
                preflight_effect_creation(op['text'],op['paragraph_effects'])
        elif name == "text.set_style" and op.get("font_family") and target not in virtual:
            content=str(index.resolve(target).Text.Story.Text)
            if 'start'in op:content=content[op['start']:op['start']+op['count']]
            font_plan(op["font_family"], content, op.get("fallback_font_family"))
        elif name == "text.set_content" and target not in virtual:
            shape = index.resolve(target)
            glyph_coverage(str(shape.Text.Story.Font), op["value"])
        if name in {"append_page", "page.append", "page.add", "add_page"} and len(normalized) > 1:
            raise ValueError("Append a page in its own batch, then bind it explicitly")
    return normalized


def font_reports(doc, operations, *, index=None):
    reports = []
    index = ShapeIndex(doc.ActivePage) if index is None else index
    for number, op in enumerate(operations):
        if op["op"] in {"text.create_frame", "text.create_artistic"}:
            reports.append({"operation": number, **font_plan(op["font_family"], op["text"], op.get("fallback_font_family"))})
        elif op["op"] == "text.set_style" and op.get("font_family"):
            target = _target_id(op)
            if target in index.by_id or target in index.by_name:
                content=str(index.resolve(target).Text.Story.Text)
                if 'start'in op:content=content[op['start']:op['start']+op['count']]
                reports.append({"operation": number, **font_plan(op["font_family"], content, op.get("fallback_font_family"))})
        elif op["op"] == "text.set_content":
            target = _target_id(op)
            if target in index.by_id or target in index.by_name:
                story = index.resolve(target).Text.Story
                family = str(story.Font or "")
                if family:
                    reports.append({"operation": number, **glyph_coverage(family, op["value"])})
                else:
                    reports.append({"operation": number, "coverage_status": "mixed_native_font_ranges",
                                    "requires_native_preview": True,
                                    "warning": "Mixed native font ranges are preserved by minimal character edits; review the native preview for changed text."})
    return reports


def _layer(page, name, scope=None):
    if not name:
        return page.ActiveLayer
    collection = page.Layers if scope == 'page' else _safe_attr(page,'AllLayers',page.Layers)
    matches = [layer for layer in collection if str(layer.Name) == name
               and (scope != 'master' or bool(layer.Master))]
    if len(matches) != 1:
        raise ValueError(f"Layer does not exist or is ambiguous: {name}")
    if not bool(matches[0].Editable):
        raise ValueError(f"Layer is locked: {name}")
    return matches[0]


def _position(shape, left, bottom):
    if hasattr(shape, "SetPositionEx"):
        shape.SetPositionEx(cdr("cdrBottomLeft"), left, bottom)
    else:  # Pure Python fixtures only.
        shape.SetPosition(left, bottom)


def _create_code(doc, page, geo, op, index):
    """Build editable modules with existing native curves; no image import."""
    geometry=code_geometry(op)
    layer=_layer(page,op['layer'])
    rectangles=geometry['black_rectangles']
    background=[op['x'],op['y'],geometry['width_mm'],geometry['height_mm']]
    selected=doc.Application.CreateShapeRange()
    parts=[]
    def path(rect):
        x,y,w,h=rect
        return {'start':[x,y],'segments':[
            {'kind':'line','end':[x+w,y]},
            {'kind':'line','end':[x+w,y+h]},
            {'kind':'line','end':[x,y+h]}],'closed':True}
    for color,rects in [([255,255,255],[background]),([0,0,0],rectangles)]:
        for offset in range(0,len(rects),90):
            chunk=rects[offset:offset+90]
            part=layer.CreateCurve(_native_curve(doc,geo,[path(rect) for rect in chunk]))
            part.Name=''
            part.Fill.ApplyUniformFill(doc.Application.CreateRGBColor(*color))
            part.Outline.SetNoOutline()
            part.Transparency.ApplyNoTransparency()
            part.OverprintFill=False
            if int(part.Transparency.Type)!=0 or bool(part.OverprintFill):
                raise RuntimeError('READBACK_FAILED: code modules must be opaque without overprint')
            actual=_curve_readback(part,geo)
            if len(actual)!=len(chunk):raise RuntimeError('READBACK_FAILED: code module count differs')
            for rect,native in zip(chunk,actual):
                x,y,w,h=rect
                wanted=[[x,y],[x+w,y],[x+w,y+h],[x,y+h]]
                nodes=native['nodes']
                if (not native['closed'] or len(nodes)!=4 or
                        any(s!={'type':0} for s in native['segments']) or
                        len({tuple(p) for p in nodes})!=4):
                    raise RuntimeError('READBACK_FAILED: code rectangle is not a closed native rectangle')
                # Native closure starts at the final endpoint. Accept a cyclic
                # start only; order, direction and every coordinate stay exact
                # within Corel's observed 0.0001 mm internal coordinate grid.
                if not any(all(abs(a-b)<=0.000051 for p,q in zip(wanted,nodes[k:]+nodes[:k])
                               for a,b in zip(p,q)) for k in range(4)):
                    raise RuntimeError('READBACK_FAILED: code module coordinates differ')
            selected.Add(part)
            parts.append({'shape_id':str(part.StaticID),'curve':_curve_signature(part,geo),
                          'rgb':color,'node_count':4*len(chunk)})
    group=selected.Group()
    root=str(group.StaticID)
    fresh=ShapeIndex(page)
    created=set(fresh.by_id)-set(index.by_id)
    expected={root,*[p['shape_id'] for p in parts]}
    if created!=expected or set(index.by_id)-set(fresh.by_id):
        raise RuntimeError('PRESERVATION_FAILED: code creation changed unexpected object identities')
    if any(fresh.parent_paths[p['shape_id']]!=[root] for p in parts):
        raise RuntimeError('READBACK_FAILED: code parts are not in the created group')
    for key in created-{root}:index.add(fresh.by_id[key],fresh.parent_paths[key])
    return group,{'created_ids':sorted(created),'code_parts':parts,
                  'code_geometry':{k:v for k,v in geometry.items() if k!='black_rectangles'},
                  'rectangle_count':len(rectangles)}


def apply_operations_raw(doc, operations, on_operation=None, *, index=None,
                         source_content=None,defer_content_proofs=False,mesh_plan=None,mesh_sources=None,style_plan=None,master_plan=None,paragraph_plan=None,page_plan=None):
    page = doc.ActivePage
    index = ShapeIndex(page) if index is None else index
    operations = prepare_operations(doc, operations,index=index,style_plan=style_plan,master_plan=master_plan,paragraph_plan=paragraph_plan,page_plan=page_plan)
    geo = PageGeometry.read(doc, page)
    mesh_sources={} if mesh_sources is None else dict(mesh_sources)
    results = []
    for number, op in enumerate(operations):
        try:
            name = op["op"]
            shape = index.resolve(_target_id(op)) if _target_id(op) else None
            mesh_step_before=None
            if shape is not None and int(shape.Type)==20 and name in MESH_AFFINE_OPS:
                sid=str(shape.StaticID)
                if sid not in mesh_sources:
                    mesh_sources.update(read_mesh_resources([shape]))
                mesh_step_before={'bounds':geo.read_bounds(shape).__dict__,
                    'rotation_degrees':float(shape.RotationAngle),
                    'mesh_placement':read_mesh_placement(shape,mesh_sources[sid],geo)}
                mesh_reference_point=int(doc.ReferencePoint)
                # Record the exact starting affine frame. An inverse floating
                # transform in v21 Undo can otherwise expand cached Mesh bounds.
                shape.SetMatrix(*shape.GetMatrix())
            if name in PAGE_OP_NAMES:
                page_info=apply_page_change(doc,op,page_plan)
            elif name=='layer.set_master':
                master_info=apply_master_conversion(doc,op,master_plan)
            elif name=='text.set_paragraph':
                paragraph_info=apply_paragraph_change(doc,op,paragraph_plan,shape)
            elif name in NAMED_STYLE_OPS:
                style_info=apply_named_style(doc,op,shape)
                style_info['affected_shape_ids']=style_plan['affected_ids']
            elif name == ARTISTIC_CREATE:
                shape,artistic_info=create_calligraphic(doc,_layer(page,op.get('layer','')),op)
                created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
                artistic_info['created_ids']=[str(s.StaticID) for s,_ in created]
                for s,p in created:index.add(s,p)
            elif name == ARTISTIC_EDIT:
                old_ids=set(index.by_id)
                shape,artistic_info=edit_calligraphic(doc,shape,op)
                index=ShapeIndex(page)
                artistic_info.update(created_ids=sorted(set(index.by_id)-old_ids),
                                     deleted_ids=sorted(old_ids-set(index.by_id)))
            elif name in TABLE_OP_NAMES:
                shape,table_info=apply_table(shape,op,doc,geo)
                if name=='table.create':
                    shape.Name=op.get('name') or f'agent_{shape.StaticID}'
                # Structural edits create/remove cell and text descendants.
                # Rebuild the index from the actual page, never infer their IDs.
                index=ShapeIndex(page)
            elif name in CLONE_OP_NAMES:
                source=shape
                before_clone_styles=read_native_styles(source,native_clone=True) if name=='shape.create_clone' else None
                shape,clone_info=apply_clone(shape,op,doc,geo)
                if name=='shape.create_clone':
                    clone_info.update(source_native_styles_before=before_clone_styles,created_ids=[str(shape.StaticID)])
            elif name in SYMBOL_OP_NAMES:
                before_roots=([shape] if name=='symbol.define' else list(shape.Shapes)) if shape is not None else None
                symbol_before=(source_content if source_content is not None else
                    read_symbol_content(doc,before_roots,page_proof=True)) if before_roots is not None else None
                native,symbol_info=apply_symbol(shape,op,doc,geo)
                if name=='symbol.detach':
                    roots=[native.Item(i) for i in range(1,int(native.Count)+1)]
                    shape=None
                else:
                    shape=native
                    shape.Name=op.get('name') or f'agent_{shape.StaticID}'
                    roots=list(shape.Shapes)
                symbol_info.update(symbol_before=symbol_before,content_root_ids=[str(s.StaticID) for s in roots])
                if not defer_content_proofs:symbol_info['symbol_after']=read_symbol_content(doc,roots,page_proof=True)
            elif name == "text.set_content":
                anchor=geo.read_bounds(shape)
                _set_text_content(shape.Text, op["value"])
                left,top=geo.point(anchor.x,anchor.y)
                _position(shape,left,top-shape.SizeHeight)
            elif name in TEXT_PATH_OP_NAMES:
                before_path=read_text_path_state(shape,doc,geo)
                other=index.resolve(op['path_shape_id']) if name=='text.fit_to_path' else index.resolve(before_path['path_shape_id'])
                if name=='text.fit_to_path':path_info=apply_fit_to_path(shape,other,op,doc,geo)
                elif name=='text.path_options':path_info=apply_path_options(shape,op,doc,geo)
                else:path_info=apply_detach_from_path(shape,op,doc,geo)
                after_path=read_text_path_state(shape,doc,geo)
                text_path_info={'text_path_before':before_path,'text_path_after':after_path,
                    'path_shape_id':str(other.StaticID),'text_path_participant_ids':[str(shape.StaticID),str(other.StaticID)],
                    'native_text_type':int(shape.Text.Type)}
            elif name in TEXT_FLOW_OP_NAMES:
                old_ids=set(index.by_id)
                # Do not create/activate scratch documents inside Corel's
                # command group. Empty control paints use native CompareWith
                # here and complete resource/style readback after EndGroup.
                transaction_runs=lambda item:read_text_runs(item,defer_control_paints=True)
                flow_info=(apply_link_frames(shape,index.resolve(op['target_shape_id']),op=op,read_runs=transaction_runs)
                    if name=='text.link_frames' else apply_unlink_frame(shape,op=op,read_runs=transaction_runs))
                fresh=ShapeIndex(page)
                if set(fresh.by_id)-old_ids!=set(flow_info.get('created_ids',[])) or old_ids-set(fresh.by_id)!=set(flow_info.get('deleted_ids',[])):
                    raise RuntimeError('PRESERVATION_FAILED: text flow changed unrelated object identities')
                if 'replaced_source_id'in flow_info:
                    if not hasattr(index,'replacements'):index.replacements={}
                    index.replacements[flow_info['replaced_source_id']]=flow_info['shape_id']
                    shape=fresh.by_id[flow_info['shape_id']]
                index.by_id=fresh.by_id;index.by_name=fresh.by_name;index.parent_paths=fresh.parent_paths
            elif name == "text.set_style":
                anchor=geo.read_bounds(shape)
                if any(key in op for key in ('italic','underline','strikethrough','position','horizontal_shift','vertical_shift',
                                            'alignment','character_spacing','word_spacing','line_spacing','start')):
                    apply_text_style(shape,op)
                    left,top=geo.point(anchor.x,anchor.y)
                    _position(shape,left,top-shape.SizeHeight)
                    item={'index':number,'op':name,'shape_id':str(shape.StaticID),'name':str(shape.Name)}
                    results.append(item)
                    if on_operation is not None:on_operation(item,len(operations))
                    continue
                changed=[]
                if 'font_size_pt' in op:changed.append('Size')
                if 'bold' in op:changed.append('Bold')
                with preserve_text_format(shape.Text.Story,changed):
                    if op.get("font_family"):
                        _set_text_font(shape.Text, op["font_family"])
                    if op.get("font_size_pt"):
                        _set_text_size(shape.Text, op["font_size_pt"])
                    if "bold" in op:
                        _set_text_bold(shape.Text, op["bold"])
                    if op.get("fallback_font_family"):
                        apply_font_plan(shape.Text, font_plan(op["font_family"], str(shape.Text.Story.Text), op["fallback_font_family"]))
                left,top=geo.point(anchor.x,anchor.y)
                _position(shape,left,top-shape.SizeHeight)
            elif name in {"shape.move", "shape.resize", "shape.set_bounds"}:
                current = geo.read_bounds(shape)
                if name == "shape.set_bounds":
                    b = Bounds(**op["bounds"])
                elif name == "shape.move":
                    b = Bounds(op["x"], op["y"], current.width, current.height)
                else:
                    b = Bounds(current.x, current.y, op["width"], op["height"])
                left, bottom, _, _ = geo.rectangle(b)
                if name != "shape.move":
                    shape.SetSize(b.width / geo.factor, b.height / geo.factor)
                _position(shape, left, bottom)
            elif name in {"shape.create_rectangle", "shape.create_ellipse"}:
                left, bottom, right, top = geo.rectangle(Bounds(**op["bounds"]))
                layer = _layer(page, op["layer"])
                if name.endswith("rectangle"):
                    radius = op["corner_radius"]
                    shape = layer.CreateRectangle(left, top, right, bottom, radius, radius, radius, radius)
                else:
                    shape = layer.CreateEllipse(left, top, right, bottom)
            elif name in {'shape.create_arc','shape.create_pie'}:
                left,bottom,right,top=geo.rectangle(Bounds(**op['ellipse_bounds']))
                shape=_layer(page,op['layer']).CreateEllipse(left,top,right,bottom,
                    op['start_angle_degrees'],op['end_angle_degrees'],name=='shape.create_pie')
                shape.Ellipse.Clockwise=op['clockwise']
            elif name in {"text.create_frame", "text.create_artistic"}:
                left, bottom, right, top = geo.rectangle(Bounds(**op["bounds"]))
                layer = _layer(page, op["layer"])
                if name == "text.create_frame":
                    shape = layer.CreateParagraphText(left, top, right, bottom, op["text"])
                else:
                    shape = layer.CreateArtisticText(left, bottom, op["text"])
                _set_text_font(shape.Text, op["font_family"])
                _set_text_size(shape.Text, op["font_size_pt"])
                _set_text_bold(shape.Text, op["bold"])
                apply_font_plan(shape.Text, font_plan(op["font_family"], op["text"], op.get("fallback_font_family")))
                if op.get('paragraph_effects'):
                    from core.paragraph_effects import apply_created_paragraph_effects
                    created_paragraph_info=apply_created_paragraph_effects(shape,op['paragraph_effects'],geo.factor)
                if name == "text.create_artistic":
                    _position(shape, left, top - shape.SizeHeight)
            elif name == "shape.create_curve":
                shape = _layer(page, op["layer"]).CreateCurve(_native_curve(doc, geo, op["paths"]))
            elif name == 'shape.create_code':
                shape,code_info=_create_code(doc,page,geo,op,index)
            elif name in DIMENSION_OPS:
                reader=lambda curve,local:_curve_signature(shape,PageGeometry(0,0,geo.factor) if local else geo,curve) if curve is not None else None
                shape,dimension_info=apply_dimension(doc,page,geo,op,index,reader)
                if name.startswith('dimension.create_'):
                    for created,parent in _walk_shapes(page.Shapes):
                        if str(created.StaticID) in dimension_info['created_ids'] and str(created.StaticID)!=str(shape.StaticID):
                            index.add(created,parent)
            elif name == 'shape.create_polygon':
                left,bottom,right,top=geo.rectangle(Bounds(**op['bounds']))
                shape=_layer(page,op['layer']).CreatePolygon(left,top,right,bottom,op['sides'],1,1,op['star'],op['star_complexity'])
            elif name == 'shape.create_spiral':
                left,bottom,right,top=geo.rectangle(Bounds(**op['bounds']))
                shape=_layer(page,op['layer']).CreateSpiral(left,top,right,bottom,op['revolutions'],
                    0 if op['kind']=='symmetric' else 1,op['growth_rate'])
            elif name == "bitmap.import":
                source_hash = _bitmap_source(op)
                layer = _layer(page, op["layer"])
                image_filter = layer.ImportEx(op['path'], cdr(BITMAP_FILTERS[Path(op['path']).suffix.lower()]),
                                              doc.Application.CreateStructImportOptions())
                image_filter.Finish()
                imported = [(item, parent) for item, parent in _walk_shapes(page.Shapes)
                            if str(item.StaticID) not in index.by_id]
                if len(imported) != 1 or int(imported[0][0].Type) != cdr('cdrBitmapShape'):
                    raise RuntimeError('Bitmap import did not create exactly one bitmap')
                if _bitmap_source(op) != source_hash:
                    raise RuntimeError('Bitmap source changed during import')
                shape = imported[0][0]
                bounds = Bounds(**op['bounds'])
                left, bottom, _, _ = geo.rectangle(bounds)
                shape.SetSize(bounds.width / geo.factor, bounds.height / geo.factor)
                _position(shape, left, bottom)
            elif name == "bitmap.trace":
                source_id = str(shape.StaticID)
                settings = shape.Bitmap.Trace(cdr(TRACE_TYPES[op['trace_type']]), op['smoothing'],
                    op['detail_percent'], cdr('cdrColorMixed'), cdr('cdrCustom'), 0, False,
                    op['remove_background'], False)
                trace_info = {'curve_count': int(settings.CurveCount), 'node_count': int(settings.NodeCount)}
                if bool(settings.DeleteOriginalObject):
                    raise RuntimeError('Native trace unexpectedly selected source deletion')
                traced = settings.Finish()
                roots = list(traced)
                if not roots:
                    raise RuntimeError('Native trace produced no objects')
                root_ids = {str(item.StaticID) for item in roots}
                created = [(item, parent) for item, parent in _walk_shapes(page.Shapes)
                           if str(item.StaticID) not in index.by_id]
                if not root_ids.issubset({str(item.StaticID) for item, _ in created}) or any(
                        str(item.StaticID) not in root_ids and not root_ids.intersection(parent)
                        for item, parent in created):
                    raise RuntimeError('Native trace created unexpected objects')
                for root in roots:
                    root.Name = (op['name'] if len(roots) == 1 and op['name'] else
                                 f"{op['name'] or 'agent_trace'}_{root.StaticID}")
                for item, parent in created:
                    index.add(item, parent)
                trace_info.update(source_shape_id=source_id, output_shape_ids=[str(item.StaticID) for item in roots],
                                  created_ids=[str(item.StaticID) for item, _ in created])
                shape = roots[0]
            elif name == "shape.boolean":
                source, target_shape = index.resolve(op['source_id']), index.resolve(op['target_id'])
                method = {'union': 'Weld', 'intersect': 'Intersect', 'subtract': 'Trim'}[op['mode']]
                shape = getattr(source, method)(target_shape, True, True)
                created = [(item, parent) for item, parent in _walk_shapes(page.Shapes)
                           if str(item.StaticID) not in index.by_id]
                if shape is None or len(created) != 1 or str(created[0][0].StaticID) != str(shape.StaticID):
                    raise RuntimeError('Boolean operation did not create exactly one new shape')
                shape.Name = op['name'] or f"agent_boolean_{shape.StaticID}"
                index.add(shape, created[0][1])
            elif name == "curve.set_paths":
                shape.Curve.CopyAssign(_native_curve(doc, geo, op["paths"]))
            elif name == MESH_NODE_OP:
                mesh_info=apply_mesh_node_plan(shape,mesh_plan,doc)
            elif name in MESH_FILL_OPS:
                shape,mesh_info=apply_mesh(shape,op,doc)
            elif name in ADVANCED_FILL_OPS:
                fill_info=apply_fill(shape,op,doc.Application,geo,index.resolve(op['source_id']) if name=='fill.copy' else None)
            elif name in {'curve.node_move','curve.node_set_type'}:
                node_proof=apply_node_edit(shape,op,geo,_curve_readback)
            elif name in NODE_TOPOLOGY_OP_NAMES:
                node_proof=apply_node_topology(shape,op,geo,_curve_readback)
            elif name in BITMAP_OPERATION_NAMES:
                old_ids=set(index.by_id)
                if name=='bitmap.rasterize_vector':
                    bitmap_info=apply_rasterize_vector(op,doc,shape)
                    fresh=ShapeIndex(page)
                    if set(fresh.by_id)-old_ids!=set(bitmap_info['created_ids']) or old_ids-set(fresh.by_id)!=set(bitmap_info['deleted_ids']):
                        raise RuntimeError('PRESERVATION_FAILED: rasterization changed unrelated object identities')
                    shape=fresh.by_id[bitmap_info['created_shape_id']]
                    value=_bitmap_state(shape,geo)['bitmap']
                    if value['mode_code']!=int(MODE_NAME_TO_ENUM[op['mode']]) or value['transparent']!=op['transparent']:
                        raise RuntimeError('READBACK_FAILED: rasterization mode or alpha differs')
                    if any(abs(value[k]-op['resolution'])>1 for k in ('dpi_x','dpi_y')):
                        raise RuntimeError('READBACK_FAILED: rasterization resolution exceeds integer-pixel rounding')
                    bitmap_info['bitmap_after']=value
                    index.by_id=fresh.by_id;index.by_name=fresh.by_name;index.parent_paths=fresh.parent_paths
                else:
                    bitmap_before=_bitmap_state(shape,geo)['bitmap']
                    bitmap_style=str(shape.Style.ToString())
                    if name=='bitmap.convert_mode':
                        original=shape;source_id=str(original.StaticID);source_name=str(original.Name)
                        source_state=inspect_document_raw(doc,max_shapes=1,curve_detail=False,shape_ids={source_id})['shapes'][0]
                        # v21's in-place bitmap Undo loses dormant paint state.
                        # Native duplicate/convert/delete restores the complete
                        # original on Undo and preserves Corel's redo history.
                        shape=original.Duplicate()
                    if name=='bitmap.resample':bitmap_info=apply_resample_bitmap(op,shape)
                    elif name=='bitmap.convert_mode':bitmap_info=apply_convert_mode(op,shape)
                    else:bitmap_info=apply_crop_bitmap(op,shape,doc,geo,lambda curve:_curve_signature(shape,geo,curve))
                    monochrome=name=='bitmap.convert_mode' and op['mode']=='black_white'
                    if not monochrome and str(shape.Style.ToString())!=bitmap_style:
                        if not shape.Style.StringAssign(bitmap_style):raise RuntimeError('READBACK_FAILED: bitmap object style restore failed')
                    if name=='bitmap.convert_mode' and op['mode']=='duotone':
                        # v21 rebuilds the duotone display palette only when
                        # drawing resumes. Resolve it before recording native
                        # image data; the complete palette remains protected.
                        native_app=doc.Application;was_optimized=bool(native_app.Optimization)
                        try:
                            native_app.Optimization=False;native_app.Refresh()
                        finally:native_app.Optimization=was_optimized
                    bitmap_after=_bitmap_state(shape,geo)['bitmap']
                    verify_bitmap_mutation(bitmap_before,bitmap_after,op,bitmap_info)
                    bitmap_info.update(bitmap_before=bitmap_before,bitmap_after=bitmap_after)
                    if name=='bitmap.convert_mode':
                        shape.Name=source_name;shape.OrderFrontOf(original)
                        result_id=str(shape.StaticID)
                        result_state=inspect_document_raw(doc,max_shapes=1,curve_detail=False,shape_ids={result_id})['shapes'][0]
                        if monochrome:verify_monochrome_paint(source_state,result_state)
                        else:
                            preserved={**source_state,'shape_id':result_id,'bitmap':result_state['bitmap']}
                            if preserved!=result_state:raise RuntimeError('PRESERVATION_FAILED: bitmap replacement changed unrelated object properties')
                        original.Delete()
                        fresh=ShapeIndex(page)
                        if set(fresh.by_id)-old_ids!={result_id} or old_ids-set(fresh.by_id)!={source_id}:
                            raise RuntimeError('PRESERVATION_FAILED: bitmap replacement changed unrelated identities')
                        if not hasattr(index,'replacements'):index.replacements={}
                        index.replacements[source_id]=result_id
                        index.by_id=fresh.by_id;index.by_name=fresh.by_name;index.parent_paths=fresh.parent_paths
                        bitmap_info.update(replaced_source_id=source_id,created_ids=[result_id],deleted_ids=[source_id])
            elif name=='effect.create_contour':
                effect=shape.CreateContour({'inside':0,'outside':1}[op['direction']],op['offset_mm']/geo.factor,
                    op['steps'],0,None,doc.Application.CreateRGBColor(*op['fill_rgb']),None)
                verify_contour(read_effects(shape,geo,_color),op)
                group_id=str(effect.Contour.ContourGroup.StaticID)
                created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
                if not created or any(str(s.StaticID)!=group_id and group_id not in p for s,p in created):
                    raise RuntimeError('READBACK_FAILED: contour created unrelated objects')
                for s,p in created:index.add(s,p)
            elif name in NEW_EFFECTS:
                participants=[str(shape.StaticID)]
                template_curve=None
                if name=='effect.create_blend':
                    other=index.resolve(op['other_shape_id']);participants.append(str(other.StaticID))
                    effect=shape.CreateBlend(other,op['steps'],0,0,0,0,False,None,False,0,0,False)
                elif name=='effect.create_lens':
                    lens_paint_before={'type':int(shape.Fill.Type),'color':_color(shape.Fill.UniformColor)}
                    effect=shape.CreateLens(LENSES[op['mode']],op['amount'],
                        doc.Application.CreateRGBColor(*op['color_rgb']),doc.Application.CreateRGBColor(*op['second_color_rgb']),0)
                    verify_lens_paint(lens_paint_before,{'type':int(shape.Fill.Type),'color':_color(shape.Fill.UniformColor)},op)
                elif name=='effect.create_envelope':
                    other=index.resolve(op['template_id'])
                    template_curve=_curve_signature(other,geo,other.Curve)
                    effect=shape.CreateEnvelopeFromShape(other,ENVELOPES[op['mode']],op['keep_lines'],0)
                elif name=='effect.create_extrude':
                    x,y=geo.point(op['vanishing_point_x'],op['vanishing_point_y'])
                    effect=shape.CreateExtrude(EXTRUDES[op['kind']],1,x,y,op['depth'],SHADING[op['shading']],
                        doc.Application.CreateRGBColor(*op['color_rgb']),doc.Application.CreateRGBColor(*op['shading_color_rgb']),0,45,None,False)
                elif name=='effect.create_shadow':
                    effect=shape.CreateDropShadow(SHADOW_TYPES[op['kind']],op['opacity'],op['feather'],
                        op['offset_x_mm']/geo.factor,-op['offset_y_mm']/geo.factor,
                        doc.Application.CreateRGBColor(*op['color_rgb']),FEATHER_TYPES[op['feather_type']],
                        FEATHER_EDGES[op['feather_edge']],op['perspective_angle_degrees'],
                        op['perspective_stretch'],op['fade'],BLENDS[op['blend_mode']])
                elif name=='effect.create_perspective':
                    if 'horizontal_x' not in op:
                        # v21 silently ignores the vertical-only optional
                        # arguments. Its public perspective setters work.
                        effect=shape.CreatePerspective()
                        perspective=effect.Perspective
                        x,y=geo.point(op['vertical_x'],op['vertical_y'])
                        perspective.VertVanishingPointX=x;perspective.VertVanishingPointY=y
                        perspective.UseVertVanishingPoint=True
                    else:
                        points=list(geo.point(op['horizontal_x'],op['horizontal_y']))
                        if 'vertical_x'in op:points.extend(geo.point(op['vertical_x'],op['vertical_y']))
                        effect=shape.CreatePerspective(*points)
                else:
                    x,y=geo.point(op['origin_x'],op['origin_y'])
                    if name=='effect.create_push_pull':effect=shape.CreatePushPullDistortion(x,y,op['amplitude'])
                    elif name=='effect.create_zipper':
                        effect=shape.CreateZipperDistortion(x,y,op['amplitude'],op['frequency'],op['random'],op['smooth'],op['local'])
                    else:effect=shape.CreateTwisterDistortion(x,y,op['angle_degrees'])
                native_effects=read_effects(shape,geo,_color,read_curve=lambda curve:_curve_signature(shape,geo,curve))
                verify_effect(native_effects,op,geo,participants,template_curve)
                group_ids={part[key] for e in native_effects for part in e.values() if isinstance(part,dict)
                    for key in ('group_id','bevel_group_id') if key in part}
                created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
                if any(str(s.StaticID) not in group_ids and not group_ids.intersection(p) for s,p in created):
                    raise RuntimeError('READBACK_FAILED: effect created unrelated objects')
                for s,p in created:index.add(s,p)
            elif name in EFFECT_LIFECYCLE:
                baked_curve=(_curve_signature(shape,geo,shape.Curve if int(shape.Type)==3 else shape.DisplayCurve)
                             if name=='effect.bake' else None)
                paint_before={key:str(shape.Style.GetPropertyAsString(key)) for key in ('fill','outline','transparency')}
                style_before=str(shape.Style.ToString()) if name in {'effect.remove','effect.separate'} else None
                old_effects=read_effects(shape,geo,_color,read_curve=lambda curve:_curve_signature(shape,geo,curve))
                chosen=old_effects[op['effect_index']-1]
                roots={part[key] for part in chosen.values() if isinstance(part,dict)
                    for key in ('group_id','bevel_group_id') if key in part}
                old_generated={sid for sid in index.by_id if sid in roots or roots.intersection(index.parent_paths[sid])}
                participants={str(shape.StaticID)}
                if chosen['native_type']==0:participants.update(chosen['blend'][key] for key in ('start_shape_id','end_shape_id'))
                old_ids=set(index.by_id)
                edit_info=edit_effect(shape,op,doc,geo) or {}
                # v21 extrude Clear resets even latent paint colours. Property
                # setters merge rather than restore; the official complete
                # style serialization preserves the exact original overrides.
                if style_before is not None and any(json.loads(str(shape.Style.GetPropertyAsString(key)))!=json.loads(value)
                        for key,value in paint_before.items()):
                    if not shape.Style.StringAssign(style_before):
                        raise RuntimeError('READBACK_FAILED: native source style restore failed')
                changed_effects=read_effects(shape,geo,_color,read_curve=lambda curve:_curve_signature(shape,geo,curve))
                verify_effect_edit(old_effects,changed_effects,op,
                    native_mode_reset=edit_info.get('perspective_mode_reset'))
                if name=='effect.bake' and (int(shape.Type)!=3 or _curve_signature(shape,geo)!=baked_curve):
                    raise RuntimeError('READBACK_FAILED: native conversion changed the complete visual curve')
                fresh=ShapeIndex(page)
                created_ids=set(fresh.by_id)-old_ids;deleted_ids=old_ids-set(fresh.by_id)
                if not deleted_ids.issubset(old_generated):raise RuntimeError('PRESERVATION_FAILED: effect deleted unrelated objects')
                if name=='effect.separate' and chosen['native_type']==5:
                    parts=edit_info.get('separated_shadow_parts',[])
                    if created_ids!={part['new_id'] for part in parts} or deleted_ids!=old_generated:
                        raise RuntimeError('PRESERVATION_FAILED: separated shadow changed an unexpected object scope')
                elif any(sid not in roots and not roots.intersection(fresh.parent_paths[sid]) for sid in created_ids):
                    raise RuntimeError('PRESERVATION_FAILED: effect created unrelated objects')
                index.by_id=fresh.by_id;index.by_name=fresh.by_name;index.parent_paths=fresh.parent_paths
                lifecycle_info={'created_ids':sorted(created_ids),'deleted_ids':sorted(deleted_ids),
                    'effect_participant_ids':sorted(participants),'generated_ids_before':sorted(old_generated),
                    'generated_root_ids':sorted(roots),'effects_before':old_effects,'effects_after':changed_effects}
                if name=='effect.bake':lifecycle_info['baked_curve_before']=baked_curve
                lifecycle_info.update(edit_info)
            elif name in {"fill.set_rgb", "fill.set_cmyk"}:
                values = [int(v) for v in op["value"]]
                if hasattr(doc, "Application"):
                    color = doc.Application.CreateRGBColor(*values) if name.endswith("rgb") else doc.Application.CreateCMYKColor(*values)
                    shape.Fill.ApplyUniformFill(color)
                elif name.endswith("rgb"):
                    shape.Fill.UniformColor.RGBAssign(*values)
                else:
                    shape.Fill.UniformColor.CMYKAssign(*values)
            elif name == "fill.remove":
                shape.Fill.ApplyNoFill()
            elif name == 'fill.set_gradient':
                apply_gradient(shape,op,doc.Application)
            elif name in {'transparency.set_uniform','transparency.remove'}:
                if name.endswith('remove'):shape.Transparency.ApplyNoTransparency()
                else:
                    shape.Transparency.ApplyUniformTransparency(op['percent'])
                    shape.Transparency.MergeMode=BLENDS[op['blend_mode']]
            elif name == "outline.set":
                apply_outline(shape,op,geo,doc.Application if hasattr(doc,'Application') else None)
            elif name == "shape.delete":
                # Corel invalidates every getter on the deleted COM object.
                # Capture its identity and known descendants while still alive.
                deleted_id=str(shape.StaticID);deleted_name=str(shape.Name)
                old_ids=set(index.by_id)
                expected_deleted={key for key,parent in index.parent_paths.items()
                                  if key==deleted_id or deleted_id in parent}
                if int(shape.Type)==14:expected_deleted.add(str(shape.Dimension.TextShape.StaticID))
                shape.Delete()
                fresh=ShapeIndex(page)
                if old_ids-set(fresh.by_id)!=expected_deleted or set(fresh.by_id)-old_ids:
                    raise RuntimeError('PRESERVATION_FAILED: deletion changed unexpected object identities')
                index.by_id=fresh.by_id;index.by_name=fresh.by_name;index.parent_paths=fresh.parent_paths
                item={'index':number,'op':name,'shape_id':deleted_id,'name':deleted_name,
                      'deleted_ids':sorted(expected_deleted)}
                results.append(item)
                if on_operation is not None:on_operation(item,len(operations))
                continue
            elif name == "shape.rotate":
                shape.Rotate(op["angle_degrees"] - float(shape.RotationAngle))
            elif name == 'shape.flip':
                shape.Flip({'horizontal':1,'vertical':2,'both':3}[op['axis']])
            elif name == 'shape.skew':
                shape.Skew(op['angle_x'],op['angle_y'])
            elif name == 'shape.order':
                method={'front':'OrderToFront','back':'OrderToBack','forward':'OrderForwardOne','backward':'OrderBackOne','front_of':'OrderFrontOf','behind':'OrderBackOf'}[op['position']]
                getattr(shape,method)(*([index.resolve(op['reference_id'])] if op['position'] in {'front_of','behind'} else []))
            elif name == 'shape.duplicate':
                shape=shape.Duplicate(op['offset_x_mm']/geo.factor,-op['offset_y_mm']/geo.factor)
                shape.Name=op['name']
                created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
                for s,p in created:index.add(s,p)
            elif name=='shape.step_repeat':
                instances,repetition_info=apply_repetition(doc,shape,op,geo,source_content=source_content,
                                                          defer_content_proofs=defer_content_proofs)
                created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
                for s,p in created:index.add(s,p)
                shape=index.by_id[instances[0]['shape_id']]
            elif name=='shape.align':
                reference=(Bounds(0,0,page.SizeWidth*geo.factor,page.SizeHeight*geo.factor)
                           if op['reference']=='page' else geo.read_bounds(index.resolve(op['reference_id'])))
                px=reference.x+{'left':0,'center':0.5,'right':1}.get(op.get('horizontal'),0)*reference.width
                py=reference.y+{'top':0,'center':0.5,'bottom':1}.get(op.get('vertical'),0)*reference.height
                horizontal={'left':2,'center':3,'right':1}.get(op.get('horizontal'),0)
                vertical={'top':1,'center':3,'bottom':2}.get(op.get('vertical'),0)
                # AlignToPage includes outline extents on this host. The newer
                # native entry explicitly excludes them, matching our contract.
                # pywin32 generated the optional Rect default as integer 0;
                # pass a null IDispatch explicitly instead of that invalid value.
                # Despite being on Shape, v21 applies this method to the active
                # selection. Scope it to this object and restore the exact
                # previous selection, including the empty-selection case.
                with selection_scope(doc,shape):
                    shape.AlignAndDistribute(horizontal,vertical,4,0,False,2,*geo.point(px,py),None)
            elif name=='powerclip.add':
                container=index.resolve(op['container_id'])
                shape.AddToPowerClip(container,0)  # cdrFalse: preserve exact content position
            elif name=='powerclip.extract':
                shape.PowerClip.ExtractShapes()
            elif name=='shape.ungroup':
                hierarchy_info={'shape_id':str(shape.StaticID),'name':str(shape.Name)}
                (shape.UngroupAllEx if op['recursive'] else shape.UngroupEx)()
                shape=None
            elif name == "layer.create":
                (doc.MasterPage if op.get('scope') == 'master' else page).CreateLayer(op["name"])
            elif name == 'layer.set_flags':
                scope=op.get('scope') or 'page'
                layer=resolve_layer(doc,page,op['layer'],scope)
                def set_flags(item):
                    for arg,attr in [('visible','Visible'),('editable','Editable'),('printable','Printable')]:
                        if arg in op:setattr(item,attr,op[arg])
                set_flags(layer)
                if scope == 'master':
                    # Explicit global scope sets the requested flags on every
                    # page, including existing per-page visibility overrides.
                    try:
                        for other in doc.Pages:
                            other.Activate()
                            set_flags(resolve_layer(doc,other,op['layer'],'page_master'))
                    finally:page.Activate()
            elif name in LAYOUT_OP_NAMES:
                content_ids=[]
                if name == 'layer.delete':
                    layer=resolve_layer(doc,page,op['layer'],op.get('scope') or 'page')
                    content_ids=[str(part.StaticID) for part,_,_ in _walk_snapshot_shapes(layer.Shapes)]
                layout_info=apply_layout(doc,page,op,content_ids=content_ids)
            elif name == "shape.move_to_layer":
                shape.MoveToLayer(_layer(page, op["layer"],op.get('layer_scope')))
            elif name == "shape.group":
                selected = doc.Application.CreateShapeRange()
                for sid in op["shape_ids"]:
                    selected.Add(index.resolve(sid))
                shape = selected.Group()
            elif name == "connector.create":
                start = index.resolve(op["source_id"]).SnapPoints.BBox(cdr(PORTS[op["source_port"]]))
                end = index.resolve(op["target_id"]).SnapPoints.BBox(cdr(PORTS[op["target_port"]]))
                shape = _layer(page, op["layer"]).CreateConnector(start, end)
            elif name == "connector.set_ports":
                if op.get("source_port"):
                    source = shape.Connector.StartPoint.Shape
                    shape.Connector.StartPoint = source.SnapPoints.BBox(cdr(PORTS[op["source_port"]]))
                if op.get("target_port"):
                    target = shape.Connector.EndPoint.Shape
                    shape.Connector.EndPoint = target.SnapPoints.BBox(cdr(PORTS[op["target_port"]]))
            elif name in {'append_page','page.append','page.add','add_page'}:
                bound_page=page
                doc.AddPages(1)
                page = doc.Pages.Last
                page.Activate()
                page.SetSize(op["width_mm"] / geo.factor, op["height_mm"] / geo.factor)
                # Native page coordinates and ruler origins follow the active
                # page. Keep the session's original page active until the caller
                # explicitly binds the new page.
                bound_page.Activate()
            else:raise ValueError(f'Operation has no native implementation: {name}')
            item = {"index": number, "op": name}
            if name in PAGE_OP_NAMES:item.update(page_info)
            if name=='layer.set_master':item.update(master_info)
            if name=='text.set_paragraph':item.update(paragraph_info)
            if name in NAMED_STYLE_OPS:item.update(style_info)
            if name in LAYOUT_OP_NAMES:item.update(layout_info)
            if mesh_step_before is not None:
                mesh_step_after={'bounds':geo.read_bounds(shape).__dict__,
                    'rotation_degrees':float(shape.RotationAngle),
                    'mesh_placement':read_mesh_placement(shape,mesh_sources[sid],geo)}
                item['mesh_affine']=verify_mesh_affine(mesh_step_before,mesh_step_after,op,mesh_reference_point)
            if name in {'curve.node_move','curve.node_set_type'}:item['local_geometry']=node_proof
            if name in NODE_TOPOLOGY_OP_NAMES:item['local_topology']=node_proof
            if name in CORNER_OP_NAMES:item['corner_request']=corner_parameters(op)
            if name in BITMAP_OPERATION_NAMES:item.update(bitmap_info)
            if name in ADVANCED_FILL_OPS:item.update(fill_info)
            if name in MESH_FILL_OPS:item.update(mesh_info)
            if name == MESH_NODE_OP:item.update(mesh_info)
            if name in {ARTISTIC_CREATE,ARTISTIC_EDIT}:item.update(artistic_info)
            if name == 'shape.create_code':item.update(code_info)
            if name=='text.create_frame' and op.get('paragraph_effects'):item.update(created_paragraph_info)
            if name == 'shape.create_spiral':
                item['native_spiral']={'revolutions':op['revolutions'],'kind':op['kind'],
                    'growth_rate':op['growth_rate'],'curve':_curve_signature(shape,geo)}
            if name in DIMENSION_OPS:item.update(dimension_info)
            if name in TEXT_FLOW_OP_NAMES:item.update(flow_info)
            if name in TEXT_PATH_OP_NAMES:item.update(text_path_info)
            if name in CLONE_OP_NAMES:item.update(clone_info)
            if name in SYMBOL_OP_NAMES:item.update(symbol_info)
            if name in TABLE_OP_NAMES:item.update(table_info)
            if name=='shape.step_repeat':item.update(repetition_info,created_ids=[str(s.StaticID) for s,_ in created])
            if name=='effect.create_contour':item.update(created_ids=[str(s.StaticID) for s,_ in created],effect_group_id=group_id)
            if name in NEW_EFFECTS:item.update(created_ids=[str(s.StaticID) for s,_ in created],effect_participant_ids=participants)
            if name in EFFECT_LIFECYCLE:item.update(lifecycle_info)
            if name=='shape.ungroup':item.update(hierarchy_info)
            if shape is not None:
                if name.startswith(("shape.create_","text.create_","dimension.create_")) or name in {"shape.group", "connector.create", "bitmap.import"}:
                    shape.Name = op.get("name") or f"agent_{shape.StaticID}"
                    index.add(shape)
                item.update(shape_id=str(shape.StaticID), name=str(_safe_attr(shape, "Name", "") or ""))
                relation=read_clone_state(shape)
                if relation['is_clone'] or relation['clone_ids']:
                    parent=index.resolve(relation['clone_parent_id']) if relation['is_clone'] else shape
                    item['clone_proofs']=[_clone_native_proof(doc,parent,child,geo) for child in parent.Clones]
            if name == 'bitmap.import':
                item['source_sha256'] = source_hash
            if name == 'bitmap.trace':
                item.update(trace_info)
            if name == 'shape.duplicate':item['created_ids']=[str(s.StaticID) for s,_ in created]
            if name in {"append_page", "page.append", "page.add", "add_page"}:
                item.update(page_index=int(page.Index), total_pages=int(doc.Pages.Count),
                            width_mm=float(page.SizeWidth) * geo.factor, height_mm=float(page.SizeHeight) * geo.factor)
            results.append(item)
            if on_operation is not None:
                on_operation(item, len(operations))
        except Exception as exc:
            raise RuntimeError(f"NATIVE_OPERATION_FAILED at {number} ({op['op']}): {exc}") from exc
    # EndGroup can regenerate native objects. Keep the final batch geometry
    # checked inside this group, including later edits on the same target.
    # Reuse the maintained index; do not walk the whole document again.
    replaced={r['replaced_source_id']:r['shape_id'] for r in results if 'replaced_source_id' in r}
    corner_signatures={}
    for receipt in results:
        if receipt['op'] not in CORNER_OP_NAMES:continue
        sid=receipt['shape_id']
        for _ in range(len(replaced)):
            if sid not in replaced:break
            sid=replaced[sid]
        if sid not in corner_signatures:
            target=index.by_id.get(sid)
            corner_signatures[sid]=_curve_signature(target,geo) if target is not None and int(target.Type)==3 else None
        receipt['corner_final_curve']=corner_signatures[sid]
    mesh_final={}
    for receipt in results:
        if 'mesh_affine' not in receipt:continue
        sid=receipt['shape_id'];source=mesh_sources[sid]
        for _ in range(len(replaced)):
            if sid not in replaced:break
            sid=replaced[sid]
        if sid not in mesh_final:
            target=index.by_id.get(sid)
            mesh_final[sid]=(read_mesh_placement(target,source,geo),_rounded(target.RotationAngle)) if target is not None and int(target.Type)==20 else (None,None)
        receipt['mesh_final_placement'],receipt['mesh_final_angle']=mesh_final[sid]
    return results
