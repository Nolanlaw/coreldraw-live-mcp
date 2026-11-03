"""Native and client budgets allow large drawings without invalid wait values."""
import sys,math
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core import connection,sessions
import test_sessions as fixtures


def test_default_and_explicit_large_drawing_budgets_are_configurable(monkeypatch):
    monkeypatch.delenv('COREL_OPERATION_TIMEOUT_SECONDS',raising=False)
    assert connection.operation_timeout()==900
    monkeypatch.setenv('COREL_OPERATION_TIMEOUT_SECONDS','1200')
    assert connection.operation_timeout()==1200
    assert connection.operation_timeout(1800)==1800
    assert connection.operation_timeout(0.000001)==0.000001
    for value in [0,-1,math.inf,math.nan,1801,True]:
        with pytest.raises(ValueError):connection.operation_timeout(value)


def test_session_queue_uses_the_same_configured_budget(monkeypatch):
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    monkeypatch.setenv('COREL_OPERATION_TIMEOUT_SECONDS','1200')
    observed=[];original=conn.safe_call
    def capture(func,*args,**kwargs):
        observed.append(kwargs['timeout']);return original(func,*args,**kwargs)
    conn.safe_call=capture
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    manager.execute(session.session_id,lambda doc:None)
    manager.execute(session.session_id,lambda doc:None,timeout=1800)
    assert observed==[1200,1800]


@pytest.mark.parametrize('tool_name',['inspect_document','inspect_objects'])
def test_detailed_read_budget_reaches_native_queue_and_rejects_invalid_values(monkeypatch,tool_name):
    from tools import live
    doc,conn,manager,session=fixtures.SessionTests().manager_for_document()
    observed=[];original=conn.safe_call
    def capture(func,*args,**kwargs):
        observed.append(kwargs['timeout']);return original(func,*args,**kwargs)
    conn.safe_call=capture
    monkeypatch.setattr(sessions,'get_connection',lambda:conn)
    monkeypatch.setattr(live,'session_manager',manager)
    result=getattr(live,tool_name)(session.session_id,timeout_seconds=1800)
    assert result.success and observed==[1800]
    invalid=getattr(live,tool_name)(session.session_id,timeout_seconds=1801)
    assert not invalid.success and observed==[1800]
