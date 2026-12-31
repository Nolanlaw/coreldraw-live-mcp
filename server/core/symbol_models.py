"""Operation models, IDs and nested names."""
from __future__ import annotations

from core.contract_base import Model, Target
from core.coordinates import PageGeometry
from pydantic import Field
from typing import Any, Literal


class DefineSymbol(Target):
    """Converts a top-level shape or group into a document symbol definition."""
    op: Literal['symbol.define'] = 'symbol.define'
    definition_name: str = Field(min_length=1)
    description: str = ''
    name: str = ''


class CreateSymbolInstance(Model):
    """Creates a new instance of an existing symbol definition on a layer."""
    op: Literal['symbol.create_instance'] = 'symbol.create_instance'
    definition_name: str = Field(min_length=1)
    x_mm: float
    y_mm: float
    name: str = ''
    layer: str = ''


class DetachSymbol(Target):
    """Reverts a symbol instance back into ordinary editable shapes."""
    op: Literal['symbol.detach'] = 'symbol.detach'


# Aliases for integration convenience
SymbolDefine = DefineSymbol
SymbolCreateInstance = CreateSymbolInstance
SymbolDetach = DetachSymbol

SYMBOL_OPERATIONS = (DefineSymbol, CreateSymbolInstance, DetachSymbol)
SYMBOL_OP_NAMES = frozenset(model.model_fields['op'].default for model in SYMBOL_OPERATIONS)


def _normalize_op(op: Any) -> dict[str, Any]:
    if op is None:
        return {}
    if isinstance(op, dict):
        return dict(op)
    return op.model_dump(exclude_none=True)


def _optional(shape: Any, key: str, default=None) -> Any:
    try:
        return getattr(shape, key)
    except AttributeError:
        if hasattr(shape, '_oleobj_'):
            raise
        return default  # Pure fixtures can omit native interfaces.


def _get_shape_id(shape: Any) -> str:
    if shape is None:
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing shape')
    try:
        value = shape.StaticID
    except AttributeError:
        if hasattr(shape, '_oleobj_'):
            raise
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing StaticID')
    if value is None or not str(value).strip():
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing StaticID')
    return str(value)


def _editable(shape: Any) -> str:
    sid = _get_shape_id(shape)
    if bool(_optional(shape, 'Locked')):
        raise ValueError(f'LOCKED_SHAPE: Shape {sid} is locked')
    layer = _optional(shape, 'Layer')
    if layer is not None and not bool(layer.Editable):
        raise ValueError(f'LOCKED_LAYER: Shape {sid} layer is not editable')
    return sid


def _resolve_geometry(doc: Any = None, geo: PageGeometry | None = None) -> PageGeometry:
    if geo is not None:
        return geo
    if doc is not None:
        page = _optional(doc, 'ActivePage', None)
        if page is not None:
            return PageGeometry.read(doc, page)
    return PageGeometry(0.0, 0.0, 1.0)


def _extract_nested_names(defn: Any) -> list[str]:
    nested_col = _optional(defn, 'NestedSymbols', None)
    if nested_col is None:
        return []
    n_count = int(_optional(nested_col, 'Count', 0))
    names: list[str] = []
    for k in range(1, n_count + 1):
        n_item = nested_col.Item(k) if hasattr(nested_col, 'Item') else nested_col(k)
        names.append(str(n_item.Name))
    return names
