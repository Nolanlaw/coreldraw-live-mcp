"""Limited inspection payloads retain complete before/after protection."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core import operations,sessions
from tools import live
import test_sessions as session_fixtures


def test_inspection_reuses_a_complete_snapshot_without_dropping_unreturned_objects(monkeypatch):
    document,connection,manager,session=session_fixtures.SessionTests().manager_for_document()
    second=session_fixtures.Shape();second.StaticID=2;second.Name='outside response limit'
    document.ActivePage.Shapes.values.append(second)
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    monkeypatch.setattr(live,'session_manager',manager)
    reader=operations.inspect_document_raw
    scans=[]
    def counted(*args,**kwargs):
        include=kwargs.get('include_shapes',args[2] if len(args)>2 else True)
        scans.append(include)
        return reader(*args,**kwargs)
    monkeypatch.setattr(operations,'inspect_document_raw',counted)
    monkeypatch.setattr(live,'inspect_document_raw',counted)
    result=live.inspect_document(session.session_id,max_shapes=1)
    assert result.success
    data=result.data
    assert data['result']['truncated']
    assert [s['shape_id'] for s in data['result']['shapes']]==['1']
    assert data['result']['shape_count_returned']==1
    assert data['verification']['before']==data['verification']['after']==session.fingerprint
    assert scans.count(True)==2  # full before and full after, no third page scan
    second.PositionX=88
    import pytest
    with pytest.raises(RuntimeError,match='changed outside'):
        manager.execute(session.session_id,lambda doc:None,mutation=True,expected_revision=0)
    assert document.begin_calls==0


def test_metadata_only_inspection_keeps_complete_fingerprint(monkeypatch):
    document,connection,manager,session=session_fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    monkeypatch.setattr(live,'session_manager',manager)
    result=live.inspect_document(session.session_id,include_shapes=False)
    assert result.success
    assert result.data['result']['shapes']==[]
    assert not result.data['result']['truncated']
    assert result.data['result']['canvas']['width']==210
    assert result.data['verification']['after']==sessions._document_fingerprint(document)


def test_inspection_keeps_complete_master_membership_fields_from_the_verified_snapshot(monkeypatch):
    document,connection,manager,session=session_fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    monkeypatch.setattr(live,'session_manager',manager)
    fields={'master_shape_ids':['1'],'master_projection_offset_mm':[0.0,0.0],
            'master_layers':[{'name':'Shared','visible':True,'editable':True,'printable':True}],
            'background':{'mode':1,'color':'native color','print_export':False}}
    reader=sessions.semantic_document
    def enriched(doc):
        value=reader(doc)
        value['pages'][0].update(fields)
        return value
    monkeypatch.setattr(sessions,'semantic_document',enriched)
    result=live.inspect_document(session.session_id,max_shapes=1)
    assert result.success,result
    for key,value in fields.items():assert result.data['result'][key]==value


def test_mutation_response_keeps_the_same_complete_style_library_as_inspection(monkeypatch,tmp_path):
    from core.journal import Journal
    document,connection,manager,session=session_fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    monkeypatch.setattr(live,'session_manager',manager)
    monkeypatch.setattr(live,'get_journal',lambda:Journal(tmp_path/'journal.sqlite'))
    monkeypatch.setattr(live,'prepare_operations',lambda *args,**kwargs:None)
    monkeypatch.setattr(live,'font_reports',lambda *args,**kwargs:[])
    def move(document,ops,**kwargs):
        document.ActivePage.Shapes(1).PositionX=20
        document.ActivePage.Shapes(1).PositionY=227
        return [{'index':0,'op':'shape.move','shape_id':'1'}]
    monkeypatch.setattr(live,'apply_operations_raw',move)
    reader=sessions.semantic_document
    sheet={'styles':[],'style_sets':[],'object_defaults':[],'color_styles':[]}
    def enriched(doc):
        return {**reader(doc),'readback_contract_version':3,'style_sheet':sheet}
    monkeypatch.setattr(sessions,'semantic_document',enriched)
    session.fingerprint=sessions._state_fingerprint(enriched(document))
    result=live.apply_operations(session.session_id,0,'Move one object',
        [{'op':'shape.move','target':'1','x':20,'y':30}],'style-library-response',record_process=False)
    assert result.success,result
    after=result.data['result']['after']
    assert after['style_sheet']==sheet and after['readback_contract_version']==3
    assert live.inspect_document(session.session_id).data['result']['style_sheet']==sheet
