"""Enums, coordinates and per-effect state."""
from __future__ import annotations

from core.style_values import BLENDS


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


def _values(obj,fields):
    return {k:(round(float(v),5)+0.0 if isinstance(v,float) else v)
            for k in fields for v in [getattr(obj,k)]}


def _point(obj,geo):
    return [round(float(v),5)+0.0 for v in geo.public_point(obj.PositionX,obj.PositionY)]


def _read_lens(item, shape, effect, geo, read_color):
    if int(shape.Type)==7:
        # v21 exposes an aggregate lens record on a frozen-result
        # group; its IVGEffectLens getters raise RPC_E_SERVERFAULT.
        # The actual controller is a child and is read independently.
        item.update(modeled=False,aggregate_lens=True,
            controller_shape_ids=[str(child.StaticID) for child in shape.Shapes
                if any(int(e.Type)==9 for e in child.Effects)])
        return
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


def _read_path_controls(item, effect, shape):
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
            _read_path_controls(item, effect, shape)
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
            _read_lens(item, shape, effect, geo, read_color)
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
