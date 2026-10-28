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
from core.coordinates import Bounds, PageGeometry
from core.fonts import glyph_coverage, font_plan, apply_font_plan, preserve_text_format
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
        if int(_safe_attr(shape, "Type", -1)) == cdr("cdrGroupShape"):
            yield from _walk_shapes(shape.Shapes, [*(parent_path or []), sid])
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


def _curve_readback(shape, geo):
    result = []
    for sub in shape.Curve.SubPaths:
        nodes = [tuple(_rounded(v) for v in geo.public_point(n.PositionX, n.PositionY)) for n in sub.Nodes]
        segments = []
        for seg in sub.Segments:
            item = {"type": int(seg.Type)}
            for stem in ("StartingControlPoint", "EndingControlPoint"):
                x, y = _safe_attr(seg, stem + "X"), _safe_attr(seg, stem + "Y")
                if x is not None and y is not None:
                    item[stem] = tuple(_rounded(v) for v in geo.public_point(x, y))
            segments.append(item)
        result.append({"closed": bool(sub.Closed), "nodes": nodes, "segments": segments})
    return result


def _curve_signature(shape, geo):
    """Read every native curve element in one COM call, retaining controls/flags.

    No geometry is sampled. The signature covers the same 1e-5 mm precision as
    the detailed public inspection plus native node types and closure flags.
    Older hosts without GetCurveInfo retain the existing detailed reader.
    """
    getter = _safe_attr(shape.Curve, 'GetCurveInfo')
    if getter is None:
        return _curve_readback(shape, geo)
    elements = []
    for item in getter():
        x, y = geo.public_point(item.PositionX, item.PositionY)
        elements.append([_rounded(x) + 0.0, _rounded(y) + 0.0,
                         int(item.ElementType), int(item.NodeType), int(item.Flags)])
    encoded = json.dumps(elements, separators=(',', ':')).encode('ascii')
    return {'format':'corel_curve_elements_mm_v1', 'elements':len(elements),
            'sha256':hashlib.sha256(encoded).hexdigest()}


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
    'iif(@com.Type=6,iif(@com.Text.Type=1 or @com.Text.Type=3,@com.Text.Overflow,false),false)','iif(@com.Type=3,@com.Curve.Nodes.Count,null)']) + ')'
_SHAPE_QUERY = '@com[' + _SHAPE_QUERY.replace('@com.', '.') + ']'


def _walk_snapshot_shapes(shapes, parent_path=None):
    for shape in shapes:
        evaluate=_safe_attr(shape,'Evaluate')
        if evaluate is None:
            sid=str(shape.StaticID);kind=int(shape.Type);values=None
            contents=_safe_attr(_safe_attr(shape,'PowerClip'),'Shapes')
            clipped=int(contents.Count) if contents is not None else 0
        else:
            query=_SHAPE_QUERY[:-2]+',.PowerClip.Shapes.Count)]'
            values=evaluate(query)
            if not isinstance(values,(tuple,list)) or len(values)!=21:
                raise RuntimeError('Native CQL traversal returned an unexpected structure')
            sid=str(values[0]);kind=int(values[2]);clipped=int(values[20] or 0)
            values=values[:20]
        yield shape,parent_path or [],values
        if kind==cdr('cdrGroupShape'):
            yield from _walk_snapshot_shapes(shape.Shapes,[*(parent_path or []),sid])
        if clipped:
            yield from _walk_snapshot_shapes(shape.PowerClip.Shapes,[*(parent_path or []),sid,'powerclip'])


def _batched_shape(shape, parent, page_index, geo, curve_detail, values=None):
    evaluate = _safe_attr(shape, 'Evaluate')
    if evaluate is None:
        return None
    v = evaluate(_SHAPE_QUERY) if values is None else values
    if not isinstance(v, (tuple,list)) or len(v) != 20:
        raise RuntimeError('Native CQL snapshot returned an unexpected structure')
    sid,name,kind,layer,left,bottom,width,height,locked,angle,fill_type,fill_color,outline_type,outline_width,outline_color,contents,story,style,overflow,node_count=v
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
                    text_style=dict(zip(('Font','Size','Bold','Italic'),style)),text_overflow=bool(overflow))
    if item['type']=='curve':
        item['curve']=_curve_readback(shape,geo) if curve_detail else _curve_signature(shape,geo)
        item['node_count']=int(node_count)
    return item


def inspect_document_raw(doc, page_index=0, include_shapes=True, max_shapes=1000,
                         *, curve_detail=True, shape_ids=None, text_query=None, use_native_batch=True,
                         region_mm=None):
    page = doc.ActivePage if page_index == 0 else doc.Pages(page_index)
    geo = PageGeometry.read(doc, page)
    items = []
    truncated = False
    if include_shapes:
        scoped = shape_ids is not None or text_query is not None or region_mm is not None
        walker = _walk_snapshot_shapes(page.Shapes) if use_native_batch and not scoped else (
            (shape,parent,None) for shape,parent in _walk_shapes(page.Shapes))
        for shape, parent, cached_values in walker:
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
                batched = _batched_shape(shape, parent, int(page.Index), geo, curve_detail, cached_values)
                if batched is not None:
                    items.append(batched)
                    continue
            b = geo.read_bounds(shape)
            item = {
                "shape_id": str(shape.StaticID), "name": str(_safe_attr(shape, "Name", "") or ""),
                "type": _shape_type_name(shape), "native_type": int(shape.Type),
                "page": int(page.Index), "layer": str(_safe_attr(_safe_attr(shape, "Layer"), "Name", "") or ""),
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
                item["text_overflow"] = bool(_safe_attr(shape.Text, "Overflow", False))
            if item["type"] == "curve":
                curve = _safe_attr(shape, "Curve")
                if curve is not None:
                    item["curve"] = _curve_readback(shape, geo) if curve_detail else _curve_signature(shape, geo)
                    item["node_count"] = int(curve.Nodes.Count)
            if item["type"] == "connector":
                start, end = shape.Connector.StartPoint, shape.Connector.EndPoint
                item["connection"] = {
                    "source_id": str(start.Shape.StaticID), "target_id": str(end.Shape.StaticID),
                    "start": [_rounded(v) for v in geo.public_point(start.PositionX, start.PositionY)],
                    "end": [_rounded(v) for v in geo.public_point(end.PositionX, end.PositionY)],
                }
            items.append(item)
    layers = []
    for layer in _safe_attr(page, "Layers", []) or []:
        layers.append({"name": str(layer.Name), "visible": bool(layer.Visible),
                       "editable": bool(layer.Editable), "printable": bool(layer.Printable)})
    return {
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


def _target_id(op):
    return str(op.get("shape_id") or op.get("target") or "")


def prepare_operations(doc, operations):
    normalized = validate_batch(operations)
    index = ShapeIndex(doc.ActivePage)
    virtual = {}
    virtual_types = {}
    deleted = set()
    layers = {str(layer.Name) for layer in _safe_attr(doc.ActivePage, "Layers", []) or []}
    new_layers = set()
    for op in normalized:
        name = op["op"]
        target = _target_id(op)
        native_type = virtual_types.get(target)
        if target:
            if target in deleted:
                raise ValueError(f"Target was deleted earlier in this batch: {target}")
            shape = virtual.get(target) if target in virtual else index.resolve(target)
            if shape is not None:
                native_type = int(shape.Type)
                if bool(_safe_attr(shape, "Locked", False)):
                    raise ValueError(f"Target is locked: {target}")
                if name.startswith("text.") and int(shape.Type) != cdr("cdrTextShape"):
                    raise ValueError(f"Target is not editable text: {target}")
                if name == "curve.set_paths" and int(shape.Type) != cdr("cdrCurveShape"):
                    raise ValueError(f"Target is not a curve: {target}")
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
                deleted.add(target)
        if name.startswith("shape.create_") or name.startswith("text.create_") or name in {"connector.create", "shape.group", "bitmap.import"}:
            if op.get("name"):
                if op["name"] in virtual or op["name"] in index.by_name:
                    raise ValueError("New object names must be unique within the page")
                virtual[op["name"]] = None
                virtual_types[op["name"]] = (cdr("cdrConnectorShape") if name == "connector.create" else
                    cdr("cdrTextShape") if name.startswith("text.create_") else
                    cdr("cdrGroupShape") if name == "shape.group" else
                    cdr("cdrCurveShape") if name == "shape.create_curve" else
                    cdr("cdrBitmapShape") if name == "bitmap.import" else
                    cdr("cdrEllipseShape") if name == "shape.create_ellipse" else cdr("cdrRectangleShape"))
            if op.get("layer") and op["layer"] not in layers:
                raise ValueError(f"Layer does not exist: {op['layer']}")
        if name == "layer.create":
            if op["name"] in layers:
                raise ValueError("Layer already exists")
            layers.add(op["name"])
            new_layers.add(op["name"])
        if name == "shape.move_to_layer":
            if op["layer"] not in layers:
                raise ValueError(f"Layer does not exist: {op['layer']}")
            if op["layer"] not in new_layers:
                _layer(doc.ActivePage, op["layer"])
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
        elif name == "text.set_style" and op.get("font_family") and target not in virtual:
            font_plan(op["font_family"], str(index.resolve(target).Text.Story.Text), op.get("fallback_font_family"))
        elif name == "text.set_content" and target not in virtual:
            shape = index.resolve(target)
            glyph_coverage(str(shape.Text.Story.Font), op["value"])
        if name in {"append_page", "page.append", "page.add", "add_page"} and len(normalized) > 1:
            raise ValueError("Append a page in its own batch, then bind it explicitly")
    return normalized


def font_reports(doc, operations):
    reports = []
    index = ShapeIndex(doc.ActivePage)
    for number, op in enumerate(operations):
        if op["op"] in {"text.create_frame", "text.create_artistic"}:
            reports.append({"operation": number, **font_plan(op["font_family"], op["text"], op.get("fallback_font_family"))})
        elif op["op"] == "text.set_style" and op.get("font_family"):
            target = _target_id(op)
            if target in index.by_id or target in index.by_name:
                reports.append({"operation": number, **font_plan(op["font_family"], str(index.resolve(target).Text.Story.Text), op.get("fallback_font_family"))})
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


def _layer(page, name):
    if not name:
        return page.ActiveLayer
    matches = [layer for layer in page.Layers if str(layer.Name) == name]
    if len(matches) != 1:
        raise ValueError(f"Layer does not exist or is ambiguous: {name}")
    if not bool(matches[0].Editable):
        raise ValueError(f"Layer is locked: {name}")
    return matches[0]


def _native_curve(doc, geo, paths):
    curve = doc.Application.CreateCurve(doc)
    for path in paths:
        sub = curve.CreateSubPath(*geo.point(*path["start"]))
        for segment in path["segments"]:
            end = geo.point(*segment["end"])
            if segment["kind"] == "line":
                sub.AppendLineSegment(*end)
            else:
                sub.AppendCurveSegment2(*end, *geo.point(*segment["c1"]), *geo.point(*segment["c2"]))
        sub.Closed = path["closed"]
    return curve


def _position(shape, left, bottom):
    if hasattr(shape, "SetPositionEx"):
        shape.SetPositionEx(cdr("cdrBottomLeft"), left, bottom)
    else:  # Pure Python fixtures only.
        shape.SetPosition(left, bottom)


def apply_operations_raw(doc, operations, on_operation=None):
    operations = prepare_operations(doc, operations)
    page = doc.ActivePage
    geo = PageGeometry.read(doc, page)
    index = ShapeIndex(page)
    results = []
    for number, op in enumerate(operations):
        try:
            name = op["op"]
            shape = index.resolve(_target_id(op)) if _target_id(op) else None
            if name == "text.set_content":
                anchor=geo.read_bounds(shape)
                _set_text_content(shape.Text, op["value"])
                left,top=geo.point(anchor.x,anchor.y)
                _position(shape,left,top-shape.SizeHeight)
            elif name == "text.set_style":
                anchor=geo.read_bounds(shape)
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
                if name == "text.create_artistic":
                    _position(shape, left, top - shape.SizeHeight)
            elif name == "shape.create_curve":
                shape = _layer(page, op["layer"]).CreateCurve(_native_curve(doc, geo, op["paths"]))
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
            elif name == "outline.set":
                if op["width_mm"] == 0:
                    shape.Outline.SetNoOutline()
                else:
                    shape.Outline.Width = op["width_mm"] / geo.factor
                    shape.Outline.Color.RGBAssign(*op["rgb"])
            elif name == "shape.delete":
                shape.Delete()
            elif name == "shape.rotate":
                shape.Rotate(op["angle_degrees"] - float(shape.RotationAngle))
            elif name == "layer.create":
                page.CreateLayer(op["name"])
            elif name == "shape.move_to_layer":
                shape.MoveToLayer(_layer(page, op["layer"]))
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
            else:
                doc.AddPages(1)
                page = doc.Pages.Last
                page.Activate()
                page.SetSize(op["width_mm"] / geo.factor, op["height_mm"] / geo.factor)
            item = {"index": number, "op": name}
            if shape is not None:
                if name.startswith("shape.create_") or name.startswith("text.create_") or name in {"shape.group", "connector.create", "bitmap.import"}:
                    shape.Name = op.get("name") or f"agent_{shape.StaticID}"
                    index.add(shape)
                item.update(shape_id=str(shape.StaticID), name=str(_safe_attr(shape, "Name", "") or ""))
            if name == 'bitmap.import':
                item['source_sha256'] = source_hash
            if name == 'bitmap.trace':
                item.update(trace_info)
            if name in {"append_page", "page.append", "page.add", "add_page"}:
                item.update(page_index=int(page.Index), total_pages=int(doc.Pages.Count),
                            width_mm=float(page.SizeWidth) * geo.factor, height_mm=float(page.SizeHeight) * geo.factor)
            results.append(item)
            if on_operation is not None:
                on_operation(item, len(operations))
        except Exception as exc:
            raise RuntimeError(f"NATIVE_OPERATION_FAILED at {number} ({op['op']}): {exc}") from exc
    return results
