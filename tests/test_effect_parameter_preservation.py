"""Unchanged bounds must not hide edits to native effect parameters."""
from types import SimpleNamespace as NS
import pytest
from core.coordinates import PageGeometry
from core.effects import read_effects
from core.operations import inspect_document_raw
from core.verification import check_patch
from test_operations import Document,Shape,Collection


def effect_fixture(kind):
    if kind=='shadow':
        body=NS(OffsetX=4.,OffsetY=-3.,Opacity=60,Feather=10,FeatherType=4,
            FeatherEdge=0,Type=0,PerspectiveAngle=-45.,PerspectiveStretch=1.,
            Fade=1,MergeMode=0,Color=None,ShadowGroup=NS(StaticID=99))
        return NS(Type=5,DropShadow=body),body,'Opacity',61
    if kind=='perspective':
        body=NS(UseHorizVanishingPoint=True,UseVertVanishingPoint=False,
            HorizVanishingPointX=200.,HorizVanishingPointY=30.,
            VertVanishingPointX=50.,VertVanishingPointY=500.)
        return NS(Type=8,Perspective=body),body,'HorizVanishingPointX',210.
    mode={'push_pull':0,'zipper':1,'twister':2}[kind]
    body=NS(Type=mode,OriginX=30.,OriginY=20.,PushPull=NS(Amplitude=20),
            Zipper=NS(Amplitude=10,Frequency=5,Random=False,Smooth=False,Local=False),
            Twister=NS(Angle=30.))
    sub=getattr(body,{0:'PushPull',1:'Zipper',2:'Twister'}[mode])
    return NS(Type=7,Distortion=body),sub,'Angle' if mode==2 else 'Amplitude',40


@pytest.mark.parametrize('kind',['shadow','push_pull','zipper','twister','perspective'])
def test_foreign_effect_parameter_change_is_rejected_with_identical_geometry(kind):
    doc=Document();target=Shape(1,1,10,20,30,40);protected=Shape(2,1,50,20,30,40)
    effect,body,field,value=effect_fixture(kind)
    protected.Effects=Collection([effect]);doc.ActivePage.Shapes.values.extend([target,protected])
    before=inspect_document_raw(doc);setattr(body,field,value);after=inspect_document_raw(doc)
    assert before['shapes'][1]['bounds']==after['shapes'][1]['bounds']
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'shape.move','target':'1',
            **{k:before['shapes'][0]['bounds'][k] for k in ('x','y')}}],[{'shape_id':'1'}])


def test_shadow_offset_and_distortion_origin_are_physical_page_coordinates():
    geo=PageGeometry(2,10,25.4)
    effect,_,_,_=effect_fixture('shadow')
    shadow=read_effects(NS(Effects=Collection([effect])),geo,lambda c:c)[0]
    assert shadow['shadow']['offset_mm']==[101.6,76.2]
    effect,_,_,_=effect_fixture('push_pull')
    distortion=read_effects(NS(Effects=Collection([effect])),geo,lambda c:c)[0]
    assert distortion['distortion']['origin_mm']==[711.2,-254.0]


def test_custom_distortion_does_not_claim_modeled_parameter_coverage():
    body=NS(Type=3,OriginX=5.,OriginY=6.)
    result=read_effects(NS(Effects=Collection([NS(Type=7,Distortion=body)])),
                        PageGeometry(0,100,1),lambda c:c)[0]
    assert result['modeled'] is False and result['distortion']['Type']==3


def test_native_effect_getter_failure_is_not_replaced_with_defaults():
    class Broken:
        @property
        def Opacity(self):raise RuntimeError('native getter failed')
    with pytest.raises(RuntimeError,match='native getter failed'):
        read_effects(NS(Effects=Collection([NS(Type=5,DropShadow=Broken())])),
                     PageGeometry(0,100,1),lambda c:c)
