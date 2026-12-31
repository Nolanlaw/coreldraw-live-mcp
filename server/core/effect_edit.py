"""Selection, parameter edits and separation."""
from __future__ import annotations

import json
from .effect_readback import (
    DISTORTION_EDITS, DISTORTION_PROPERTIES, EFFECT_EDITS, ENVELOPES, SHADOW_ENUMS, SHADOW_PROPERTIES,
    read_effects,
)


def selected_effect(shape,op):
    index=op['effect_index']
    if index>int(shape.Effects.Count):raise ValueError('effect_index exceeds native effect count')
    effect=shape.Effects(index);kind=int(effect.Type)
    if kind not in {0,1,2,5,6,7,8,9}:raise ValueError('This native effect family is not modeled yet')
    if kind==7 and int(effect.Distortion.Type) not in {0,1,2}:raise ValueError('Custom distortion lifecycle requires its separate curve contract')
    if op['op']=='effect.bake':
        if kind not in {7,8}:raise ValueError('Baking currently requires a modeled deformation')
        if int(shape.Effects.Count)!=1:raise ValueError('Bake exactly one native deformation at a time')
        if int(shape.Type) not in {1,2,3,4}:raise ValueError('Bake a native rectangle, ellipse, polygon or curve')
    if op['op'] in EFFECT_EDITS and kind!=EFFECT_EDITS[op['op']]:raise ValueError('Selected native effect has a different type')
    if op['op'] in DISTORTION_EDITS and int(effect.Distortion.Type)!=DISTORTION_EDITS[op['op']]:
        raise ValueError('Selected distortion has a different type')
    if op['op']=='effect.set_perspective':
        p=effect.Perspective
        modes={axis:op.get('use_'+axis,bool(getattr(p,flag))) for axis,flag in
               (('horizontal','UseHorizVanishingPoint'),('vertical','UseVertVanishingPoint'))}
        if not any(modes.values()):
            raise ValueError('Perspective requires at least one active vanishing point')
        for axis,flag in (('horizontal','UseHorizVanishingPoint'),('vertical','UseVertVanishingPoint')):
            if axis+'_x'in op and not modes[axis]:
                raise ValueError('Activate a vanishing point before assigning its coordinates')
            if op.get('use_'+axis) is False and bool(getattr(p,flag)) and int(shape.Effects.Count)!=1:
                raise ValueError('Projection-mode reset requires exactly one native perspective effect')
    if kind==9 and (int(shape.Type)==7 or effect.Lens.Frozen):raise ValueError('Use the lens controller; frozen lens lifecycle needs its generated-group contract')
    if op['op']=='effect.separate' and kind not in {0,5,6}:raise ValueError('This separation requires a verified blend, shadow or contour effect')
    if op['op']=='effect.separate' and kind==5:
        if int(shape.Effects.Count)!=1:raise ValueError('Separate exactly one shadow effect at a time')
        children=effect.DropShadow.ShadowGroup.Shapes
        if int(shape.Type) not in {1,2,3,4} or int(children.Count)!=1 or int(children.Item(1).Type)!=1:
            raise ValueError('Shadow separation requires a supported source and one native rectangular mask')
    if op['op']=='effect.set_lens_amount' and int(effect.Lens.Type) not in {0,1,3,4,6,9}:raise ValueError('This lens mode has no amount parameter')
    return effect


def _edit_perspective(shape, effect, op, geo):
    p=effect.Perspective
    axes=(('horizontal','Horiz','UseHorizVanishingPoint'),('vertical','Vert','UseVertVanishingPoint'))
    modes={axis:op.get('use_'+axis,bool(getattr(p,flag))) for axis,_,flag in axes}
    points={axis:(float(getattr(p,prefix+'VanishingPointX')),float(getattr(p,prefix+'VanishingPointY')))
            for axis,prefix,_ in axes}
    reset=any(op.get('use_'+axis) is False and bool(getattr(p,flag)) for axis,_,flag in axes)
    proof=None
    if reset:
        # v21's False flag setter silently keeps an active axis enabled.
        # The official creator resets the existing single effect in place.
        p=shape.CreatePerspective().Perspective
        proof={'native_effect_count':int(shape.Effects.Count),
            **{flag:bool(getattr(p,flag)) for _,_,flag in axes},
            'parallel_points_mm':{axis:[round(float(v),5) for v in geo.public_point(
                getattr(p,prefix+'VanishingPointX'),getattr(p,prefix+'VanishingPointY'))] for axis,prefix,_ in axes}}
        if proof['native_effect_count']!=1 or any(proof[flag] for _,_,flag in axes):
            raise RuntimeError('READBACK_FAILED: native perspective reset did not return one parallel effect')
    for axis,prefix,_ in axes:
        if axis+'_x'in op:
            x,y=geo.point(op[axis+'_x'],op[axis+'_y'])
        elif reset and modes[axis]:x,y=points[axis]
        else:continue
        setattr(p,prefix+'VanishingPointX',x);setattr(p,prefix+'VanishingPointY',y)
    for axis,_,flag in axes:
        if reset or 'use_'+axis in op:setattr(p,flag,modes[axis])
    if proof is not None:return {'perspective_mode_reset':proof}


def edit_effect(shape,op,doc,geo):
    effect=selected_effect(shape,op);name=op['op']
    if name=='effect.set_contour':
        c=effect.Contour
        for argument,attribute,convert in (
            ('direction','Direction',lambda x:{'inside':0,'outside':1}[x]),
            ('offset_mm','Offset',lambda x:x/geo.factor),('steps','Steps',int),
            ('fill_rgb','FillColor',lambda x:doc.Application.CreateRGBColor(*x))):
            if argument in op:setattr(c,attribute,convert(op[argument]))
    elif name=='effect.set_blend_steps':effect.Blend.Steps=op['steps']
    elif name=='effect.set_extrude_depth':effect.Extrude.Depth=op['depth']
    elif name=='effect.set_envelope_mode':effect.Envelope.Mode=ENVELOPES[op['mode']]
    elif name=='effect.set_lens_amount':
        lens=effect.Lens
        setattr(lens,'Magnification' if int(lens.Type)==0 else 'Rate',op['amount'])
    elif name=='effect.set_shadow':
        shadow=effect.DropShadow
        for argument,attribute in SHADOW_PROPERTIES.items():
            if argument in op:
                setattr(shadow,attribute,SHADOW_ENUMS[argument][op[argument]] if argument in SHADOW_ENUMS else op[argument])
        if 'offset_x_mm'in op or 'offset_y_mm'in op:
            shadow.SetOffset(op.get('offset_x_mm',float(shadow.OffsetX)*geo.factor)/geo.factor,
                             -op.get('offset_y_mm',-float(shadow.OffsetY)*geo.factor)/geo.factor)
        if 'color_rgb'in op:shadow.Color=doc.Application.CreateRGBColor(*op['color_rgb'])
    elif name in DISTORTION_EDITS:
        distortion=effect.Distortion
        if 'origin_x'in op:
            distortion.OriginX,distortion.OriginY=geo.point(op['origin_x'],op['origin_y'])
        settings=getattr(distortion,('PushPull','Zipper','Twister')[DISTORTION_EDITS[name]])
        for argument,attribute in DISTORTION_PROPERTIES.items():
            if argument in op:setattr(settings,attribute,op[argument])
    elif name=='effect.set_perspective':
        return _edit_perspective(shape, effect, op, geo)
    elif name=='effect.remove':effect.Clear()
    elif name=='effect.bake':shape.ConvertToCurves()
    elif name=='effect.separate' and int(effect.Type)==5:
        return separate_shadow(shape,doc,geo)
    else:effect.Separate()


def separate_shadow(shape,doc,geo):
    """Separate a copied complete dependency range, keeping native Undo exact."""
    from core.ops.index import _color
    source_effect=shape.Effects(1)
    source_shadow=read_effects(shape,geo,_color)[0]['shadow']
    original_child=str(source_effect.DropShadow.ShadowGroup.Shapes.Item(1).StaticID)
    source_range=doc.Application.CreateShapeRange()
    source_range.Add(shape);source_range.Add(source_effect.DropShadow.ShadowGroup)
    copied=source_range.Duplicate(0,0)
    controllers=[copied.Item(i) for i in range(1,int(copied.Count)+1)
                 if int(copied.Item(i).Type) in {1,2,3,4} and int(copied.Item(i).Effects.Count)==1
                 and int(copied.Item(i).Effects(1).Type)==5]
    if len(controllers)!=1:raise RuntimeError('READBACK_FAILED: shadow dependency copy lacks one controller')
    duplicate=controllers[0]
    duplicate_shadow=read_effects(duplicate,geo,_color)[0]['shadow']
    if ({k:v for k,v in source_shadow.items() if k!='group_id'}
            !={k:v for k,v in duplicate_shadow.items() if k!='group_id'}):
        raise RuntimeError('READBACK_FAILED: copied shadow parameters differ')
    copied_effect=duplicate.Effects(1)
    mask=copied_effect.DropShadow.ShadowGroup.Shapes.Item(1)
    copied_effect.Separate();duplicate.Delete();mask.OrderBackOf(shape)
    transparency=json.loads(str(mask.Style.GetPropertyAsString('transparency')))
    source_effect.Clear()
    return {'separated_shadow_parts':[{'old_id':original_child,'new_id':str(mask.StaticID),
                                       'transparency':transparency}]}
