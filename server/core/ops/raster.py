# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Bitmap, vector, mesh and fill operations."""
from __future__ import annotations

from pathlib import Path
from core.constants import cdr
from core.coordinates import Bounds
from core.geometry import apply_node_edit
from core.ops.curves import _native_curve, _curve_readback, _curve_signature
from core.mesh_fills import apply_mesh
from core.mesh_node_native import apply_mesh_node_plan
from core.advanced_fills import apply_fill
from core.node_topology import apply_node_topology
from core.bitmaps import (
    verify_bitmap_mutation, apply_rasterize_vector, apply_resample_bitmap, apply_convert_mode,
    apply_crop_bitmap, MODE_NAME_TO_ENUM, verify_monochrome_paint,
)
from core.ops.index import _walk_shapes, ShapeIndex
from core.ops.snapshot_fields import _bitmap_state
from core.ops.snapshot import inspect_document_raw
from core.ops.context import BITMAP_FILTERS, TRACE_TYPES, _bitmap_source, _layer, _position, Step


def import_bitmap(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op = step.op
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
    step.item["source_sha256"] = source_hash
    return shape


def trace(step: Step):
    page, index = step.run.page, step.run.index
    op, shape = step.op, step.shape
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
    step.item.update(trace_info)
    return shape


def boolean(step: Step):
    page, index = step.run.page, step.run.index
    op = step.op
    source, target_shape = index.resolve(op['source_id']), index.resolve(op['target_id'])
    method = {'union': 'Weld', 'intersect': 'Intersect', 'subtract': 'Trim'}[op['mode']]
    shape = getattr(source, method)(target_shape, True, True)
    created = [(item, parent) for item, parent in _walk_shapes(page.Shapes)
               if str(item.StaticID) not in index.by_id]
    if shape is None or len(created) != 1 or str(created[0][0].StaticID) != str(shape.StaticID):
        raise RuntimeError('Boolean operation did not create exactly one new shape')
    shape.Name = op['name'] or f"agent_boolean_{shape.StaticID}"
    index.add(shape, created[0][1])
    return shape


def set_paths(step: Step):
    doc, geo = step.run.doc, step.run.geo
    op, shape = step.op, step.shape
    shape.Curve.CopyAssign(_native_curve(doc, geo, op["paths"]))
    return shape


def mesh_nodes(step: Step):
    doc, mesh_plan = step.run.doc, step.run.mesh_plan
    shape = step.shape
    mesh_info=apply_mesh_node_plan(shape,mesh_plan,doc)
    step.item.update(mesh_info)
    return shape


def mesh_fill(step: Step):
    doc = step.run.doc
    op, shape = step.op, step.shape
    shape,mesh_info=apply_mesh(shape,op,doc)
    step.item.update(mesh_info)
    return shape


def advanced_fill(step: Step):
    doc, geo, index = step.run.doc, step.run.geo, step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    fill_info=apply_fill(shape,op,doc.Application,geo,index.resolve(op['source_id']) if name=='fill.copy' else None)
    step.item.update(fill_info)
    return shape


def node_edit(step: Step):
    geo = step.run.geo
    op, shape = step.op, step.shape
    node_proof=apply_node_edit(shape,op,geo,_curve_readback)
    step.item["local_geometry"] = node_proof
    return shape


def node_topology(step: Step):
    geo = step.run.geo
    op, shape = step.op, step.shape
    node_proof=apply_node_topology(shape,op,geo,_curve_readback)
    step.item["local_topology"] = node_proof
    return shape


def bitmap(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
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
        index.refresh(fresh)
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
            step.recheck()
            original.Delete()
            fresh=ShapeIndex(page)
            if set(fresh.by_id)-old_ids!={result_id} or old_ids-set(fresh.by_id)!={source_id}:
                raise RuntimeError('PRESERVATION_FAILED: bitmap replacement changed unrelated identities')
            index.replacements[source_id]=result_id
            index.refresh(fresh)
            bitmap_info.update(replaced_source_id=source_id,created_ids=[result_id],deleted_ids=[source_id])
    step.item.update(bitmap_info)
    return shape
