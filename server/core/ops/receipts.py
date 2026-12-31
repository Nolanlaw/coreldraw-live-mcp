# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Per-step readback and final geometry after the complete ordered edit."""
from __future__ import annotations

from core.mesh_readback import read_mesh_resources
from core.mesh_placement import read_mesh_placement, MESH_AFFINE_OPS, verify_mesh_affine
from core.node_topology import CORNER_OP_NAMES, corner_parameters
from core.clones import read_clone_state
from core.ops.index import _safe_attr, _rounded
from core.ops.curves import _curve_readback, _curve_signature
from core.ops.context import _clone_native_proof, Execution, Step


def begin_mesh_step(step: Step):
    doc, geo, mesh_sources = step.run.doc, step.run.geo, step.run.mesh_sources
    name, shape = step.op["op"], step.shape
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
        return sid, mesh_step_before, mesh_reference_point
    return None


def _mesh_receipt(step, state):
    shape, op, item = step.shape, step.op, step.item
    sid, mesh_step_before, mesh_reference_point = state
    geo, mesh_sources = step.run.geo, step.run.mesh_sources
    mesh_step_after={'bounds':geo.read_bounds(shape).__dict__,
        'rotation_degrees':float(shape.RotationAngle),
        'mesh_placement':read_mesh_placement(shape,mesh_sources[sid],geo)}
    item['mesh_affine']=verify_mesh_affine(mesh_step_before,mesh_step_after,op,mesh_reference_point)


def finish_step(step: Step, mesh_state):
    item, shape, op = step.item, step.shape, step.op
    name = op["op"]
    doc, index, geo = step.run.doc, step.run.index, step.run.geo
    if mesh_state is not None:
        _mesh_receipt(step, mesh_state)
    if name == 'curve.set_paths' and hasattr(shape, 'Curve'):
        item['curve_after'] = _curve_readback(shape, geo)
        if _safe_attr(shape.Curve, 'GetCurveInfo') is not None:
            signature = _curve_signature(shape, geo)
            if isinstance(signature, dict):
                item['curve_after_sha256'] = signature['sha256']
    if name in CORNER_OP_NAMES:item['corner_request']=corner_parameters(op)
    if name == 'shape.create_spiral':
        item['native_spiral']={'revolutions':op['revolutions'],'kind':op['kind'],
            'growth_rate':op['growth_rate'],'curve':_curve_signature(shape,geo)}
    if shape is not None:
        if name.startswith(("shape.create_","text.create_","dimension.create_")) or name in {"shape.group", "connector.create", "bitmap.import"}:
            shape.Name = op.get("name") or f"agent_{shape.StaticID}"
            index.add(shape)
        item.update(shape_id=str(shape.StaticID), name=str(_safe_attr(shape, "Name", "") or ""))
        relation=read_clone_state(shape)
        if relation['is_clone'] or relation['clone_ids']:
            parent=index.resolve(relation['clone_parent_id']) if relation['is_clone'] else shape
            item['clone_proofs']=[_clone_native_proof(doc,parent,child,geo) for child in parent.Clones]
    index.validate_unique_ids()
    return item


def finish_batch(run: Execution, results):
    index, geo, mesh_sources = run.index, run.geo, run.mesh_sources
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
