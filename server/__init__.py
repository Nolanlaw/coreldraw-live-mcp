"""Public API shared with the standalone core package."""

__all__ = [
    "CorelDrawConnection",
    "ConnectionConfig",
    "ConnectionStatus",
    "get_connection",
    "init_connection",
    "close_connection",
    "RetryConfig",
    "with_retry",
    "with_com_retry",
    "retry_com_call",
    "Unit",
    "ColorMode",
    "ExportFormat",
    "BooleanOp",
    "ToolResult",
    "ToolContext",
]


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from . import core
    value = getattr(core, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
