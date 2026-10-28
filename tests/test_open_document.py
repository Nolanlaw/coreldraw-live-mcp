"""Open-by-path should reuse an already open document, including dirty state."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import sessions
from test_sessions import Collection


def make_manager(monkeypatch, app):
    manager = sessions.SessionManager()
    monkeypatch.setattr(manager, '_ensure_connected', lambda: None)
    monkeypatch.setattr(manager, '_call', lambda fn, **kwargs: fn())
    monkeypatch.setattr(manager, '_metadata', lambda doc, ordinal: {
        'name': doc.FileName, 'path': str(Path(doc.FilePath) / doc.FileName), 'ordinal': ordinal,
        'fingerprint': 'fixture', 'identity_token': 'token', 'page_id': 'page', 'page_index': 1})
    monkeypatch.setattr(sessions, 'get_connection', lambda: SimpleNamespace(app=app))
    return manager


def test_open_file_reuses_dirty_document(monkeypatch, tmp_path):
    source = tmp_path / 'fixture.cdr'
    source.write_bytes(b'cdr fixture')
    doc = SimpleNamespace(FileName=source.name, FilePath=str(tmp_path), Dirty=True)
    app = SimpleNamespace(Documents=Collection([doc]), OpenDocument=lambda path: pytest.fail('must reuse open document'))
    manager = make_manager(monkeypatch, app)
    session, opened = manager.open_file(str(source))
    assert not opened and session.mode == 'edit_file' and doc.Dirty


def test_open_file_opens_once_and_reuses(monkeypatch, tmp_path):
    source = tmp_path / 'fixture.cdr'
    source.write_bytes(b'cdr fixture')
    docs = Collection([])
    opened = []
    def native_open(path):
        opened.append(path)
        doc = SimpleNamespace(FileName=source.name, FilePath=str(tmp_path), Dirty=False)
        docs.values.append(doc)
        return doc
    app = SimpleNamespace(Documents=docs, OpenDocument=native_open)
    manager = make_manager(monkeypatch, app)
    first, is_new = manager.open_file(str(source))
    second, again = manager.open_file(str(source))
    assert is_new and not again and len(opened) == 1
    assert first.file_path == second.file_path


def test_open_file_rejects_invalid_paths(monkeypatch, tmp_path):
    manager = make_manager(monkeypatch, SimpleNamespace())
    with pytest.raises(ValueError):
        manager.open_file('relative.cdr')
    with pytest.raises(ValueError):
        manager.open_file(str(tmp_path / 'missing.cdr'))


def test_open_failure_does_not_discard_new_dirty_document(monkeypatch, tmp_path):
    source = tmp_path / 'fixture.cdr'
    source.write_bytes(b'cdr fixture')
    docs = Collection([])
    closed = []
    doc = SimpleNamespace(FileName=source.name, FilePath=str(tmp_path), Dirty=True,
                          Close=lambda: closed.append(True))
    def native_open(path):
        docs.values.append(doc)
        return doc
    manager = make_manager(monkeypatch, SimpleNamespace(Documents=docs, OpenDocument=native_open))
    def fail_metadata(*args):
        raise RuntimeError('inspection failed')
    monkeypatch.setattr(manager, '_metadata', fail_metadata)
    with pytest.raises(RuntimeError, match='inspection failed'):
        manager.open_file(str(source))
    assert doc.Dirty and closed == []
