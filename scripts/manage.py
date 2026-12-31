"""Portable Windows entry points; installation never changes global client settings.

The existing hidden server, native CIM process identity and SQLite stop guard
are reused. This bootstrap needs only Python's standard library.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from urllib.request import urlopen
import uuid
import venv
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROGID = 'CorelDRAW.Application.21'


def require_windows():
    if sys.platform != 'win32':
        raise RuntimeError('The native bridge requires Windows x64 and an installed CorelDRAW.')


def python_path(root):
    return Path(root) / '.venv' / 'Scripts' / 'python.exe'


def client_config(port):
    if isinstance(port, bool) or not 1 <= int(port) <= 65535:
        raise ValueError('Port must be between 1 and 65535')
    url = f'http://127.0.0.1:{int(port)}/mcp'
    return {'codex_toml': '[mcp_servers.coreldraw_local]\nurl = ' + json.dumps(url) +
            '\nstartup_timeout_sec = 30\ntool_timeout_sec = 1830\n',
            'dsh_yaml': "- insert:\n    - id: mcp-coreldraw-local\n      name: '@deepseek-ai/dsh-mcp-client'\n      config:\n        serverName: coreldraw_local\n        transport: streamable-http\n        url: " + url + '\n        toolCallTimeoutMs: 1830000\n        failOnStartupError: false\n',
            'generic_http': {'name': 'coreldraw_local', 'transport': 'streamable-http', 'url': url}}


def corel_registered(progid):
    if sys.platform != 'win32':
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + '\\CLSID'):
            return True
    except FileNotFoundError:
        return False


def process_info(pid):
    """Read native process identity, as in the existing PowerShell stop entry."""
    require_windows()
    if int(pid) <= 0:
        return None
    command = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
               "$p=Get-CimInstance Win32_Process -Filter 'ProcessId = " + str(int(pid)) + "';"
               "if($p){@{pid=[int]$p.ProcessId;created=$p.CreationDate.ToUniversalTime().ToString('o');"
               "command=$p.CommandLine;parent=[int]$p.ParentProcessId}|ConvertTo-Json -Compress}")
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, encoding='utf-8', check=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return json.loads(result.stdout) if result.stdout.strip() else None


def owns_process(root, record, process):
    if not process or Path(record.get('root', '')).resolve() != Path(root).resolve():
        return False
    if int(record.get('pid', -1)) != process['pid']:
        return False
    try:
        created = datetime.fromisoformat(process['created'].replace('Z', '+00:00'))
        expected = datetime.fromisoformat(record['started'].replace('Z', '+00:00'))
    except (KeyError, ValueError):
        return False
    script = str((Path(root) / 'scripts/run_shared.py').resolve()).replace('\\', '/').casefold()
    command = str(process.get('command', '')).replace('\\', '/').casefold()
    return abs((created - expected).total_seconds()) < 5 and script in command


def port_free(port):
    try:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False


@contextmanager
def startup_lock(root):
    require_windows()
    import msvcrt
    path = Path(root) / 'logs/startup.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if stream.tell() == 0:
            stream.write(b'0'); stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('Another start/stop command is using this project. Try after it finishes.') from exc
        try:
            yield
        finally:
            stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def install(root, wheelhouse=None):
    require_windows()
    if sys.version_info[:2] != (3, 12) or struct.calcsize('P') != 8:
        raise RuntimeError('Install Python 3.12 x64 from https://www.python.org/downloads/windows/ and run Install.cmd again.')
    root = Path(root).resolve()
    environment = root / '.venv'
    if environment.exists() and not python_path(root).is_file():
        raise RuntimeError('An incomplete .venv exists. Keep any needed files and remove that task-local environment before reinstalling.')
    if not environment.exists():
        venv.EnvBuilder(with_pip=True).create(environment)
    check = subprocess.run([str(python_path(root)), '-c',
        'import sys,json,struct;print(json.dumps([sys.prefix,list(sys.version_info[:2]),struct.calcsize("P")]))'],
        capture_output=True, text=True, check=True)
    prefix, version, pointer_size = json.loads(check.stdout)
    if Path(prefix).resolve() != environment or version != [3, 12] or pointer_size != 8:
        raise RuntimeError('Existing .venv is not this project\'s Python 3.12 x64 environment; it was not modified.')
    lock = root / 'requirements-tested.lock'
    if not lock.exists():
        lock = root / 'requirements-local.lock'
    args = [str(python_path(root)), '-m', 'pip', '--disable-pip-version-check', 'install', '-r', str(lock)]
    if wheelhouse:
        args += ['--no-index', '--find-links', str(Path(wheelhouse).resolve())]
    else:
        args += ['--index-url', 'https://pypi.org/simple']
    subprocess.run(args, cwd=root, check=True)
    subprocess.run([str(python_path(root)), '-m', 'pip', 'check'], cwd=root, check=True)
    print('Installed. Next: Start.cmd, then Config.cmd. No global client profile was changed.')


def start(root, port=18765, progid=DEFAULT_PROGID, open_browser=False, wait=False):
    require_windows()
    root = Path(root).resolve()
    client_config(port)
    if not python_path(root).is_file():
        raise RuntimeError('Run Install.cmd first.')
    if not corel_registered(progid):
        raise RuntimeError(f'{progid} is not registered. Install CorelDRAW 2019 x64; other versions need their own validation.')
    saved = root / 'logs/shared-service.json'
    if saved.exists():
        record = json.loads(saved.read_text(encoding='utf-8-sig'))
        if owns_process(root, record, process_info(record['pid'])):
            if record.get('url') != f'http://127.0.0.1:{port}/mcp':
                raise RuntimeError('This project already owns a runtime on another port. Stop that runtime before changing ports.')
            try:
                with urlopen(record['url'].replace('/mcp', '/studio'), timeout=2) as response:
                    if response.status == 200:
                        print('This project is already ready: ' + record['url'])
                        return record
            except OSError:
                pass
            raise RuntimeError('The owned process is still starting or not responding. Inspect its logs; no duplicate was started.')
    if not port_free(port):
        raise RuntimeError(f'Port {port} is already in use by another runtime; it was not adopted or stopped.')
    with startup_lock(root):
        if not port_free(port):
            raise RuntimeError(f'Port {port} became busy; no new server was started.')
        logs = root / 'logs'
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'COREL_CORELDRAW_APP_NAME': progid,
               'COREL_LOGS_DIR': str(logs), 'COREL_OUTPUT_ROOT': str(root / 'output'),
               'COREL_JOURNAL': str(root / 'output/events.sqlite3'), 'COREL_TOOL_PROFILE': 'compact',
               'COREL_ATTACH_POLICY': 'attach_or_launch'}
        with (logs / 'shared-stdout.log').open('ab') as stdout, (logs / 'shared-stderr.log').open('ab') as stderr:
            process = subprocess.Popen([str(python_path(root)), '-X', 'utf8', '-X', 'faulthandler', str(root / 'scripts/run_shared.py'),
                '--transport', 'streamable-http', '--host', '127.0.0.1', '--port', str(port)],
                cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        record = {'pid': process.pid, 'root': str(root), 'started': datetime.now(timezone.utc).isoformat(),
                  'url': f'http://127.0.0.1:{port}/mcp', 'progid': progid, 'launcher_version': 1}
        (logs / 'shared-service.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f'Server exited ({process.returncode}). Read logs/shared-stderr.log; CorelDRAW was not closed.')
            try:
                with urlopen(f'http://127.0.0.1:{port}/studio', timeout=1) as response:
                    if response.status == 200:
                        print('Ready: ' + record['url'] + '\nWorkspace: ' + record['url'].replace('/mcp', '/studio'), flush=True)
                        if open_browser:
                            webbrowser.open(record['url'].replace('/mcp', '/studio'))
                        break
            except OSError:
                time.sleep(0.3)
        else:
            raise RuntimeError('Server has not become ready. Inspect logs before retrying; an existing process was not duplicated.')
    if wait:
        # Optional foreground diagnosis uses the original Popen handle. Release
        # the startup lock first so the normal guarded stop entry still works.
        code = process.wait()
        evidence = {**record, 'status': 'OBSERVED_OWNED_SERVICE_EXIT', 'exit_code': code,
                    'ended': datetime.now(timezone.utc).isoformat()}
        (logs / 'shared-exit.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
        if code:
            raise RuntimeError(f'Owned server exited ({code}); see logs/shared-exit.json and shared-stderr.log.')
    return record


def terminate_owned(root, record, process):
    """Stop only the verified server and its same-command Python redirector child."""
    require_windows()
    command = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
               "$p=Get-CimInstance Win32_Process -Filter 'ParentProcessId = " + str(record['pid']) + "';"
               "@($p|Select-Object ProcessId,CommandLine)|ConvertTo-Json -Compress")
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, encoding='utf-8', check=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    children = json.loads(result.stdout or '[]') or []
    if isinstance(children, dict):
        children = [children]
    script = str(Path(root) / 'scripts/run_shared.py').replace('\\', '/').casefold()
    for child in children:
        if script not in str(child['CommandLine']).replace('\\', '/').casefold():
            raise RuntimeError('Unexpected server child; no process was stopped.')
    if not owns_process(root, record, process_info(record['pid'])):
        raise RuntimeError('Server identity changed before stop; no process was stopped.')
    ids = [int(child['ProcessId']) for child in children] + [record['pid']]
    code = '$ErrorActionPreference="Stop";' + ''.join(f'Stop-Process -Id {pid} -ErrorAction SilentlyContinue;' for pid in ids)
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', code], check=True,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if process_info(record['pid']) is not None:
        raise RuntimeError('Server process still exists; inspect its state.')


def stop(root, check_only=False):
    require_windows()
    root = Path(root).resolve()
    path = root / 'logs/shared-service.json'
    if not path.exists():
        print('No owned server record.'); return
    record = json.loads(path.read_text(encoding='utf-8-sig'))
    process = process_info(record['pid'])
    if process is None:
        print('Owned server is already stopped.'); return
    if not owns_process(root, record, process):
        raise RuntimeError('PID/root/command identity mismatch; no process was stopped. For a legacy local runtime, use its original stop_shared.ps1.')
    database = root / 'output/events.sqlite3'
    db = sqlite3.connect(database, timeout=15) if database.exists() else None
    try:
        if db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT id,status FROM requests WHERE status IN ('queued','running','outcome_unknown','outcome_unknown_after_restart')").fetchall()
            if active:
                raise RuntimeError('Unfinished native request(s): ' + ', '.join(f'{key} ({status})' for key, status in active))
        if check_only:
            print('Owned runtime is idle and process identity matches.'); return
        terminate_owned(root, record, process)
        print('Owned MCP stopped. CorelDRAW and its documents remain open.')
    finally:
        if db:
            db.rollback(); db.close()


def doctor(root, native=True, progid=DEFAULT_PROGID):
    root = Path(root).resolve()
    result = {'platform': sys.platform, 'python': sys.version.split()[0], 'pointer_bits': struct.calcsize('P') * 8,
              'project': str(root), 'installation': 'present' if python_path(root).is_file() else 'not_installed',
              'progid': progid, 'corel_registered': corel_registered(progid) if native else None,
              'changes_made': False}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def demo_destination(root):
    return Path(root) / 'output' / ('demo-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['install', 'start', 'stop', 'doctor', 'config', 'open', 'demo'])
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--progid', default=DEFAULT_PROGID)
    parser.add_argument('--wheelhouse', type=Path)
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--no-native', action='store_true')
    parser.add_argument('--wait', action='store_true', help='For start: retain this invocation until its own service exits and record the real exit code')
    args = parser.parse_args(argv)
    try:
        if args.command == 'install': install(ROOT, args.wheelhouse)
        elif args.command == 'start': start(ROOT, args.port, args.progid, args.open, args.wait)
        elif args.command == 'stop': stop(ROOT, args.check)
        elif args.command == 'doctor': doctor(ROOT, not args.no_native, args.progid)
        elif args.command == 'config':
            data = client_config(args.port)
            print('Codex config.toml:\n' + data['codex_toml'] + '\nDSH cordis.patch.yml:\n' + data['dsh_yaml'])
            print('Merge only the named entry into the client settings. Existing providers and credentials stay in that client.')
        elif args.command == 'open': webbrowser.open(f'http://127.0.0.1:{args.port}/studio')
        else:
            destination = demo_destination(ROOT)
            (ROOT / 'logs').mkdir(exist_ok=True)
            subprocess.run([str(python_path(ROOT)), '-X', 'utf8', str(ROOT / 'scripts/draw_section_demo.py'),
                '--shared-url', f'http://127.0.0.1:{args.port}/mcp', '--output-dir', str(destination),
                '--evidence', str(ROOT / 'logs' / (destination.name + '.json'))], cwd=ROOT, check=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
