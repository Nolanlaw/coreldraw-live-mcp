"""Native effects need parameter and generated-geometry protection."""
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.contracts import validate_batch
from core.operations import inspect_document_raw
from core.verification import check_patch
from test_operations import Document,Shape,Collection


def test_typed_contour_contract_rejects_zero_offset():
    assert validate_batch([{'op':'effect.create_contour','target':'source','offset_mm':2,'steps':3}])[0]['direction']=='outside'
    with pytest.raises(ValueError):
        validate_batch([{'op':'effect.create_contour','target':'source','offset_mm':0,'steps':3}])


def test_effect_group_cql_failure_keeps_all_children_in_direct_snapshot():
    doc=Document();group=Shape(1,13,10,20,40,40);child=Shape(2,1,15,25,20,20)
    group.Shapes=Collection([child]);group.Evaluate=lambda q:(_ for _ in ()).throw(RuntimeError('no uniform group color'))
    doc.ActivePage.Shapes.values.append(group)
    result=inspect_document_raw(doc)
    assert [s['shape_id'] for s in result['shapes']]==['1','2']
    assert result['shapes'][1]['parent_path']==['1']


def test_foreign_contour_parameter_change_is_detected_without_bounds_change():
    doc=Document();source=Shape(1,1,10,20,30,40);protected=Shape(2,1,50,20,30,40)
    contour=SimpleNamespace(Direction=1,Offset=2.0,Steps=3,SpacingAcceleration=0,ColorAcceleration=0,
        ColorBlendType=0,EndCapType=2,CornerType=4,MiterLimit=15.0,LinkAcceleration=False,
        ContourGroup=SimpleNamespace(StaticID=3),FillColor=None,FillColorTo=None,OutlineColor=None)
    protected.Effects=Collection([SimpleNamespace(Type=6,Contour=contour)])
    doc.ActivePage.Shapes.values.extend([source,protected])
    before=inspect_document_raw(doc);contour.Steps=4;after=inspect_document_raw(doc)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'shape.move','target':'1',**{k:before['shapes'][0]['bounds'][k] for k in ('x','y')}}],[{'shape_id':'1'}])


def test_noop_or_wrong_contour_parameters_are_not_accepted():
    from core.effects import verify_contour
    op=validate_batch([{'op':'effect.create_contour','target':'source','offset_mm':2,'steps':3}])[0]
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):verify_contour([],op)
    wrong=[{'native_type':6,'contour':{'Direction':1,'Steps':2,'offset_mm':2}}]
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):verify_contour(wrong,op)


@pytest.mark.parametrize('kind',[10,11,16,18])
def test_other_native_effect_groups_are_not_skipped(kind, monkeypatch):
    doc=Document();group=Shape(1,kind,10,20,40,40);child=Shape(2,1,15,25,20,20)
    group.Shapes=Collection([child]);group.Evaluate=lambda q:(_ for _ in ()).throw(RuntimeError('group has no uniform color'))
    doc.ActivePage.Shapes.values.append(group)
    resource={'format':'cdr_embedded_pattern_v1','bytes':17,'sha256':'a'*64}
    mask_reads=[]
    def read_masks(shapes,*,implicit_generated=False):
        ids=[str(shape.StaticID) for shape in shapes]
        mask_reads.append((ids,implicit_generated))
        return {sid:resource for sid in ids}
    monkeypatch.setattr('core.operations.read_transparency_resources',read_masks)
    result=inspect_document_raw(doc)
    assert [s['shape_id'] for s in result['shapes']]==['1','2']
    if kind==16:
        assert mask_reads==[([],False),(['2'],True)]
        assert result['shapes'][1]['embedded_mask_resource']==resource
    else:
        assert mask_reads==[]


def test_foreign_envelope_curve_change_is_detected_without_bounds_change():
    doc=Document();source=Shape(1,1,10,20,30,40);protected=Shape(2,1,50,20,30,40)
    class Elements:
        def __init__(self):self.x=1
        def GetCurveInfo(self):return [SimpleNamespace(PositionX=self.x,PositionY=20,ElementType=0,NodeType=0,Flags=0)]
    curve=Elements()
    protected.Effects=Collection([SimpleNamespace(Type=2,Envelope=SimpleNamespace(Container=curve,CornerIndices=(1,2,3,4),KeepLines=False,Mode=2))])
    doc.ActivePage.Shapes.values.extend([source,protected])
    before=inspect_document_raw(doc);curve.x=5;after=inspect_document_raw(doc)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'fill.remove','target':'1'}],[{'shape_id':'1'}])


def test_new_native_effect_contracts_are_narrow_and_checked():
    ops=validate_batch([
        {'op':'effect.create_blend','target':'one','other_shape_id':'two','steps':4},
        {'op':'effect.create_lens','target':'one','mode':'invert'},
        {'op':'effect.create_envelope','target':'one','template_id':'template'},
        {'op':'effect.create_extrude','target':'one','vanishing_point_x':100,'vanishing_point_y':30}])
    assert len(ops)==4
    with pytest.raises(ValueError):validate_batch([{'op':'effect.create_lens','target':'one','mode':'unknown'}])
    with pytest.raises(ValueError):validate_batch([{'op':'effect.create_blend','target':'one','other_shape_id':'two','steps':0}])


def test_lens_native_fill_rule_does_not_authorize_arbitrary_paint_changes():
    from core.effects import verify_lens_paint
    rgb=lambda a:{'type':1,'color':dict(zip(('RGBRed','RGBGreen','RGBBlue'),a))}
    op={'mode':'invert','color_rgb':[200,50,30]}
    verify_lens_paint({'type':0},rgb([0,0,0]),op)
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):
        verify_lens_paint({'type':0},rgb([0,0,255]),op)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_lens_paint(rgb([10,20,30]),rgb([10,21,30]),op)
    verify_lens_paint(rgb([10,20,30]),rgb([200,50,30]),{**op,'mode':'color_add'})


def test_effect_parameter_edit_rejects_noop_and_unrequested_changes():
    from copy import deepcopy
    from core.effects import verify_effect_edit
    before=[{'index':1,'native_type':6,'modeled':True,'contour':{'Steps':3,'offset_mm':2,'Direction':1}}]
    op={'op':'effect.set_contour','effect_index':1,'steps':5}
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):verify_effect_edit(before,before,op)
    after=deepcopy(before);after[0]['contour']['Steps']=5
    verify_effect_edit(before,after,op)
    after[0]['contour']['offset_mm']=4
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):verify_effect_edit(before,after,op)
    verify_effect_edit(before,[],{'op':'effect.remove','effect_index':1})
