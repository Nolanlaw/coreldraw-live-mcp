"""Modeled native effects; unsupported effect details stay explicit."""
from copy import deepcopy
import json
import math
from core.appearance import BLENDS
CONTOUR_FIELDS=('Direction','Steps','SpacingAcceleration','ColorAcceleration',
                'ColorBlendType','EndCapType','CornerType','MiterLimit','LinkAcceleration')
BLEND_FIELDS=('AccelerateSize','Angle','ColorAcceleration','ColorBlendType',
              'LinkAcceleration','MapNodes','Mode','SpacingAcceleration','Steps')
EXTRUDE_FIELDS=('AngleX','AngleY','AngleZ','BevelAngle','Depth',
                'FaceVisible','Shading','ShowBevelOnly','Type','UseBevel',
                'UseExtrudeColorForBevel','UseFullColorRange')
LENSES={name:i for i,name in enumerate(('magnify','fish_eye','wireframe','color_limit',
    'color_add','invert','brighten','tinted_grayscale','heat_map','transparency','custom_color_map'))}
EXTRUDES={name:i for i,name in enumerate(('small_back','small_front','big_back','big_front','back_parallel','front_parallel'))}
SHADING={'object':0,'solid':1,'color':2}
ENVELOPES={'horizontal':0,'original':1,'putty':2,'vertical':3}
CREATE_EFFECT_TYPES={'effect.create_blend':0,'effect.create_extrude':1,
    'effect.create_envelope':2,'effect.create_lens':9,'effect.create_shadow':5,
    'effect.create_push_pull':7,'effect.create_zipper':7,'effect.create_twister':7,
    'effect.create_perspective':8}
SHADOW_TYPES={'flat':0,'bottom':1,'top':2,'left':3,'right':4}
FEATHER_TYPES={'inside':0,'middle':1,'outside':2,'average':3,'gaussian':4}
FEATHER_EDGES={'linear':0,'squared':1,'flat':2,'inverse_squared':3,'mesa':4,'gaussian':5}
SHADOW_FIELDS=('Opacity','Feather','FeatherType','FeatherEdge','Type',
               'PerspectiveAngle','PerspectiveStretch','Fade','MergeMode')
EFFECT_EDITS={'effect.set_contour':6,'effect.set_blend_steps':0,'effect.set_extrude_depth':1,
              'effect.set_envelope_mode':2,'effect.set_lens_amount':9,'effect.set_shadow':5,
              'effect.set_push_pull':7,'effect.set_zipper':7,'effect.set_twister':7,
              'effect.set_perspective':8}
DISTORTION_EDITS={'effect.set_push_pull':0,'effect.set_zipper':1,'effect.set_twister':2}
DISTORTION_PROPERTIES={'amplitude':'Amplitude','frequency':'Frequency',
                      'random':'Random','smooth':'Smooth','local':'Local','angle_degrees':'Angle'}
SHADOW_PROPERTIES={'kind':'Type','opacity':'Opacity','feather':'Feather',
    'feather_type':'FeatherType','feather_edge':'FeatherEdge',
    'perspective_angle_degrees':'PerspectiveAngle','perspective_stretch':'PerspectiveStretch',
    'fade':'Fade','blend_mode':'MergeMode'}
SHADOW_ENUMS={'kind':SHADOW_TYPES,'feather_type':FEATHER_TYPES,'feather_edge':FEATHER_EDGES,'blend_mode':BLENDS}
EFFECT_LIFECYCLE=set(EFFECT_EDITS)|{'effect.remove','effect.separate','effect.bake'}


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
    elif name=='effect.remove':effect.Clear()
    elif name=='effect.bake':shape.ConvertToCurves()
    elif name=='effect.separate' and int(effect.Type)==5:
        return separate_shadow(shape,doc,geo)
    else:effect.Separate()


def separate_shadow(shape,doc,geo):
    """Separate a copied complete dependency range, keeping native Undo exact."""
    from core.operations import _color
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


def verify_effect_edit(before,after,op,*,native_mode_reset=None):
    before=before or [];after=after or [];index=op['effect_index']-1
    expected=deepcopy(before)
    if op['op'] in {'effect.remove','effect.separate','effect.bake'}:
        expected.pop(index)
        for i,e in enumerate(expected,1):e['index']=i
    else:
        old=expected[index];actual=after[index] if index<len(after) else {}
        name=op['op']
        if name=='effect.set_contour':
            for argument,field in [('direction','Direction'),('offset_mm','offset_mm'),('steps','Steps')]:
                if argument in op:old['contour'][field]={'inside':0,'outside':1}[op[argument]] if argument=='direction' else op[argument]
            if 'fill_rgb' in op:
                color=actual.get('contour',{}).get('colors',{}).get('FillColor') or {}
                if [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=op['fill_rgb']:
                    raise RuntimeError('READBACK_FAILED: contour edit colour differs')
                old['contour']['colors']['FillColor']=color
        elif name=='effect.set_blend_steps':old['blend']['Steps']=op['steps']
        elif name=='effect.set_extrude_depth':old['extrude']['Depth']=op['depth']
        elif name=='effect.set_envelope_mode':old['envelope']['Mode']=ENVELOPES[op['mode']]
        elif name=='effect.set_shadow':
            shadow=old['shadow'];observed=actual.get('shadow') or {}
            for argument,attribute in SHADOW_PROPERTIES.items():
                if argument in op:
                    value=SHADOW_ENUMS[argument][op[argument]] if argument in SHADOW_ENUMS else op[argument]
                    shadow[attribute]=round(value,5) if isinstance(value,float) else value
            if 'offset_x_mm'in op or 'offset_y_mm'in op:
                wanted=[op.get('offset_x_mm',shadow['offset_mm'][0]),op.get('offset_y_mm',shadow['offset_mm'][1])]
                shadow['offset_mm']=checked_effect_point(observed.get('offset_mm'),wanted,0.001,'shadow offset')
            if 'color_rgb'in op:
                color=observed.get('color') or {}
                if [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=op['color_rgb']:
                    raise RuntimeError('READBACK_FAILED: shadow edit colour differs')
                shadow['color']=color
        elif name in DISTORTION_EDITS:
            distortion=old['distortion'];observed=actual.get('distortion') or {}
            if 'origin_x'in op:
                distortion['origin_mm']=checked_effect_point(observed.get('origin_mm'),
                    [op['origin_x'],op['origin_y']],0.001,'distortion origin')
            for argument,attribute in DISTORTION_PROPERTIES.items():
                if argument in op:
                    value=op[argument]
                    distortion['parameters'][attribute]=round(value,5) if isinstance(value,float) else value
        elif name=='effect.set_perspective':
            perspective=old['perspective'];observed=actual.get('perspective') or {}
            reset=any(op.get('use_'+axis) is False and perspective[flag] for axis,flag in
                      (('horizontal','UseHorizVanishingPoint'),('vertical','UseVertVanishingPoint')))
            if reset and (len(before)!=1 or not isinstance(native_mode_reset,dict)
                    or native_mode_reset.get('native_effect_count')!=1
                    or native_mode_reset.get('UseHorizVanishingPoint') is not False
                    or native_mode_reset.get('UseVertVanishingPoint') is not False):
                raise RuntimeError('READBACK_FAILED: missing native parallel projection reset proof')
            for axis,flag in (('horizontal','UseHorizVanishingPoint'),('vertical','UseVertVanishingPoint')):
                if 'use_'+axis in op:perspective[flag]=op['use_'+axis]
                field=axis+'_vanishing_point_mm'
                if perspective[flag]:
                    wanted=([op[axis+'_x'],op[axis+'_y']] if axis+'_x'in op else perspective[field])
                    perspective[field]=checked_effect_point(observed.get(field),wanted,op['point_tolerance_mm'],
                        'perspective '+axis+' vanishing point')
                elif reset:
                    perspective[field]=checked_effect_point(observed.get(field),
                        native_mode_reset.get('parallel_points_mm',{}).get(axis),0,'native parallel '+axis+' point')
        else:old['lens']['Magnification' if old['lens']['Type']==0 else 'Rate']=op['amount']
    if expected!=after:
        raise RuntimeError('READBACK_FAILED: effect parameters or an unrequested peer effect changed')


def checked_effect_point(actual,wanted,tolerance,label):
    if (not isinstance(actual,list) or len(actual)!=2 or not isinstance(wanted,(list,tuple)) or len(wanted)!=2
            or any(not math.isfinite(v) for v in [*actual,*wanted])
            or any(abs(a-b)>tolerance for a,b in zip(actual,wanted))):
        raise RuntimeError(f'READBACK_FAILED: {label} differs: actual={actual}, requested={wanted}, tolerance_mm={tolerance}')
    return list(actual)


def verify_baked_shape(before,after,receipt):
    """Bind the complete pre-conversion visual curve to the resulting vector."""
    effects=before.get('effects') or []
    expected=before.get('curve' if before.get('native_type')==3 else 'display_curve')
    if (len(effects)!=1 or effects[0]['native_type'] not in {7,8} or not effects[0].get('modeled')
            or not expected or receipt.get('baked_curve_before')!=expected
            or after.get('native_type')!=3 or after.get('type')!='curve' or after.get('effects')
            or after.get('curve')!=expected or 'native_shape'in after or 'display_curve'in after):
        raise RuntimeError('READBACK_FAILED: baked native curve or original visual-geometry proof differs')


def verify_separated_shadow_part(before,after,transparency):
    from core.advanced_fills import bind_transparency_resource
    resource=before.get('embedded_mask_resource')
    if not resource or after.get('embedded_mask_resource')!=resource:
        raise RuntimeError('READBACK_FAILED: separated shadow mask bytes differ from the original generated mask')
    expected=deepcopy(before)
    expected.update(shape_id=after['shape_id'],parent_path=[])
    expected['native_styles']['transparency']=bind_transparency_resource(
        {'transparency':transparency},resource)['transparency']
    if expected!=after:raise RuntimeError('READBACK_FAILED: separated shadow geometry, paint or hierarchy differs')


def _values(obj,fields):
    return {k:(round(float(v),5)+0.0 if isinstance(v,float) else v)
            for k in fields for v in [getattr(obj,k)]}


def _point(obj,geo):
    return [round(float(v),5)+0.0 for v in geo.public_point(obj.PositionX,obj.PositionY)]


def read_effects(shape,geo,read_color,count=None,read_curve=None):
    try:effects=shape.Effects
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return None
    if count is None:count=int(effects.Count)
    if not count:return None
    result=[]
    for i in range(1,count+1):
        effect=effects(i);kind=int(effect.Type)
        item={'index':i,'native_type':kind,'modeled':kind in {0,1,2,3,5,6,7,8,9}}
        if kind==6:
            contour=effect.Contour
            item['contour']={k:getattr(contour,k) for k in CONTOUR_FIELDS}
            item['contour'].update(offset_mm=round(float(contour.Offset)*geo.factor,5),
                group_id=str(contour.ContourGroup.StaticID),
                colors={k:read_color(getattr(contour,k)) for k in ('FillColor','FillColorTo','OutlineColor')})
        elif kind==0:
            blend=effect.Blend
            item['blend']=_values(blend,BLEND_FIELDS)
            path=blend.Path
            item['blend'].update(group_id=str(blend.BlendGroup.StaticID),
                spacing_mm=round(float(blend.Spacing)*geo.factor,5),
                start_shape_id=str(blend.StartShape.StaticID),end_shape_id=str(blend.EndShape.StaticID),
                start_point=_point(blend.StartPoint,geo),end_point=_point(blend.EndPoint,geo),
                path_id=str(path.StaticID) if path is not None else None)
            if path is not None:
                item['blend'].update(_values(blend,('FullPath','Loop','RotateShapes','StartShapeOffset','EndShapeOffset')))
        elif kind==3:
            from core.text_path import read_text_path_state
            item['text_path']=read_text_path_state(shape,geo=geo)
        elif kind==4:
            controls=effect.ControlPath.Effects
            children=[]
            for j in range(1,int(controls.Count)+1):
                child=controls(j);child_type=int(child.Type)
                relationship={'index':j,'native_type':child_type}
                if child_type==3:
                    top=child.TextOnPath
                    relationship.update(text_shape_id=str(top.Text.StaticID),path_shape_id=str(top.Path.StaticID))
                    if str(top.Path.StaticID)!=str(shape.StaticID):
                        raise RuntimeError('TEXT_PATH_READBACK_FAILED: control path identity differs')
                children.append(relationship)
            item.update(text_path_controls=children,modeled=bool(children) and all(c['native_type']==3 for c in children))
        elif kind==2:
            envelope=effect.Envelope
            if read_curve is None:raise ValueError('Envelope readback requires the complete curve reader')
            item['envelope']={**_values(envelope,('KeepLines','Mode')),
                'corner_indices':list(envelope.CornerIndices),'container':read_curve(envelope.Container)}
        elif kind==5:
            shadow=effect.DropShadow
            item['shadow']={**_values(shadow,SHADOW_FIELDS),
                'offset_mm':[round(float(shadow.OffsetX)*geo.factor,5)+0.0,
                             round(-float(shadow.OffsetY)*geo.factor,5)+0.0],
                'color':read_color(shadow.Color),'group_id':str(shadow.ShadowGroup.StaticID)}
        elif kind==7:
            distortion=effect.Distortion;mode=int(distortion.Type)
            data={'Type':mode,'origin_mm':[round(float(v),5) for v in
                geo.public_point(distortion.OriginX,distortion.OriginY)]}
            interfaces={0:('PushPull',('Amplitude',)),
                        1:('Zipper',('Amplitude','Frequency','Random','Smooth','Local')),
                        2:('Twister',('Angle',))}
            if mode in interfaces:
                name,fields=interfaces[mode]
                data['parameters']=_values(getattr(distortion,name),fields)
            else:item['modeled']=False  # Custom distortion's curve contract is separate.
            item['distortion']=data
        elif kind==8:
            perspective=effect.Perspective
            item['perspective']={**_values(perspective,('UseHorizVanishingPoint','UseVertVanishingPoint')),
                'horizontal_vanishing_point_mm':[round(float(v),5) for v in geo.public_point(
                    perspective.HorizVanishingPointX,perspective.HorizVanishingPointY)],
                'vertical_vanishing_point_mm':[round(float(v),5) for v in geo.public_point(
                    perspective.VertVanishingPointX,perspective.VertVanishingPointY)]}
        elif kind==9:
            if int(shape.Type)==7:
                # v21 exposes an aggregate lens record on a frozen-result
                # group; its IVGEffectLens getters raise RPC_E_SERVERFAULT.
                # The actual controller is a child and is read independently.
                item.update(modeled=False,aggregate_lens=True,
                    controller_shape_ids=[str(child.StaticID) for child in shape.Shapes
                        if any(int(e.Type)==9 for e in child.Effects)])
                result.append(item)
                continue
            lens=effect.Lens
            item['lens']=_values(lens,('Type','Frozen','RemoveFace','UseViewPoint'))
            if item['lens']['UseViewPoint']:item['lens']['view_point_mm']=[round(v,5) for v in geo.public_point(lens.ViewPointX,lens.ViewPointY)]
            mode=int(lens.Type)
            if mode==0:item['lens'].update(_values(lens,('Magnification',)))
            if mode in {1,3,4,6,9}:item['lens'].update(_values(lens,('Rate',)))
            if mode in {3,4,7,9,10}:item['lens']['Color']=read_color(lens.Color)
            if mode==2:
                item['lens'].update(_values(lens,('UseFillColor','UseOutlineColor')))
                if lens.UseFillColor:item['lens']['FillColor']=read_color(lens.FillColor)
                if lens.UseOutlineColor:item['lens']['OutlineColor']=read_color(lens.OutlineColor)
            if mode in {8,10}:item['lens'].update(_values(lens,('PaletteRotation','ColorMapPalette')))
            if mode==10:item['lens'].update(FromColor=read_color(lens.FromColor),ToColor=read_color(lens.ToColor))
            if lens.Frozen:
                item['lens']['frozen_child_ids']=[str(s.StaticID) for s in lens.Shapes]
                item['modeled']=False  # generated frozen geometry still needs graph integration
        elif kind==1:
            extrude=effect.Extrude
            item['extrude']=_values(extrude,EXTRUDE_FIELDS)
            vp=extrude.VanishingPoint
            item['extrude'].update(group_id=str(extrude.ExtrudeGroup.StaticID),
                bevel_depth_mm=round(float(extrude.BevelDepth)*geo.factor,5),
                face_shape_id=str(extrude.FaceShape.StaticID),
                vanishing_point={'position_mm':_point(vp,geo),'type':int(vp.Type)},
                colors={k:read_color(getattr(extrude,k)) for k in ('BaseColor','BevelColor')},
                lights=[{'index':j,'present':bool(extrude.LightPresent(j)),
                    'position':int(extrude.LightPosition(j)),'intensity':int(extrude.LightIntensity(j))} for j in range(1,4)])
            if int(extrude.Shading)==2:item['extrude']['colors']['ShadingColor']=read_color(extrude.ShadingColor)
            if extrude.UseBevel:item['extrude']['bevel_group_id']=str(extrude.BevelGroup.StaticID)
        result.append(item)
    return result


def verify_lens_paint(before,after,op):
    """Model the native paint change, without allowing unrelated fill resets."""
    colored=LENSES[op['mode']] in {3,4,7,9,10}
    if colored or before['type']==0:
        rgb=op['color_rgb'] if colored else [0,0,0]
        color=after.get('color') or {}
        if after['type']!=1 or [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=rgb:
            raise RuntimeError('READBACK_FAILED: native lens base fill differs')
    elif before!=after:raise RuntimeError('PRESERVATION_FAILED: lens changed existing base fill')


def verify_effect(effects,op,geo=None,participants=None,template_curve=None):
    expected=CREATE_EFFECT_TYPES[op['op']]
    if not effects or len(effects)!=1 or effects[0]['native_type']!=expected:
        raise RuntimeError('READBACK_FAILED: expected exactly one requested native effect')
    effect=effects[0]
    if expected==0:
        b=effect['blend']
        if b['Steps']!=op['steps'] or {b['start_shape_id'],b['end_shape_id']}!=set(participants):
            raise RuntimeError('READBACK_FAILED: blend count or control relationship differs')
    elif expected==9:
        lens=effect['lens'];mode=LENSES[op['mode']]
        if lens['Type']!=mode or lens['Frozen']:raise RuntimeError('READBACK_FAILED: lens type or live state differs')
        value=lens.get('Magnification') if mode==0 else lens.get('Rate')
        if value is not None and abs(value-op['amount'])>0.001:raise RuntimeError('READBACK_FAILED: lens amount differs')
    elif expected==2:
        e=effect['envelope']
        if e['Mode']!=ENVELOPES[op['mode']] or e['KeepLines']!=op['keep_lines'] or e['container']!=template_curve:
            raise RuntimeError('READBACK_FAILED: envelope mode or actual template curve differs')
    elif expected==1:
        e=effect['extrude']
        wanted=[op['vanishing_point_x'],op['vanishing_point_y']]
        if e['Type']!=EXTRUDES[op['kind']] or e['Depth']!=op['depth'] or e['Shading']!=SHADING[op['shading']] or any(abs(a-b)>0.001 for a,b in zip(e['vanishing_point']['position_mm'],wanted)):
            raise RuntimeError('READBACK_FAILED: extrude projection, depth or shading differs')
    elif expected==5:
        shadow=effect['shadow']
        wanted={'Type':SHADOW_TYPES[op['kind']],'Opacity':op['opacity'],'Feather':op['feather'],
            'FeatherType':FEATHER_TYPES[op['feather_type']],'FeatherEdge':FEATHER_EDGES[op['feather_edge']],
            'PerspectiveAngle':op['perspective_angle_degrees'],'PerspectiveStretch':op['perspective_stretch'],
            'Fade':op['fade'],'MergeMode':BLENDS[op['blend_mode']]}
        if (any(abs(shadow[k]-v)>0.001 for k,v in wanted.items())
                or any(abs(a-b)>0.001 for a,b in zip(shadow['offset_mm'],[op['offset_x_mm'],op['offset_y_mm']]))
                or [shadow['color'].get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=op['color_rgb']):
            raise RuntimeError('READBACK_FAILED: shadow parameters, offset or colour differ')
    elif expected==7:
        distortion=effect['distortion']
        mode={'effect.create_push_pull':0,'effect.create_zipper':1,'effect.create_twister':2}[op['op']]
        wanted=({'Amplitude':op['amplitude']} if mode==0 else
            {'Amplitude':op['amplitude'],'Frequency':op['frequency'],'Random':op['random'],
             'Smooth':op['smooth'],'Local':op['local']} if mode==1 else {'Angle':op['angle_degrees']})
        actual=distortion.get('parameters',{})
        if (distortion['Type']!=mode or set(actual)!=set(wanted)
                or any(abs(actual[k]-v)>0.001 for k,v in wanted.items())
                or any(abs(a-b)>0.001 for a,b in zip(distortion['origin_mm'],[op['origin_x'],op['origin_y']]))):
            raise RuntimeError('READBACK_FAILED: distortion type, origin or parameters differ')
    elif expected==8:
        perspective=effect['perspective']
        tolerance=op['point_tolerance_mm']
        for axis,flag in (('horizontal','UseHorizVanishingPoint'),('vertical','UseVertVanishingPoint')):
            active=axis+'_x' in op
            if bool(perspective[flag])!=active or (active and any(abs(a-b)>tolerance for a,b in
                    zip(perspective[axis+'_vanishing_point_mm'],[op[axis+'_x'],op[axis+'_y']]))):
                raise RuntimeError(f'READBACK_FAILED: perspective vanishing points differ: {axis}; '
                    f'active={perspective[flag]}, requested_active={active}, '
                    f'actual={perspective[axis+"_vanishing_point_mm"]}, '
                    f'requested={[op.get(axis+"_x"),op.get(axis+"_y")]}, tolerance_mm={tolerance}')


def verify_contour(effects,op):
    if not effects or len(effects)!=1 or effects[0]['native_type']!=6:
        raise RuntimeError('READBACK_FAILED: expected exactly one contour effect')
    c=effects[0]['contour']
    if c['Direction']!=({'inside':0,'outside':1}[op['direction']]) or c['Steps']!=op['steps'] or abs(c['offset_mm']-op['offset_mm'])>0.001:
        raise RuntimeError('READBACK_FAILED: contour direction, steps or physical offset differ')
    color=c['colors']['FillColor']
    if color is None or [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=op['fill_rgb']:
        raise RuntimeError('READBACK_FAILED: contour end fill differs')
