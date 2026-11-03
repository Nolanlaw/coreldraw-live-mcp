"""Portable launcher behavior, ownership and stop safety without Corel installed."""
import importlib.util
import json
import sqlite3
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('distribution_manager', ROOT / 'scripts/manage.py')
manager = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = manager
spec.loader.exec_module(manager)


def test_client_configuration_is_portable_and_does_not_modify_profiles(tmp_path):
    data = manager.client_config(19001)
    assert data['codex_toml'] == ('[mcp_servers.coreldraw_local]\nurl = "http://127.0.0.1:19001/mcp"\n'
                                    'startup_timeout_sec = 30\ntool_timeout_sec = 1830\n')
    assert '19001/mcp' in data['dsh_yaml'] and '1830000' in data['dsh_yaml']
    assert not any(tmp_path.iterdir())
    with pytest.raises(ValueError):
        manager.client_config(0)


def test_process_identity_rejects_recycled_pid_wrong_root_and_command(tmp_path):
    root = tmp_path / "图稿 O'Brien"
    root.mkdir()
    record = {'pid': 100, 'root': str(root), 'started': '2026-10-27T12:00:00+00:00'}
    process = {'pid': 100, 'created': record['started'], 'command': f'python "{root / "scripts/run_shared.py"}"'}
    assert manager.owns_process(root, record, process)
    assert not manager.owns_process(root, record, {**process, 'created': '2026-10-26T12:00:00+00:00'})
    assert not manager.owns_process(root, record, {**process, 'command': 'python other-service.py'})
    assert not manager.owns_process(tmp_path, record, process)


def test_stop_refuses_unfinished_request_before_terminating_process(tmp_path, monkeypatch):
    (tmp_path / 'logs').mkdir()
    (tmp_path / 'output').mkdir()
    script = tmp_path / 'scripts/run_shared.py'
    record = {'pid': 100, 'root': str(tmp_path), 'started': '2026-10-27T12:00:00+00:00',
              'url': 'http://127.0.0.1:19001/mcp'}
    (tmp_path / 'logs/shared-service.json').write_text(json.dumps(record))
    db = sqlite3.connect(tmp_path / 'output/events.sqlite3')
    db.execute('CREATE TABLE requests(id TEXT,status TEXT)')
    db.execute("INSERT INTO requests VALUES ('edit-1','running')")
    db.commit(); db.close()
    monkeypatch.setattr(manager, 'process_info', lambda pid: {'pid': pid, 'created': record['started'], 'command': f'python "{script}"'})
    killed = []
    monkeypatch.setattr(manager, 'terminate_owned', lambda *args: killed.append(args))
    with pytest.raises(RuntimeError, match='edit-1'):
        manager.stop(tmp_path)
    assert not killed


def test_start_refuses_an_unrelated_listener_without_spawning(tmp_path, monkeypatch):
    python = tmp_path / '.venv/Scripts/python.exe'
    python.parent.mkdir(parents=True)
    python.write_bytes(b'fixture')
    monkeypatch.setattr(manager, 'require_windows', lambda: None)
    monkeypatch.setattr(manager, 'corel_registered', lambda progid: True)
    monkeypatch.setattr(manager, 'port_free', lambda port: False)
    with pytest.raises(RuntimeError, match='already in use'):
        manager.start(tmp_path, port=19001)
    assert not (tmp_path / 'logs/shared-service.json').exists()


def test_start_never_duplicates_an_owned_process_that_is_not_ready(tmp_path, monkeypatch):
    python = tmp_path / '.venv/Scripts/python.exe'
    python.parent.mkdir(parents=True)
    python.write_bytes(b'fixture')
    (tmp_path / 'logs').mkdir()
    record = {'pid': 100, 'root': str(tmp_path), 'started': '2026-10-27T12:00:00+00:00',
              'url': 'http://127.0.0.1:19001/mcp'}
    (tmp_path / 'logs/shared-service.json').write_text(json.dumps(record))
    monkeypatch.setattr(manager, 'require_windows', lambda: None)
    monkeypatch.setattr(manager, 'corel_registered', lambda progid: True)
    monkeypatch.setattr(manager, 'process_info', lambda pid: {
        'pid': pid, 'created': record['started'], 'command': f'python "{tmp_path / "scripts/run_shared.py"}"'})
    def unavailable(*args, **kwargs):
        raise OSError('Fixture: service is still starting')
    monkeypatch.setattr(manager, 'urlopen', unavailable)
    with pytest.raises(RuntimeError, match='no duplicate was started'):
        manager.start(tmp_path, port=19001)
    assert json.loads((tmp_path / 'logs/shared-service.json').read_text()) == record


def test_doctor_without_native_dependencies_runs_before_installation(tmp_path):
    result = manager.doctor(tmp_path, native=False)
    assert result['installation'] == 'not_installed'
    assert result['corel_registered'] is None
    assert result['changes_made'] is False


def test_demo_always_uses_a_new_directory(tmp_path, monkeypatch):
    paths = [manager.demo_destination(tmp_path) for _ in range(2)]
    assert paths[0] != paths[1]
    assert all(path.is_relative_to(tmp_path / 'output') for path in paths)


@pytest.mark.parametrize('wait,exit_code', [(False, 0), (True, 0), (True, 17)])
def test_optional_start_wait_records_real_exit_outside_startup_lock(tmp_path, monkeypatch, wait, exit_code):
    python = tmp_path / '.venv/Scripts/python.exe'
    python.parent.mkdir(parents=True)
    python.write_bytes(b'fixture')
    (tmp_path / 'logs').mkdir()
    events = []

    @contextmanager
    def lock(root):
        events.append('lock')
        try:
            yield
        finally:
            events.append('unlock')

    def process_wait():
        assert events[-1] == 'unlock', 'Do not hold the startup lock while the service runs'
        events.append('wait')
        return exit_code

    process = SimpleNamespace(pid=101, poll=lambda: None, wait=process_wait)
    monkeypatch.setattr(manager, 'require_windows', lambda: None)
    monkeypatch.setattr(manager, 'corel_registered', lambda p: True)
    monkeypatch.setattr(manager, 'port_free', lambda p: True)
    monkeypatch.setattr(manager, 'startup_lock', lock)
    monkeypatch.setattr(manager, 'urlopen', lambda *a, **k: nullcontext(SimpleNamespace(status=200)))
    monkeypatch.setattr(manager.subprocess, 'Popen', lambda *a, **k: process)
    monkeypatch.setattr(manager.subprocess, 'DETACHED_PROCESS', 8, raising=False)
    monkeypatch.setattr(manager.subprocess, 'CREATE_NEW_PROCESS_GROUP', 512, raising=False)
    if wait and exit_code:
        with pytest.raises(RuntimeError, match='17'):
            manager.start(tmp_path, port=19001, wait=wait)
    else:
        assert manager.start(tmp_path, port=19001, wait=wait)['pid'] == 101
    path = tmp_path / 'logs/shared-exit.json'
    assert path.exists() is wait
    if wait:
        evidence = json.loads(path.read_text())
        assert evidence['pid'] == 101 and evidence['exit_code'] == exit_code
        assert evidence['status'] == 'OBSERVED_OWNED_SERVICE_EXIT'
    assert ('wait' in events) is wait
