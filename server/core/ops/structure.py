# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Paint, transforms, shape hierarchy, connectors and layer changes."""
from __future__ import annotations

from core.constants import cdr
from core.coordinates import Bounds
from core.selection import selection_scope
from core.appearance import apply_gradient, apply_outline, BLENDS
from core.repetition import apply_repetition
from core.layout import apply_layout, resolve_layer
from core.ops.index import _walk_shapes, ShapeIndex
from core.ops.snapshot import _walk_snapshot_shapes
from core.ops.context import PORTS, _layer, Step


def solid_fill(step: Step):
    doc = step.run.doc
    op, shape = step.op, step.shape
    name = op["op"]
    values = op["value"]  # validated integer channels
    if hasattr(doc, "Application"):
        color = doc.Application.CreateRGBColor(*values) if name.endswith("rgb") else doc.Application.CreateCMYKColor(*values)
        shape.Fill.ApplyUniformFill(color)
    elif name.endswith("rgb"):
        shape.Fill.UniformColor.RGBAssign(*values)
    else:
        shape.Fill.UniformColor.CMYKAssign(*values)
    return shape


def no_fill(step: Step):
    shape = step.shape
    shape.Fill.ApplyNoFill()
    return shape


def gradient(step: Step):
    doc = step.run.doc
    op, shape = step.op, step.shape
    apply_gradient(shape,op,doc.Application)
    return shape


def transparency(step: Step):
    op, shape = step.op, step.shape
    name = op["op"]
    if name.endswith('remove'):shape.Transparency.ApplyNoTransparency()
    else:
        shape.Transparency.ApplyUniformTransparency(op['percent'])
        step.recheck()
        shape.Transparency.MergeMode=BLENDS[op['blend_mode']]
    return shape


def outline(step: Step):
    doc, geo = step.run.doc, step.run.geo
    op, shape = step.op, step.shape
    apply_outline(shape,op,geo,doc.Application if hasattr(doc,'Application') else None)
    return shape


def delete(step: Step):
    page, index = step.run.page, step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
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
    index.refresh(fresh)
    step.item.update(shape_id=deleted_id, name=deleted_name, deleted_ids=sorted(expected_deleted))
    return None


def rotate(step: Step):
    op, shape = step.op, step.shape
    shape.Rotate(op["angle_degrees"] - float(shape.RotationAngle))
    return shape


def flip(step: Step):
    op, shape = step.op, step.shape
    shape.Flip({'horizontal':1,'vertical':2,'both':3}[op['axis']])
    return shape


def skew(step: Step):
    op, shape = step.op, step.shape
    shape.Skew(op['angle_x'],op['angle_y'])
    return shape


def order(step: Step):
    index = step.run.index
    op, shape = step.op, step.shape
    method={'front':'OrderToFront','back':'OrderToBack','forward':'OrderForwardOne','backward':'OrderBackOne','front_of':'OrderFrontOf','behind':'OrderBackOf'}[op['position']]
    getattr(shape,method)(*([index.resolve(op['reference_id'])] if op['position'] in {'front_of','behind'} else []))
    return shape


def duplicate(step: Step):
    page, geo, index = step.run.page, step.run.geo, step.run.index
    op, shape = step.op, step.shape
    shape=shape.Duplicate(op['offset_x_mm']/geo.factor,-op['offset_y_mm']/geo.factor)
    shape.Name=op['name']
    created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
    for s,p in created:index.add(s,p)
    step.item["created_ids"] = [str(s.StaticID) for s, _ in created]
    return shape


def repeat(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index, source_content, defer_content_proofs = step.run.index, step.run.source_content, step.run.defer_content_proofs
    op, shape = step.op, step.shape
    instances,repetition_info=apply_repetition(doc,shape,op,geo,source_content=source_content,
                                              defer_content_proofs=defer_content_proofs)
    created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
    for s,p in created:index.add(s,p)
    shape=index.by_id[instances[0]['shape_id']]
    step.item.update(repetition_info, created_ids=[str(s.StaticID) for s, _ in created])
    return shape


def align(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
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
    return shape


def clip(step: Step):
    index = step.run.index
    op, shape = step.op, step.shape
    container=index.resolve(op['container_id'])
    shape.AddToPowerClip(container,0)  # cdrFalse: preserve exact content position
    return shape


def extract(step: Step):
    shape = step.shape
    shape.PowerClip.ExtractShapes()
    return shape


def ungroup(step: Step):
    op, shape = step.op, step.shape
    hierarchy_info={'shape_id':str(shape.StaticID),'name':str(shape.Name)}
    (shape.UngroupAllEx if op['recursive'] else shape.UngroupEx)()
    shape=None
    step.item.update(hierarchy_info)
    return shape


def create_layer(step: Step):
    doc, page = step.run.doc, step.run.page
    op = step.op
    (doc.MasterPage if op.get('scope') == 'master' else page).CreateLayer(op["name"])


def layer_flags(step: Step):
    doc, page = step.run.doc, step.run.page
    op = step.op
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


def layout(step: Step):
    doc, page = step.run.doc, step.run.page
    op = step.op
    name = op["op"]
    content_ids=[]
    if name == 'layer.delete':
        layer=resolve_layer(doc,page,op['layer'],op.get('scope') or 'page')
        content_ids=[str(part.StaticID) for part,_,_ in _walk_snapshot_shapes(layer.Shapes)]
    layout_info=apply_layout(doc,page,op,content_ids=content_ids)
    step.item.update(layout_info)


def move_to_layer(step: Step):
    page = step.run.page
    op, shape = step.op, step.shape
    shape.MoveToLayer(_layer(page, op["layer"],op.get('layer_scope')))
    return shape


def group(step: Step):
    doc, index = step.run.doc, step.run.index
    op = step.op
    selected = doc.Application.CreateShapeRange()
    for sid in op["shape_ids"]:
        selected.Add(index.resolve(sid))
    shape = selected.Group()
    return shape


def connector(step: Step):
    page, index = step.run.page, step.run.index
    op = step.op
    start = index.resolve(op["source_id"]).SnapPoints.BBox(cdr(PORTS[op["source_port"]]))
    end = index.resolve(op["target_id"]).SnapPoints.BBox(cdr(PORTS[op["target_port"]]))
    shape = _layer(page, op["layer"]).CreateConnector(start, end)
    return shape


def ports(step: Step):
    op, shape = step.op, step.shape
    if op.get("source_port"):
        source = shape.Connector.StartPoint.Shape
        shape.Connector.StartPoint = source.SnapPoints.BBox(cdr(PORTS[op["source_port"]]))
    if op.get("target_port"):
        step.recheck()
        target = shape.Connector.EndPoint.Shape
        shape.Connector.EndPoint = target.SnapPoints.BBox(cdr(PORTS[op["target_port"]]))
    return shape


def append_page(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    op = step.op
    bound_page=page
    doc.AddPages(1)
    page = doc.Pages.Last
    page.Activate()
    page.SetSize(op["width_mm"] / geo.factor, op["height_mm"] / geo.factor)
    # Native page coordinates and ruler origins follow the active
    # page. Keep the session's original page active until the caller
    # explicitly binds the new page.
    bound_page.Activate()
    step.item.update(page_index=int(page.Index), total_pages=int(doc.Pages.Count),
                     width_mm=float(page.SizeWidth) * geo.factor, height_mm=float(page.SizeHeight) * geo.factor)
