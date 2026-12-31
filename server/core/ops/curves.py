# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Curve creation and inspection with an optional caller-owned recovery reader."""
from contextlib import contextmanager
from contextvars import ContextVar

from core.geometry import native_curve as _native_curve
from core.ops import curve_native
from core.ops.curve_native import _curve_elements_readback, _curve_from_bulk, _curve_readback_reference

__all__ = (
    "_native_curve", "_curve_elements_readback", "_curve_from_bulk", "_curve_readback_reference",
    "_curve_readback", "_curve_signature", "curve_read_fallback",
)

_fallback = ContextVar("curve_read_fallback", default=None)


@contextmanager
def curve_read_fallback(is_hidden_layer, read_hidden_geometry):
    """Let a document owner supply recovery without a dependency on its lifecycle."""
    def reader_for(shape):
        return read_hidden_geometry if is_hidden_layer(shape) else None

    token = _fallback.set(reader_for)
    try:
        yield
    finally:
        _fallback.reset(token)


def _curve_readback(shape, geo, curve=None):
    return curve_native._read_detail(shape, geo, curve, _curve_readback_reference, _fallback.get())


def _curve_signature(shape, geo, curve=None):
    return curve_native._read_signature(shape, geo, curve, _curve_readback_reference, _fallback.get())
