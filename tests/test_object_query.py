"""Object discovery must find nested, later-page items without changing Corel."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from core.object_query import ObjectQuery, query_snapshot
from tools import live


@pytest.fixture
def document():
    def shape(sid, name, kind, text='', **extra):
        return dict(shape_id=sid, name=name, native_type=kind, type={3:'curve',6:'text',7:'group'}[kind],
                    layer='标注' if kind==6 else '地层', parent_path=[], locked=False,
                    bounds=dict(x=10,y=20,width=30,height=10), text=text, **extra)
    group=shape('g','Legend',7)
    nested=shape('t','K1 地层',6,'上白垩统 K1 界线')
    nested.update(parent_path=['g'],locked=True)
    return {'pages':[
        {'shapes':[shape('p1','Title',6,'CorelDRAW GEOLOGY'),shape('line','Boundary',3)]},
        {'shapes':[group,nested,shape('p2','Footer',6,'末页')]}]}


def test_query_combines_filters_and_returns_stable_nested_location(document):
    original=deepcopy(document)
    result=query_snapshot(document,ObjectQuery(native_types=[6],layer_name='标注',text_contains='k1',
        name_contains='地层',locked=True,page_indices=[2],region_mm=dict(x=20,y=15,width=5,height=10)))
    assert result['total_matches']==1 and result['next_offset'] is None
    assert result['objects'][0]['shape_id']=='t'
    assert result['objects'][0]['page']==2 and result['objects'][0]['parent_path']==['g']
    assert result['objects'][0]['text_excerpt']=='上白垩统 K1 界线'
    assert document==original


def test_query_pagination_is_document_order_and_reports_total(document):
    first=query_snapshot(document,ObjectQuery(limit=2))
    second=query_snapshot(document,ObjectQuery(limit=2,offset=2))
    last=query_snapshot(document,ObjectQuery(limit=2,offset=4))
    assert [x['shape_id'] for x in first['objects']+second['objects']+last['objects']]==['p1','line','g','t','p2']
    assert [first['next_offset'],second['next_offset'],last['next_offset']]==[2,4,None]
    assert all(x['total_matches']==5 for x in [first,second,last])


def test_query_case_and_top_level_are_explicit(document):
    assert query_snapshot(document,ObjectQuery(name_equals='title'))['total_matches']==1
    assert query_snapshot(document,ObjectQuery(name_equals='title',case_sensitive=True))['total_matches']==0
    assert query_snapshot(document,ObjectQuery(top_level_only=True,native_types=[6]))['total_matches']==2
    assert query_snapshot(document,ObjectQuery(text_contains='k1',case_sensitive=True))['total_matches']==0


def test_query_region_handles_zero_width_line_and_edge_contact(document):
    document['pages'][0]['shapes'][1]['bounds'].update(x=40,width=0)
    result=query_snapshot(document,ObjectQuery(native_types=[3],region_mm=dict(x=40,y=20,width=5,height=5)))
    assert result['total_matches']==1
    assert query_snapshot(document,ObjectQuery(native_types=[3],region_mm=dict(x=41,y=20,width=5,height=5)))['total_matches']==0


def test_query_excerpt_keeps_long_text_match_visible(document):
    document['pages'][0]['shapes'][0]['text']='a'*800+'Fault F7'+'b'*800
    row=query_snapshot(document,ObjectQuery(text_contains='fault f7'))['objects'][0]
    assert 'Fault F7' in row['text_excerpt'] and len(row['text_excerpt'])<=242
    assert row['text_length']==1608 and row['text_truncated'] is True


def test_query_rejects_nonexistent_page_instead_of_silent_empty(document):
    with pytest.raises(ValueError,match='page'):
        query_snapshot(document,ObjectQuery(page_indices=[3]))


@pytest.mark.parametrize('params',[{'limit':0},{'limit':501},{'offset':-1},{'native_types':[]},
    {'page_indices':[0]},{'page_indices':[]},{'region_mm':{'x':0,'y':0,'width':0,'height':1}},
    {'raw_cql':'@name.delete()'}])
def test_query_rejects_invalid_or_executable_parameters(params):
    with pytest.raises(ValidationError):ObjectQuery(**params)


@pytest.mark.parametrize('changed',[False,True])
def test_bound_query_reuses_complete_snapshot_and_checks_fingerprint(monkeypatch,document,changed):
    def execute(session_id,action,**kwargs):
        assert session_id=='bound'
        assert kwargs['with_before_snapshot'] and kwargs['refresh_fingerprint']
        assert kwargs.get('mutation',False) is False
        result=action(None,document)
        return {'result':result,'revision':4,'verification':{'before':'same','after':'different' if changed else 'same'}}
    monkeypatch.setattr(live,'session_manager',SimpleNamespace(execute=execute))
    result=live.query_objects('bound',ObjectQuery(text_contains='K1'))
    assert result.success is (not changed)
    if changed:assert 'QUERY_CHANGED_NATIVE_STATE' in result.error
    else:assert result.data['result']['objects'][0]['shape_id']=='t' and result.data['revision']==4
