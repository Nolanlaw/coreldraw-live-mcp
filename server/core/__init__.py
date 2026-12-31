"""Resolve public types only when a caller needs them."""

from importlib import import_module


_EXPORTS = {
    "connection": ("CorelDrawConnection", "ConnectionConfig", "ConnectionStatus",
                   "get_connection", "init_connection", "close_connection"),
    "retry": ("RetryConfig", "with_retry", "with_com_retry", "retry_com_call"),
    "models": ("Unit", "ColorMode", "ExportFormat", "BooleanOp", "ToolResult", "ToolContext"),
}
_MODULES = {name: module for module, names in _EXPORTS.items() for name in names}
__all__ = list(_MODULES)


def __getattr__(name):
    module = _MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    package = __name__
    if package != "core":
        # The standalone launch layout also exposes this folder as "core".
        # Use its singleton when both package search paths point here.
        from importlib.util import find_spec
        spec = find_spec("core")
        if spec is not None and spec.origin == __file__:
            package = "core"
    value = getattr(import_module("." + module, package), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
