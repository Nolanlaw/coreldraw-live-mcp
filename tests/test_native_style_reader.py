"""Optional native reads cannot accept another host or silently omit a failed read."""
import json
from types import SimpleNamespace

import pytest

from core.native_style_reader import BUILD_ID, read_native_style, validate_host


@pytest.mark.parametrize('attribute,value', [('HostProcessId', 72), ('HostVersion', 'v22'), ('BuildId', 'old')])
def test_native_reader_rejects_wrong_process_version_and_unverified_build(attribute, value):
    reader = SimpleNamespace(HostProcessId=71, HostVersion='v21', BuildId=BUILD_ID)
    setattr(reader, attribute, value)
    with pytest.raises(RuntimeError, match='identity mismatch'):
        validate_host(reader, 71, 'v21')


def test_native_reader_retains_nested_unicode_values_without_reinterpretation():
    expected = {'font': '宋体', 'fill': {'type': '1', 'inks': [1, 2, 3]}, 'feature': None}
    connection = SimpleNamespace(native_style_reader=SimpleNamespace(ResolveStyle=lambda _: json.dumps(expected)))
    assert read_native_style(object(), connection) == expected


@pytest.mark.parametrize('raw', ['{incomplete', '[]', 'null'])
def test_malformed_native_result_is_discarded_and_disables_acceleration(raw):
    connection = SimpleNamespace(native_style_reader=SimpleNamespace(ResolveStyle=lambda _: raw),
                                 native_style_reader_status={'pid': 71, 'status': 'available'})
    assert read_native_style(object(), connection) is None
    assert connection.native_style_reader is None
    assert connection.native_style_reader_status['status'] == 'reference_fallback'
    assert connection.native_style_reader_status['pid'] == 71


def test_native_error_uses_complete_reference_reader_including_inherited_nested_values(monkeypatch):
    from core.appearance import resolved_native_style
    import core.connection

    def fail(_):
        raise RuntimeError('Disconnected CPG')

    connection = SimpleNamespace(native_style_reader=SimpleNamespace(ResolveStyle=fail))
    monkeypatch.setattr(core.connection, 'get_connection', lambda: connection)

    class Style:
        _oleobj_ = object()
        def __init__(self, values): self.values = values
        def GetAllPropertyNames(self): return list(self.values)
        def GetPropertyAsString(self, name):
            value = self.values[name]
            return '{}' if isinstance(value, Style) else json.dumps(value)
        def GetProperty(self, name): return self.values[name]

    style = Style({'fill': Style({'primaryColor': 'real native ink', 'overprint': True}), 'ss03': '2'})
    assert resolved_native_style(style) == {'fill': {'primaryColor': 'real native ink', 'overprint': True}, 'ss03': '2'}
    assert connection.native_style_reader_status['status'] == 'reference_fallback'


@pytest.mark.parametrize('mismatch',[None,'pid','version','build'])
def test_native_attachment_returns_only_the_identified_host_without_class_activation(monkeypatch,mismatch):
    pythoncom=pytest.importorskip('pythoncom')
    client=pytest.importorskip('win32com.client')
    processes=pytest.importorskip('win32process')
    from core.native_style_reader import CLSID,get_native_application
    app=SimpleNamespace(Version='v21',AppWindow=SimpleNamespace(Handle=42))
    reader=SimpleNamespace(HostProcessId=71,HostVersion='v21',BuildId=BUILD_ID,HostApplication=app)
    if mismatch=='pid':reader.HostProcessId=72
    if mismatch=='version':reader.HostVersion='v22'
    if mismatch=='build':reader.BuildId='old'
    def get_active(clsid):
        assert clsid==CLSID
        return SimpleNamespace(QueryInterface=lambda iid:reader)
    def wrap_existing(obj):
        assert obj is reader,'A ProgID would activate a class factory'
        return obj
    def host_process(handle):
        assert handle==42
        return 1,71
    monkeypatch.setattr(pythoncom,'GetActiveObject',get_active)
    monkeypatch.setattr(client,'Dispatch',wrap_existing)
    monkeypatch.setattr(processes,'GetWindowThreadProcessId',host_process)
    if mismatch:
        with pytest.raises(RuntimeError,match='identity mismatch'):
            get_native_application('CorelDRAW.Application.21')
    else:
        assert get_native_application('CorelDRAW.Application.21') is app
