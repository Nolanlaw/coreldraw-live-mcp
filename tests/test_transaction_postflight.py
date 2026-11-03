"""One complete post-commit state serves validation and session fingerprinting."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core import sessions
import test_sessions as fixtures


def test_snapshot_preflight_receives_the_same_complete_state_before_any_command_group(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    observed=[]
    def preflight(document,before):
        assert document is doc and doc.begin_calls==0
        observed.append(before)
    def change(document,before):
        assert before is observed[0]
        document.ActivePage.Shapes(1).PositionX=42
    manager.execute(session.session_id,change,mutation=True,expected_revision=0,
        with_before_snapshot=True,preflight=preflight,preflight_uses_snapshot=True,
        postflight=lambda document,before,after,value:value)
    assert len(observed)==1 and doc.begin_calls==doc.end_calls==1


def test_rejected_snapshot_preflight_preserves_native_history_and_old_redo_branch(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    previous={'before':'a','after':'b'};manager._redo[session.session_id].append(previous)
    def reject(document,before):raise ValueError('Explicit reference detachment is missing')
    with pytest.raises(RuntimeError,match='detachment'):
        manager.execute(session.session_id,lambda *args:None,mutation=True,expected_revision=0,
            with_before_snapshot=True,preflight=reject,preflight_uses_snapshot=True)
    assert doc.begin_calls==doc.end_calls==doc.undo_calls==0
    assert manager._redo[session.session_id]==[previous] and session.revision==0


def test_postflight_receives_complete_states_and_reuses_the_final_fingerprint(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    original=sessions.semantic_document;reads=[]
    def observed(document):
        state=original(document);reads.append(state);return state
    monkeypatch.setattr(sessions,'semantic_document',observed)
    def change(document,before):
        document.ActivePage.Shapes(1).PositionX=42
        return {'edited':'1'}
    def validate(document,before,after,result):
        assert doc.end_calls==1
        assert before!=after
        return {**result,'verified':True}
    out=manager.execute(session.session_id,change,mutation=True,expected_revision=0,
        with_before_snapshot=True,postflight=validate)
    assert len(reads)==2
    assert out['result']=={'edited':'1','verified':True}
    assert out['verification']['after']==sessions._state_fingerprint(reads[-1])
    assert session.revision==1 and not session.recovery_required


@pytest.mark.parametrize('change_native',[False,True])
def test_failed_postflight_consumes_its_closed_native_group_even_when_unchanged(monkeypatch,change_native):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    initial=doc.ActivePage.Shapes(1).PositionX
    manager._redo[session.session_id].append({'before':session.fingerprint,'after':'old-redo-branch'})
    def undo():
        doc.undo_calls+=1;doc.ActivePage.Shapes(1).PositionX=initial
    doc.Undo=undo
    def change(document,before):
        if change_native:document.ActivePage.Shapes(1).PositionX=42
    def reject(*args):raise RuntimeError('PRESERVATION_FAILED: injected invalid native result')
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        manager.execute(session.session_id,change,mutation=True,expected_revision=0,
            with_before_snapshot=True,postflight=reject)
    # v21 creates a step for every Begin/End pair, including an empty pair.
    assert doc.undo_calls==1
    assert doc.ActivePage.Shapes(1).PositionX==initial
    assert doc.end_calls==1 and session.revision==0 and not session.recovery_required
    assert manager._redo[session.session_id]==[]


def test_failed_final_readback_stays_recovery_required(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    original=sessions.semantic_document;calls=0
    def failed_read(document):
        nonlocal calls
        calls+=1
        if calls==2:raise RuntimeError('native read fault')
        return original(document)
    monkeypatch.setattr(sessions,'semantic_document',failed_read)
    with pytest.raises(RuntimeError,match='RECOVERY_REQUIRED'):
        manager.execute(session.session_id,lambda doc,before:None,mutation=True,expected_revision=0,
            with_before_snapshot=True,postflight=lambda *args:None)
    assert session.recovery_required and doc.undo_calls==0


def test_operation_preflight_font_report_and_write_share_one_request_local_index(monkeypatch):
    from core import operations
    import test_operations as native_fixtures
    doc=native_fixtures.Document()
    operations.apply_operations_raw(doc,[{'op':'shape.create_rectangle','name':'box','bounds':{'x':10,'y':20,'width':30,'height':40}}])
    index=operations.ShapeIndex(doc.ActivePage)
    def unexpected_index(*args):raise AssertionError('a redundant full object walk was requested')
    monkeypatch.setattr(operations,'ShapeIndex',unexpected_index)
    ops=[{'op':'shape.move','target':'box','x':20,'y':30}]
    prepared=operations.prepare_operations(doc,ops,index=index)
    assert operations.font_reports(doc,prepared,index=index)==[]
    result=operations.apply_operations_raw(doc,prepared,index=index)
    assert result[0]['shape_id']=='1'
    assert operations.inspect_document_raw(doc)['shapes'][0]['bounds']['x']==20


def test_native_undo_and_redo_each_keep_only_two_complete_reads(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    original_x=doc.ActivePage.Shapes(1).PositionX
    manager.execute(session.session_id,lambda doc:setattr(doc.ActivePage.Shapes(1),'PositionX',42),
        mutation=True,expected_revision=0)
    doc.Undo=lambda:setattr(doc.ActivePage.Shapes(1),'PositionX',original_x)
    doc.Redo=lambda:setattr(doc.ActivePage.Shapes(1),'PositionX',42)
    original=sessions.semantic_document;reads=[]
    def counted(document):
        reads.append(True);return original(document)
    monkeypatch.setattr(sessions,'semantic_document',counted)
    manager.undo(session.session_id)
    assert len(reads)==2 and session.revision==2
    assert doc.ActivePage.Shapes(1).PositionX==original_x
    reads.clear();manager.undo(session.session_id,redo=True)
    assert len(reads)==2 and session.revision==3
    assert doc.ActivePage.Shapes(1).PositionX==42


def test_final_snapshot_follows_native_optimization_restore_and_refresh(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    original=sessions.semantic_document;events=[]
    conn.app.Optimization=False
    conn.app.Refresh=lambda:events.append(('refresh',conn.app.Optimization))
    def read(document):
        events.append(('read',conn.app.Optimization))
        return original(document)
    monkeypatch.setattr(sessions,'semantic_document',read)
    manager.execute(session.session_id,lambda document,before:setattr(document.ActivePage.Shapes(1),'PositionX',42),
        mutation=True,expected_revision=0,with_before_snapshot=True,postflight=lambda doc,before,after,value:value)
    assert events==[('read',False),('refresh',False),('read',False)]


@pytest.mark.parametrize('kind',['symbol.define','symbol.create_instance','shape.step_repeat'])
def test_resource_backed_copy_proofs_never_run_inside_native_command_group(monkeypatch,tmp_path,kind):
    """Scratch-document readbacks must not corrupt the source's native Undo."""
    from tools import live
    from core import symbol_readback
    from core.journal import Journal
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    monkeypatch.setattr(live,'session_manager',manager)
    journal=Journal(tmp_path/'receipts.sqlite')
    monkeypatch.setattr(live,'get_journal',lambda:journal)
    monkeypatch.setattr(live,'prepare_operations',lambda *a,**k:None)
    monkeypatch.setattr(live,'font_reports',lambda *a,**k:[])
    phases=[]
    def content(document,roots,**kwargs):
        assert doc.begin_calls==doc.end_calls, 'resource export while command group is open'
        phases.append(('read',doc.begin_calls,doc.end_calls))
        return {'local_shapes':[{'complete':'pattern bytes and styled text'}]}
    monkeypatch.setattr(symbol_readback,'read_symbol_content',content)
    def write(document,ops,**kwargs):
        assert doc.begin_calls==1 and doc.end_calls==0
        assert kwargs['defer_content_proofs'] is True
        if kind=='symbol.create_instance':assert kwargs['source_content'] is None
        else:assert kwargs['source_content']['local_shapes']
        phases.append(('write',doc.begin_calls,doc.end_calls))
        document.ActivePage.Shapes(1).PositionX=42
        row={'op':kind,'shape_id':'1','content_root_ids':['1']}
        if kind=='shape.step_repeat':row['array_instances']=[{'shape_id':'1'}]
        return [row]
    monkeypatch.setattr(live,'apply_operations_raw',write)
    def verify(before,after,ops,rows,*args):
        proof=(rows[0]['array_instances'][0]['content'] if kind=='shape.step_repeat' else rows[0]['symbol_after'])
        assert proof['local_shapes'] and doc.end_calls==1
        phases.append(('verify',1,1))
        return {'verified':True}
    monkeypatch.setattr(live,'check_patch',verify)
    op=({'op':kind,'definition_name':'master','name':'instance','x_mm':10,'y_mm':20}
        if kind=='symbol.create_instance' else
        {'op':kind,'target':'1','definition_name':'master','name':'instance'} if kind=='symbol.define' else
        {'op':kind,'target':'1','copies':1,'name_prefix':'array','offset_x_mm':1})
    result=live.apply_operations(session.session_id,0,'resource lifecycle',[op],f'copy-{kind}',record_process=False)
    assert result.success, result.error
    assert phases==([] if kind=='symbol.create_instance' else [('read',0,0)])+[('write',1,0),('read',1,1),('verify',1,1)]
    assert session.revision==1 and not session.recovery_required


def test_dimension_precision_rebinds_adjacent_history_and_still_rejects_small_human_edits(monkeypatch):
    from copy import deepcopy
    from test_dimensions import restoration_fixture
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    current=restoration_fixture()
    monkeypatch.setattr(sessions,'semantic_document',lambda document:deepcopy(current))
    session.fingerprint=sessions._state_fingerprint(current)
    def resize(document,before):current['pages'][0]['shapes'][0]['bounds']['width']+=10
    for revision in range(2):
        manager.execute(session.session_id,resize,mutation=True,expected_revision=revision,
            with_before_snapshot=True,postflight=lambda doc,before,after,value:value)
    def undo():
        current['pages'][0]['shapes'][0]['bounds']['width']-=10
        current['pages'][0]['shapes'][3]['bounds']['y']=20.0001
    redo_calls=[]
    def redo():
        redo_calls.append(True)
        current['pages'][0]['shapes'][0]['bounds']['width']+=10
    doc.Undo=undo;doc.Redo=redo
    first=manager.undo(session.session_id)
    assert first['result']['dimension_precision_mm']==.0001
    assert manager._undo[session.session_id][-1]['after']==session.fingerprint
    manager.undo(session.session_id)
    assert current['pages'][0]['shapes'][0]['bounds']['width']==30
    manager.undo(session.session_id,redo=True)
    assert current['pages'][0]['shapes'][0]['bounds']['width']==40
    # The same one-tick movement made outside an Agent undo is still a human
    # edit. It must stop redo before the native command is issued.
    current['pages'][0]['shapes'][3]['bounds']['y']+=.0001
    with pytest.raises(RuntimeError,match='changed outside'):
        manager.undo(session.session_id,redo=True)
    assert len(redo_calls)==1 and not session.recovery_required
