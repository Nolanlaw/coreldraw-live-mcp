"""Physical array placement and complete editable copy preservation."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from core import repetition
from core.coordinates import PageGeometry
from core.symbol_readback import canonical_definition_shapes
from test_symbol_verification import shape


def operation(**changes):
    return repetition.StepRepeat(target='source', copies=2, offset_x_mm=-12,
                                 offset_y_mm=8, name_prefix='copy', **changes).model_dump()


@pytest.mark.parametrize('changes', [dict(copies=0), dict(copies=1001),
                                     dict(offset_x_mm=float('nan')), dict(offset_y_mm=float('inf'))])
def test_invalid_array_cannot_enter_the_native_writer(changes):
    values=dict(target='source', copies=2, name_prefix='copy')
    values.update(changes)
    with pytest.raises(ValidationError):repetition.StepRepeat(**values)


@pytest.mark.parametrize('problem', ['effect', 'clone', 'master', 'linked_text', 'unsupported', 'collision', 'limit'])
def test_preflight_rejects_incomplete_or_unbounded_copy_graphs(monkeypatch, problem):
    native=SimpleNamespace(Type=1, Effects=SimpleNamespace(Count=0))
    relation={'is_clone':False,'clone_ids':[]}
    if problem=='effect':native.Effects.Count=1
    if problem=='clone':relation['is_clone']=True
    if problem=='master':relation['clone_ids']=['other']
    if problem=='unsupported':native.Type=14
    if problem=='linked_text':
        native.Type=6
        native.Text=SimpleNamespace(Type=1,Frame=SimpleNamespace(NextLinkedFrame=object(),PreviousLinkedFrame=None))
    monkeypatch.setattr(repetition,'read_clone_state',lambda s:relation)
    with pytest.raises(ValueError):
        repetition.preflight_repetition([native],operation(),{'copy_2'} if problem=='collision' else set(),
                                        current_count=99999 if problem=='limit' else 1)


@pytest.mark.parametrize('factor',[1,25.4])
def test_native_reverse_range_is_bound_to_physical_offsets_and_restores_selection(monkeypatch,factor):
    geo=PageGeometry(17,200,factor)
    selected=[];old=SimpleNamespace(StaticID=99)
    def native(sid,x,y):
        return SimpleNamespace(StaticID=sid,Name='source',LeftX=17+x/factor,
                               BottomY=200-(y+15)/factor,SizeWidth=30/factor,SizeHeight=15/factor)
    source=native(1,10,20)
    copies=[native(2,-2,28),native(3,-14,36)]
    calls=[]
    def repeat(*args):
        assert selected==[source]
        calls.append(args)
        # Native offset mode ignores direction enums and uses signed native Y.
        copies[:]=[native(i+1,10+i*args[1]*factor,20-i*args[2]*factor) for i in (1,2)]
        return SimpleNamespace(Count=2,Item=lambda i:list(reversed(copies))[i-1])
    source.StepAndRepeat=repeat
    source.CreateSelection=lambda:selected.__setitem__(slice(None),[source])
    restore=SimpleNamespace(Add=lambda s:selected.append(s),CreateSelection=lambda:None)
    doc=SimpleNamespace(SelectionRange=[old],ClearSelection=lambda:selected.clear(),
                        Application=SimpleNamespace(CreateShapeRange=lambda:restore))
    monkeypatch.setattr(repetition,'read_symbol_content',lambda *a,**k:pytest.fail('deferred proof queried inside native command'))
    rows,proof=repetition.apply_repetition(doc,source,operation(),geo,source_content={'saved':'before'},defer_content_proofs=True)
    assert calls==[(2,-12/factor,-8/factor,1,1,1,3)]
    assert [row['shape_id'] for row in rows]==['2','3']
    assert [s.Name for s in copies]==['copy_1','copy_2']
    assert proof['source_content']=={'saved':'before'} and selected==[old]


def copy_graph():
    source=shape('1',name='source',native_type=7)
    child=shape('2',parent=['1'],name='editable label',native_type=6)
    child['text']={'content':'地层 α', 'size':14, 'font':'微软雅黑'}
    before={'1':source,'2':child};after=deepcopy(before)
    def content(parts):
        page=deepcopy(parts)
        for part in page:part['layer']=None
        local=deepcopy(page)
        for part in local:
            part['bounds']['x']-=10;part['bounds']['y']-=20
        return {'page_shapes':page,'local_shapes':canonical_definition_shapes(local)}
    row={'source_id':'1','source_content':content([source,child]),'array_instances':[]}
    for i in (1,2):
        root=deepcopy(source);root.update(shape_id=str(i*10),name=f'copy_{i}')
        part=deepcopy(child);part.update(shape_id=str(i*10+1),parent_path=[root['shape_id']])
        for obj in (root,part):
            obj['bounds']['x']-=12*i;obj['bounds']['y']+=8*i
            after[obj['shape_id']]=obj
        proof=content([root,part])
        for obj in proof['local_shapes']:
            obj['bounds']['x']+=12*i;obj['bounds']['y']-=8*i
        row['array_instances'].append({'shape_id':root['shape_id'],'index':i,'content':proof})
    return before,after,row


def test_every_copied_descendant_is_bound_to_both_full_native_proofs():
    before,after,row=copy_graph()
    assert repetition.verify_repetition(before,after,operation(),row)=={'10','11','20','21'}


@pytest.mark.parametrize('damage',['child_text','master','placement','missing_descendant','extra_descendant','stale_proof'])
def test_array_cannot_hide_content_or_identity_changes(damage):
    before,after,row=copy_graph()
    if damage=='child_text':
        after['11']['text']['content']='改坏了'
        row['array_instances'][0]['content']['page_shapes'][1]['text']['content']='改坏了'
        row['array_instances'][0]['content']['local_shapes'][1]['text']['content']='改坏了'
    if damage=='master':after['1']['bounds']['width']+=1
    if damage=='placement':
        after['10']['bounds']['x']+=1
        row['array_instances'][0]['content']['page_shapes'][0]['bounds']['x']+=1
    if damage=='missing_descendant':del after['11']
    if damage=='extra_descendant':after['12']=shape('12',parent=['10'])
    if damage=='stale_proof':row['array_instances'][0]['content']['page_shapes'][0]['name']='forged'
    with pytest.raises(RuntimeError):repetition.verify_repetition(before,after,operation(),row)
