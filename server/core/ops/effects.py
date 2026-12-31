# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native effect creation, editing and lifecycle receipts."""
from __future__ import annotations

import json
from core.appearance import BLENDS
from core.effects import (
    read_effects, verify_contour, verify_effect, verify_lens_paint, edit_effect, verify_effect_edit, LENSES,
    EXTRUDES, SHADING, ENVELOPES, SHADOW_TYPES, FEATHER_TYPES, FEATHER_EDGES,
)
from core.ops.index import _walk_shapes, ShapeIndex, _color
from core.ops.curves import _curve_signature
from core.ops.context import Step


def contour(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    effect=shape.CreateContour({'inside':0,'outside':1}[op['direction']],op['offset_mm']/geo.factor,
        op['steps'],0,None,doc.Application.CreateRGBColor(*op['fill_rgb']),None)
    verify_contour(read_effects(shape,geo,_color),op)
    group_id=str(effect.Contour.ContourGroup.StaticID)
    created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
    if not created or any(str(s.StaticID)!=group_id and group_id not in p for s,p in created):
        raise RuntimeError('READBACK_FAILED: contour created unrelated objects')
    for s,p in created:index.add(s,p)
    step.item.update(created_ids=[str(s.StaticID) for s, _ in created], effect_group_id=group_id)
    return shape


def create_effect(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    participants=[str(shape.StaticID)]
    template_curve=None
    if name=='effect.create_blend':
        other=index.resolve(op['other_shape_id']);participants.append(str(other.StaticID))
        shape.CreateBlend(other,op['steps'],0,0,0,0,False,None,False,0,0,False)
    elif name=='effect.create_lens':
        lens_paint_before={'type':int(shape.Fill.Type),'color':_color(shape.Fill.UniformColor)}
        shape.CreateLens(LENSES[op['mode']],op['amount'],
            doc.Application.CreateRGBColor(*op['color_rgb']),doc.Application.CreateRGBColor(*op['second_color_rgb']),0)
        verify_lens_paint(lens_paint_before,{'type':int(shape.Fill.Type),'color':_color(shape.Fill.UniformColor)},op)
    elif name=='effect.create_envelope':
        other=index.resolve(op['template_id'])
        template_curve=_curve_signature(other,geo,other.Curve)
        shape.CreateEnvelopeFromShape(other,ENVELOPES[op['mode']],op['keep_lines'],0)
    elif name=='effect.create_extrude':
        x,y=geo.point(op['vanishing_point_x'],op['vanishing_point_y'])
        shape.CreateExtrude(EXTRUDES[op['kind']],1,x,y,op['depth'],SHADING[op['shading']],
            doc.Application.CreateRGBColor(*op['color_rgb']),doc.Application.CreateRGBColor(*op['shading_color_rgb']),0,45,None,False)
    elif name=='effect.create_shadow':
        shape.CreateDropShadow(SHADOW_TYPES[op['kind']],op['opacity'],op['feather'],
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
            shape.CreatePerspective(*points)
    else:
        x,y=geo.point(op['origin_x'],op['origin_y'])
        if name=='effect.create_push_pull':shape.CreatePushPullDistortion(x,y,op['amplitude'])
        elif name=='effect.create_zipper':
            shape.CreateZipperDistortion(x,y,op['amplitude'],op['frequency'],op['random'],op['smooth'],op['local'])
        else:shape.CreateTwisterDistortion(x,y,op['angle_degrees'])
    native_effects=read_effects(shape,geo,_color,read_curve=lambda curve:_curve_signature(shape,geo,curve))
    verify_effect(native_effects,op,geo,participants,template_curve)
    group_ids={part[key] for e in native_effects for part in e.values() if isinstance(part,dict)
        for key in ('group_id','bevel_group_id') if key in part}
    created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
    if any(str(s.StaticID) not in group_ids and not group_ids.intersection(p) for s,p in created):
        raise RuntimeError('READBACK_FAILED: effect created unrelated objects')
    for s,p in created:index.add(s,p)
    step.item.update(created_ids=[str(s.StaticID) for s, _ in created], effect_participant_ids=participants)
    return shape


def lifecycle(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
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
    index.refresh(fresh)
    lifecycle_info={'created_ids':sorted(created_ids),'deleted_ids':sorted(deleted_ids),
        'effect_participant_ids':sorted(participants),'generated_ids_before':sorted(old_generated),
        'generated_root_ids':sorted(roots),'effects_before':old_effects,'effects_after':changed_effects}
    if name=='effect.bake':lifecycle_info['baked_curve_before']=baked_curve
    lifecycle_info.update(edit_info)
    step.item.update(lifecycle_info)
    return shape
