# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Single-threaded apartment, wait budgets and shutdown draining."""

import importlib
import logging
import math
import os
import queue
import sys
import threading
from typing import Any, Callable, Optional


class _LazyModule:
    """Keep the COM patch points available on hosts without pywin32."""

    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if attr == "client" and self._name == "win32com":
            return importlib.import_module("win32com.client")
        return getattr(importlib.import_module(self._name), attr)


pythoncom = _LazyModule("pythoncom")


def operation_timeout(value=None):
    """Bounded native wait budget. A timeout never cancels or replays a COM write."""
    candidate = os.environ.get("COREL_OPERATION_TIMEOUT_SECONDS", "900") if value is None else value
    message = "Operation timeout must be finite, positive and at most 1800 seconds"
    try:
        seconds = float(candidate)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(message) from None
    if isinstance(candidate, bool) or not math.isfinite(seconds) or not 0 < seconds <= 1800:
        raise ValueError(message)
    return seconds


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
        self._queue: queue.Queue[_COMTask | None] = queue.Queue(maxsize=256)
        self._ready = threading.Event()
        self._state_lock = threading.Lock()
        self._running = True
        self._failure = None
        self._finalizer = None

    def start_and_wait(self):
        self.start()
        if not self._ready.wait(10):
            self.shutdown(wait=False)
            raise RuntimeError("COM apartment startup timed out")
        if self._failure is not None:
            self.join()
            raise RuntimeError(f"COM apartment startup failed: {self._failure}") from self._failure

    def run(self) -> None:
        initialized = False
        try:
            if sys.platform == "win32":
                pythoncom.CoInitialize()
                initialized = True
            self._ready.set()
            while True:
                if initialized:
                    pythoncom.PumpWaitingMessages()
                try:
                    task = self._queue.get(timeout=0.05)
                except queue.Empty:
                    if not self._running:
                        break
                    continue
                if task is None:
                    break
                try:
                    task.result = task.func(*task.args, **task.kwargs)
                except Exception as exc:
                    task.error = exc
                finally:
                    task._done.set()
                    del task
        except BaseException as exc:
            self._failure = exc
        finally:
            with self._state_lock:
                self._running = False
                self._ready.set()
                while not self._queue.empty():
                    task = self._queue.get_nowait()
                    if task is not None:
                        task.error = RuntimeError(f"COM apartment stopped: {self._failure}")
                        task._done.set()
            try:
                if self._finalizer is not None:
                    self._finalizer()
            except Exception as exc:
                self._failure = exc
            finally:
                if initialized:
                    pythoncom.CoUninitialize()

    def call(self, func: Callable, *args, timeout: float = 60.0, **kwargs) -> Any:
        # Nested tools run inline, including during the drain of an accepted task.
        if threading.current_thread() is self:
            return func(*args, **kwargs)
        task = _COMTask(func, args, kwargs)
        with self._state_lock:
            if not self._running:
                raise RuntimeError("COM thread has been shut down")
            try:
                self._queue.put_nowait(task)
            except queue.Full:
                raise RuntimeError("STA_QUEUE_FULL: operation was not submitted") from None
        return task.wait(timeout)

    def shutdown(self, *, finalizer=None, wait=True) -> None:
        with self._state_lock:
            if self._running:
                self._finalizer = finalizer
                self._running = False
                try:
                    self._queue.put_nowait(None)
                except queue.Full:
                    pass  # the loop exits after draining all accepted tasks
        if wait and threading.current_thread() is not self and self.ident is not None:
            self.join(timeout=operation_timeout())
            if self.is_alive():
                raise RuntimeError("STA shutdown timed out while draining accepted tasks")
            if self._failure is not None:
                raise RuntimeError(f"STA shutdown failed: {self._failure}") from self._failure
