"""Generated objects, bake, paint and lifecycle checks."""
from __future__ import annotations

import math
from .effect_readback import (
    CREATE_EFFECT_TYPES, DISTORTION_EDITS, DISTORTION_PROPERTIES, ENVELOPES, EXTRUDES, FEATHER_EDGES,
    FEATHER_TYPES, LENSES, SHADING, SHADOW_ENUMS, SHADOW_PROPERTIES, SHADOW_TYPES,
)
from copy import deepcopy
from core.style_paint import color_matches
from core.style_values import BLENDS


def _expected_shadow(old, actual, op):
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


def _expected_perspective(old, actual, op, before, native_mode_reset):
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
            _expected_shadow(old, actual, op)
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
            _expected_perspective(old, actual, op, before, native_mode_reset)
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


def verify_lens_paint(before,after,op):
    """Model the native paint change, without allowing unrelated fill resets."""
    colored=LENSES[op['mode']] in {3,4,7,9,10}
    if colored or before['type']==0:
        rgb=op['color_rgb'] if colored else [0,0,0]
        color=after.get('color') or {}
        if after['type']!=1 or [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=rgb:
            raise RuntimeError('READBACK_FAILED: native lens base fill differs')
    elif before!=after:raise RuntimeError('PRESERVATION_FAILED: lens changed existing base fill')


def _verify_lens(effect, op):
    lens=effect['lens'];mode=LENSES[op['mode']]
    if lens['Type']!=mode or lens['Frozen']:raise RuntimeError('READBACK_FAILED: lens type or live state differs')
    value=lens.get('Magnification') if mode==0 else lens.get('Rate')
    if value is not None and abs(value-op['amount'])>0.001:raise RuntimeError('READBACK_FAILED: lens amount differs')
    if mode == 10 and (not color_matches(lens.get('FromColor'), 'rgb', op['color_rgb'])
                       or not color_matches(lens.get('ToColor'), 'rgb', op['second_color_rgb'])):
        raise RuntimeError('READBACK_FAILED: custom lens color map differs')


def _verify_extrude(effect, op):
    e=effect['extrude']
    wanted=[op['vanishing_point_x'],op['vanishing_point_y']]
    if e['Type']!=EXTRUDES[op['kind']] or e['Depth']!=op['depth'] or e['Shading']!=SHADING[op['shading']] or any(abs(a-b)>0.001 for a,b in zip(e['vanishing_point']['position_mm'],wanted)):
        raise RuntimeError('READBACK_FAILED: extrude projection, depth or shading differs')
    colors = e.get('colors', {})
    if ((e['Shading'] in (1, 2) and not color_matches(colors.get('BaseColor'), 'rgb', op['color_rgb']))
            or (e['Shading'] == 2 and not color_matches(colors.get('ShadingColor'), 'rgb', op['shading_color_rgb']))):
        raise RuntimeError('READBACK_FAILED: extrude base or shading color differs')


def _verify_distortion(effect, op):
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


def verify_effect(effects,op,geo=None,participants=None,template_curve=None):
    expected=CREATE_EFFECT_TYPES[op['op']]
    if not effects or len(effects)!=1 or effects[0]['native_type']!=expected:
        raise RuntimeError('READBACK_FAILED: expected exactly one requested native effect')
    effect=effects[0]
    if expected==0:
        b=effect['blend']
        if b['Steps']!=op['steps'] or [b['start_shape_id'],b['end_shape_id']] != list(participants or ()):
            raise RuntimeError('READBACK_FAILED: blend count or control relationship differs')
    elif expected==9:
        _verify_lens(effect, op)
    elif expected==2:
        e=effect['envelope']
        if e['Mode']!=ENVELOPES[op['mode']] or e['KeepLines']!=op['keep_lines'] or e['container']!=template_curve:
            raise RuntimeError('READBACK_FAILED: envelope mode or actual template curve differs')
    elif expected==1:
        _verify_extrude(effect, op)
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
        _verify_distortion(effect, op)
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
