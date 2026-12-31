# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native primitives, text creation, placement, codes and dimensions."""
from __future__ import annotations

from core.codes import code_geometry
from core.dimensions import apply_dimension
from core.coordinates import Bounds, PageGeometry
from core.fonts import font_plan, apply_font_plan
from core.ops.curves import _native_curve, _curve_readback, _curve_signature
from core.text_edits import _set_text_bold, _set_text_font, _set_text_size
from core.ops.index import _walk_shapes, ShapeIndex
from core.ops.context import _layer, _position, Step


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


def place(step: Step):
    geo = step.run.geo
    op, shape = step.op, step.shape
    name = op["op"]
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
        step.recheck()
    _position(shape, left, bottom)
    return shape


def primitive(step: Step):
    page, geo = step.run.page, step.run.geo
    op = step.op
    name = op["op"]
    left, bottom, right, top = geo.rectangle(Bounds(**op["bounds"]))
    layer = _layer(page, op["layer"])
    if name.endswith("rectangle"):
        radius = round(100 * op["corner_radius"])
        shape = layer.CreateRectangle(left, top, right, bottom, radius, radius, radius, radius)
    else:
        shape = layer.CreateEllipse(left, top, right, bottom)
    return shape


def arc(step: Step):
    page, geo = step.run.page, step.run.geo
    op = step.op
    name = op["op"]
    left,bottom,right,top=geo.rectangle(Bounds(**op['ellipse_bounds']))
    shape=_layer(page,op['layer']).CreateEllipse(left,top,right,bottom,
        op['start_angle_degrees'],op['end_angle_degrees'],name=='shape.create_pie')
    shape.Ellipse.Clockwise=op['clockwise']
    return shape


def text_shape(step: Step):
    page, geo = step.run.page, step.run.geo
    op = step.op
    name = op["op"]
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
        step.item.update(apply_created_paragraph_effects(shape, op['paragraph_effects'], geo.factor))
    if name == "text.create_artistic":
        _position(shape, left, top - shape.SizeHeight)
    return shape


def curve(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    op = step.op
    shape = _layer(page, op["layer"]).CreateCurve(_native_curve(doc, geo, op["paths"]))
    return shape


def code(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op = step.op
    shape,code_info=_create_code(doc,page,geo,op,index)
    step.item.update(code_info)
    return shape


def dimension(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    def reader(curve, local):
        frame = PageGeometry(0, 0, geo.factor) if local else geo
        return _curve_signature(shape, frame, curve) if curve is not None else None
    shape,dimension_info=apply_dimension(doc,page,geo,op,index,reader)
    if name.startswith('dimension.create_'):
        for created,parent in _walk_shapes(page.Shapes):
            if str(created.StaticID) in dimension_info['created_ids'] and str(created.StaticID)!=str(shape.StaticID):
                index.add(created,parent)
    step.item.update(dimension_info)
    return shape


def polygon(step: Step):
    page, geo = step.run.page, step.run.geo
    op = step.op
    left,bottom,right,top=geo.rectangle(Bounds(**op['bounds']))
    shape=_layer(page,op['layer']).CreatePolygon(left,top,right,bottom,op['sides'],1,1,op['star'],op['star_complexity'])
    return shape


def spiral(step: Step):
    page, geo = step.run.page, step.run.geo
    op = step.op
    left,bottom,right,top=geo.rectangle(Bounds(**op['bounds']))
    shape=_layer(page,op['layer']).CreateSpiral(left,top,right,bottom,op['revolutions'],
        0 if op['kind']=='symmetric' else 1,op['growth_rate'])
    return shape
