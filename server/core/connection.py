# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
import os
import sys
import queue
import threading
import time
import logging
import math
from typing import Optional, Callable, Any
from dataclasses import dataclass
from core.constants import load_from_application


def operation_timeout(value=None):
    """Bounded native wait budget; timeout never cancels or replays a COM write."""
    candidate=os.environ.get('COREL_OPERATION_TIMEOUT_SECONDS','900') if value is None else value
    try:seconds=float(candidate)
    except (TypeError,ValueError):
        raise ValueError('Operation timeout must be finite, positive and at most 1800 seconds') from None
    if isinstance(candidate,bool) or not math.isfinite(seconds) or not 0<seconds<=1800:
        raise ValueError('Operation timeout must be finite, positive and at most 1800 seconds')
    return seconds

if sys.platform == "win32":
    import win32com.client
    import pythoncom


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


class _COMTask:
    __slots__ = ("func", "args", "kwargs", "result", "error", "_done")

    def __init__(self, func: Callable, args: tuple, kwargs: dict):
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self.result: Any = None
        self.error: Optional[Exception] = None
        self._done = threading.Event()

    def wait(self, timeout: float) -> Any:
        if not self._done.wait(timeout=timeout):
            logging.getLogger(__name__).warning(
                "COM call timed out after %.1fs; the STA task may still be finishing",
                timeout,
            )
            raise TimeoutError(f"COM call timed out after {timeout}s")
        if self.error is not None:
            raise self.error
        return self.result


class _COMThread(threading.Thread):
    """Dedicated STA thread that owns all CorelDRAW COM objects.

    FastMCP HTTP mode dispatches sync tool functions via run_in_executor to a
    thread pool. COM STA objects cannot be called across thread boundaries
    (RPC_E_WRONG_THREAD). This thread serialises every COM operation so the
    calling thread's apartment never matters.
    """

    def __init__(self):
        super().__init__(daemon=True, name="COM-STA-Thread")
        self._queue: "queue.Queue[Optional[_COMTask]]" = queue.Queue()
        self._ready = threading.Event()
        self._running = True

    def run(self) -> None:
        if sys.platform == "win32":
            pythoncom.CoInitialize()
        self._ready.set()
        try:
            while True:
                if sys.platform == "win32":
                    pythoncom.PumpWaitingMessages()
                try:
                    task = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                if task is None:
                    break
                try:
                    task.result = task.func(*task.args, **task.kwargs)
                except Exception as exc:
                    task.error = exc
                finally:
                    task._done.set()
                    if sys.platform == "win32":
                        pythoncom.PumpWaitingMessages()
        finally:
            if sys.platform == "win32":
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def call(self, func: Callable, *args, timeout: float = 60.0, **kwargs) -> Any:
        if not self._running:
            raise RuntimeError("COM thread has been shut down")
        # Public tools may be composed into a higher-level transaction.  When
        # that transaction is already running on this STA, queueing and waiting
        # on the same thread would deadlock.  Execute re-entrant calls directly.
        if threading.current_thread() is self:
            return func(*args, **kwargs)
        task = _COMTask(func, args, kwargs)
        self._queue.put(task)
        return task.wait(timeout)

    def shutdown(self) -> None:
        self._running = False
        self._queue.put(None)


class CorelDrawConnection:
    def __init__(self, config: Optional[ConnectionConfig] = None):
        self.config = config or ConnectionConfig()
        self._app = None
        self._writer_mutex = None
        self.native_style_reader = None
        self.native_style_reader_status = {"status": "not_connected"}
        self._status = ConnectionStatus()
        self._com_thread = _COMThread()
        self._com_thread.start()
        self._com_thread._ready.wait()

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
                    from core.native_style_reader import get_native_application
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
            app = win32com.client.gencache.EnsureDispatch(app)
            load_from_application(app)
            import win32event
            import win32process
            handle = int(app.AppWindow.Handle)
            _, pid = win32process.GetWindowThreadProcessId(handle)
            if self._writer_mutex is None:
                mutex = win32event.CreateMutex(None, False, f"Local\\CorelAgentWriter-{pid}")
                status = win32event.WaitForSingleObject(mutex, 0)
                if status not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
                    mutex.Close()
                    raise RuntimeError("Another bridge already owns this CorelDRAW writer queue")
                self._writer_mutex = mutex
            from core.native_style_reader import bind_native_reader
            self.native_style_reader, self.native_style_reader_status = bind_native_reader(app)
            return app, f"pid:{pid}/hwnd:{handle}"

        try:
            self._app, instance_id = self._com_thread.call(_do_connect)
            version = self._com_thread.call(lambda: self._app.Version)
            self._status = ConnectionStatus(connected=True, app_running=True, version=version, instance_id=instance_id)
            return True
        except Exception as e:
            self._status = ConnectionStatus(connected=False, app_running=False, last_error=str(e))
            return False

    def disconnect(self) -> None:
        # Release COM reference without calling Quit() — user owns CorelDRAW lifecycle.
        def _release():
            self.native_style_reader = None
            self.native_style_reader_status = {"status": "not_connected"}
            self._app = None
            if self._writer_mutex is not None:
                import win32event
                win32event.ReleaseMutex(self._writer_mutex)
                self._writer_mutex.Close()
                self._writer_mutex = None
        self._com_thread.call(_release)
        self._status = ConnectionStatus()
        self._com_thread.shutdown()

    def reconnect(self) -> bool:
        self.disconnect()
        # Replace the COM thread so the new connection gets a fresh STA.
        self._com_thread = _COMThread()
        self._com_thread.start()
        self._com_thread._ready.wait()
        time.sleep(self.config.retry_delay)
        return self.connect()

    def is_alive(self) -> bool:
        if not self._app or not self._status.connected:
            return False
        try:
            # ActiveDocument raises in the perfectly healthy zero-document
            # state. Version and Documents.Count are safe health probes.
            self._com_thread.call(
                lambda: (self._app.Version, self._app.Documents.Count),
                timeout=5.0,
            )
            return True
        except Exception:
            return False

    def safe_call(
        self,
        func,
        *args,
        timeout: float = 60.0,
        idempotent: bool = True,
        **kwargs,
    ):
        last_error = None
        attempts = self.config.max_retries if idempotent else 1
        for attempt in range(attempts):
            try:
                result = self._com_thread.call(func, *args, timeout=timeout, **kwargs)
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


_connection: Optional[CorelDrawConnection] = None


def get_connection() -> CorelDrawConnection:
    global _connection
    if _connection is None:
        _connection = CorelDrawConnection()
    return _connection


def init_connection(config: Optional[ConnectionConfig] = None) -> bool:
    global _connection
    _connection = CorelDrawConnection(config)
    return _connection.connect()


def close_connection() -> None:
    global _connection
    if _connection:
        _connection.disconnect()
        _connection = None
