# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Attach to a CorelDRAW instance and track exclusive writer ownership."""

import importlib
import itertools
import logging
import os
import shutil
import sys
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .connection_sta import _COMThread, _LazyModule
from .constants import load_from_application

win32com = _LazyModule("win32com")


@dataclass
class ConnectionConfig:
    max_retries: int = 3
    retry_delay: float = 1.0
    app_name: str = os.environ.get("COREL_CORELDRAW_APP_NAME", "CorelDRAW.Application")
    visible: bool = True
    reconnect_on_failure: bool = False
    # existing_only is the safe default for live editing.  It prevents a
    # temporary ROT/COM lookup failure from silently launching a second copy of
    # CorelDRAW.  Use attach_or_launch only for unattended generation workers.
    attach_policy: str = os.environ.get("COREL_ATTACH_POLICY", "existing_only")


@dataclass
class ConnectionStatus:
    connected: bool = False
    app_running: bool = False
    version: Optional[str] = None
    last_error: Optional[str] = None
    instance_id: Optional[str] = None


_COREL_TYPELIB_PREFIX = "95E23C91-BC5A-49F3-8CD1-1FC515597048"


def _is_corrupt_gen_py_error(exc: Exception) -> bool:
    """Return True when pywin32 raised an AttributeError from a broken gen_py cache."""
    if not isinstance(exc, AttributeError):
        return False
    msg = str(exc)
    return any(marker in msg for marker in ("CLSIDToClassMap", "CLSIDToPackageMap", "win32com.gen_py"))


def _heal_corrupt_gen_py_cache() -> list[str]:
    """Clear broken pywin32 gen_py modules and corrupt temp cache directories."""
    removed: list[str] = []
    for mod_name in list(sys.modules):
        if mod_name == "win32com.gen_py" or mod_name.startswith("win32com.gen_py."):
            sys.modules.pop(mod_name, None)
    try:
        gen_path_str = win32com.client.gencache.GetGeneratePath()
    except Exception:
        gen_path_str = ""
    if gen_path_str:
        gen_dir = Path(gen_path_str)
        if gen_dir.is_dir():
            for entry in list(gen_dir.iterdir()):
                if entry.is_dir():
                    missing_init = not (entry / "__init__.py").is_file()
                    is_corel = entry.name.upper().startswith(_COREL_TYPELIB_PREFIX)
                    if missing_init or is_corel:
                        shutil.rmtree(entry, ignore_errors=True)
                        removed.append(str(entry))
            dicts_dat = gen_dir / "dicts.dat"
            if dicts_dat.is_file():
                try:
                    dicts_dat.unlink()
                    removed.append(str(dicts_dat))
                except Exception:
                    pass
    try:
        importlib.reload(win32com.client.gencache)
    except Exception:
        pass
    return removed


_instance_generations = itertools.count(1)


class CorelDrawConnection:
    def __init__(self, config: Optional[ConnectionConfig] = None):
        self.config = config or ConnectionConfig()
        self._app = None
        self._writer_mutex = None
        self._writer_identity = None
        self._session_managers = weakref.WeakSet()
        self.instance_generation = 0
        self.host_pid = None
        self.native_style_reader = None
        self.native_style_reader_status = {"status": "not_connected"}
        self._status = ConnectionStatus()
        self._com_thread = _COMThread()
        self._com_thread.start_and_wait()

    @property
    def app(self):
        return self._app

    @property
    def status(self) -> ConnectionStatus:
        return self._status

    def connect(self) -> bool:
        if sys.platform != "win32":
            self._status.last_error = "Platform not supported"
            return False

        def _do_connect():
            try:
                app = win32com.client.GetActiveObject(self.config.app_name)
            except Exception as active_error:
                try:
                    from .native_style_reader import get_native_application
                    app = get_native_application(self.config.app_name)
                except Exception as native_error:
                    if self.config.attach_policy == "existing_only":
                        raise RuntimeError(
                            "Could not attach to existing CorelDRAW. Active-object lookup: "
                            f"{active_error}; native host lookup: {native_error}. "
                            "Start CorelDRAW with the native attachment addon, or explicitly "
                            "set COREL_ATTACH_POLICY=attach_or_launch."
                        ) from native_error
                    app = win32com.client.Dispatch(self.config.app_name)
                    app.Visible = self.config.visible
            # Generate the installed interface signatures. Optional COM struct
            # parameters cannot safely be marshalled as arbitrary Python None.
            try:
                app = win32com.client.gencache.EnsureDispatch(app)
            except Exception as gen_exc:
                if not _is_corrupt_gen_py_error(gen_exc):
                    raise
                removed = _heal_corrupt_gen_py_cache()
                logging.getLogger(__name__).warning(
                    "Healed corrupt pywin32 gen_py cache (%s) and retrying EnsureDispatch once",
                    removed,
                )
                app = win32com.client.gencache.EnsureDispatch(app)
            self._bind_instance(app)

        try:
            self._com_thread.call(_do_connect)
            return True
        except Exception as exc:
            self._status = ConnectionStatus(last_error=str(exc))
            return False

    @staticmethod
    def _host(app):
        import win32process
        handle = int(app.AppWindow.Handle)
        _, pid = win32process.GetWindowThreadProcessId(handle)
        if not handle or not pid:
            raise RuntimeError("CorelDRAW window identity could not be verified")
        return int(pid), handle

    @staticmethod
    def _release_mutex(mutex):
        import win32event
        try:
            win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()

    def track_sessions(self, manager):
        self._session_managers.add(manager)

    def _invalidate_sessions(self):
        for manager in list(getattr(self, "_session_managers", ())):
            manager.invalidate_host()

    def _bind_instance(self, app):
        """Run on the STA. Verify the new owner before retiring the old one."""
        import win32event
        from .native_style_reader import bind_native_reader

        pid, handle = self._host(app)
        old = self._writer_mutex
        if old is not None and self._writer_identity[:2] == (pid, handle) and (
                self._app is app or (hasattr(app, "_oleobj_") and app._oleobj_ == self._app._oleobj_)):
            self._status = ConnectionStatus(True, True, app.Version, instance_id=f"pid:{pid}/hwnd:{handle}")
            return
        mutex = win32event.CreateMutex(None, False, f"Local\\CorelAgentWriter-{pid}")
        try:
            status = win32event.WaitForSingleObject(mutex, 0)
            if status not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
                raise RuntimeError("Another AI app or chat already controls this CorelDRAW window. Close that one first, "
                                   "or let them share one service (docs/INTEGRATION.md)")
        except BaseException:
            mutex.Close()
            raise
        try:
            version = app.Version
            load_from_application(app)
            reader, reader_status = bind_native_reader(app)
            if self._host(app) != (pid, handle):
                raise RuntimeError("CorelDRAW instance changed during attachment")
        except BaseException:
            self._release_mutex(mutex)
            raise
        self.instance_generation = next(_instance_generations)
        self.host_pid = pid
        self._writer_identity = (pid, handle, self.instance_generation)
        self._writer_mutex = mutex
        self._app = app
        self.native_style_reader, self.native_style_reader_status = reader, reader_status
        self._status = ConnectionStatus(True, True, version, instance_id=f"pid:{pid}/hwnd:{handle}")
        if old is not None:
            self._invalidate_sessions()
            self._release_mutex(old)

    def _ensure_connected(self):
        if not self._status.connected or self._app is None or self._writer_mutex is None:
            raise RuntimeError(self._status.last_error or "CorelDRAW writer is not connected")
        if self._host(self._app) != self._writer_identity[:2]:
            self._bind_instance(self._app)

    def verify_instance(self):
        self._com_thread.call(self._ensure_connected)

    def disconnect(self) -> None:
        # Drain accepted calls, release the writer and COM references on the STA,
        # and join only after CoUninitialize. Never quit the user's application.
        def release():
            self._invalidate_sessions()
            self.native_style_reader = None
            self.native_style_reader_status = {"status": "not_connected"}
            self._app = None
            self._status = ConnectionStatus()
            self.host_pid = None
            self._writer_identity = None
            if self._writer_mutex is not None:
                mutex, self._writer_mutex = self._writer_mutex, None
                self._release_mutex(mutex)
        self._com_thread.shutdown(finalizer=release)

    def close(self):
        self.disconnect()

    def reconnect(self) -> bool:
        self.disconnect()
        self._com_thread = _COMThread()
        self._com_thread.start_and_wait()
        time.sleep(self.config.retry_delay)
        return self.connect()

    def is_alive(self) -> bool:
        if self._app is None or not self._status.connected:
            return False

        def probe():
            self._ensure_connected()
            return self._app.Version, self._app.Documents.Count

        try:
            self._com_thread.call(probe, timeout=5.0)
            return True
        except Exception:
            return False

    def safe_call(
        self,
        func,
        *args,
        timeout: float = 60.0,
        idempotent: bool = False,
        **kwargs,
    ):
        def checked_call():
            if getattr(self, "_app", None) is not None:
                self._ensure_connected()
            return func(*args, **kwargs)

        last_error = None
        attempts = self.config.max_retries if idempotent else 1
        for attempt in range(attempts):
            try:
                result = self._com_thread.call(checked_call, timeout=timeout)
                return {"success": True, "result": result}
            except Exception as e:
                last_error = str(e)
                # A timed-out task may still commit later, so it must never be
                # replayed—even when the caller marked it idempotent.
                if isinstance(e, TimeoutError):
                    break
                if attempt < attempts - 1 and self.config.reconnect_on_failure:
                    if not self.reconnect():
                        break
        return {"success": False, "result": None, "error": last_error or "Unknown error"}
