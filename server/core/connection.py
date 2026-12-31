# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Public connection API and the process-wide writer singleton."""

import sys
import threading
import types

from . import connection_host, connection_sta
from .connection_host import (
    ConnectionConfig, ConnectionStatus, CorelDrawConnection, _COREL_TYPELIB_PREFIX,
    _heal_corrupt_gen_py_cache, _instance_generations, _is_corrupt_gen_py_error,
    load_from_application, win32com, Path, dataclass, importlib, itertools, logging,
    os, shutil, time, weakref,
)
from .connection_sta import (
    Any, Callable, Optional, _COMTask, _COMThread, math, operation_timeout,
    pythoncom, queue,
)


_connection: Optional[CorelDrawConnection] = None
_connection_lock = threading.Lock()


def get_connection() -> CorelDrawConnection:
    global _connection
    # close_connection waits for the STA to drain. A callback already on the
    # owning STA must still be able to fetch its own connection during drain.
    current = _connection
    if current is not None and threading.current_thread() is getattr(current, "_com_thread", None):
        return current
    with _connection_lock:
        if _connection is None:
            _connection = CorelDrawConnection()
        return _connection


def init_connection(config: Optional[ConnectionConfig] = None) -> bool:
    global _connection
    with _connection_lock:
        if _connection is None:
            _connection = CorelDrawConnection(config)
        elif config is not None:
            _connection.config = config
        return _connection.connect()


def close_connection() -> None:
    global _connection
    with _connection_lock:
        if _connection is not None:
            _connection.disconnect()
            _connection = None


_parts = (connection_host, connection_sta,)
_owners = {
    name: tuple(part for part in _parts if name in vars(part))
    for name in tuple(globals()) if not name.startswith("__")
}


class _FacadeModule(types.ModuleType):
    """Forward compatibility patches to each module that uses the binding."""

    def __setattr__(self, name, value):
        for part in _owners.get(name, ()):
            setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        for part in _owners.get(name, ()):
            if name in vars(part):
                delattr(part, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _FacadeModule
