"""Placement, detachment and dispatch."""
from __future__ import annotations

import math
from .symbol_define import apply_define_symbol, preflight_define_symbol
from .symbol_library import _find_definition, read_symbol_state
from .symbol_models import _editable, _get_shape_id, _normalize_op, _optional, _resolve_geometry
from core.constants import cdr
from core.contract_base import Target
from core.coordinates import PageGeometry
from typing import Any


def preflight_create_symbol_instance(
    op: Any,
    doc: Any = None,
    geo: PageGeometry | None = None,
    layer: Any = None,
) -> dict[str, Any]:
    """Preflight checks for symbol.create_instance."""
    values = _normalize_op(op)
    defn_name = str(values.get('definition_name', '') or '').strip()
    if not defn_name:
        raise ValueError('INVALID_DEFINITION_NAME: definition_name must be non-empty')

    x_mm = float(values.get('x_mm', 0))
    y_mm = float(values.get('y_mm', 0))
    if not all(math.isfinite(v) for v in (x_mm, y_mm)):
        raise ValueError('NON_FINITE_COORDINATES: x_mm and y_mm must be finite')
    geometry=_resolve_geometry(doc,geo)
    if not math.isfinite(geometry.factor) or geometry.factor<=0:
        raise ValueError('INVALID_GEOMETRY: known positive native unit factor required')

    if doc is not None:
        target_defn = _find_definition(doc, defn_name)
        if target_defn is None:
            raise ValueError(f"DEFINITION_NOT_FOUND: Symbol definition '{defn_name}' not found in document")
        defn_name = str(target_defn.Name)
        if bool(_optional(target_defn, 'Linked', False)):
            raise ValueError(f"UNSUPPORTED_RESOURCE: Symbol definition '{defn_name}' is linked to an external library")
        if bool(_optional(target_defn, 'HasLinks', False)):
            raise ValueError(f"UNSUPPORTED_RESOURCE: Symbol definition '{defn_name}' has external links")
        if not hasattr(target_defn,'_oleobj_') and bool(_optional(target_defn, 'IsLinkBroken', False)):
            raise ValueError(f"BROKEN_RESOURCE: Symbol definition '{defn_name}' has broken links")

    if layer is not None and not bool(_optional(layer, 'Editable', True)):
        raise ValueError('LOCKED_LAYER: Target layer is not editable')
    if layer is not None and hasattr(layer,'_oleobj_') and doc is None:
        raise ValueError('INVALID_DOCUMENT: native symbol instantiation requires a bound document')

    return {
        'definition_name': defn_name,
        'x_mm': x_mm,
        'y_mm': y_mm,
        'name': str(values.get('name', '') or ''),
        'layer': str(values.get('layer', '') or ''),
        'op': 'symbol.create_instance',
    }


def _resolve_target_layer(doc: Any, layer: Any, layer_name: str) -> Any:
    if layer is not None:
        return layer
    if doc is not None:
        if layer_name:
            page = _optional(doc, 'ActivePage', None)
            layers = _optional(page, 'Layers', None) if page else _optional(doc, 'Layers', None)
            if layers is not None:
                count = int(_optional(layers, 'Count', 0))
                for i in range(1, count + 1):
                    l = layers.Item(i) if hasattr(layers, 'Item') else layers(i)
                    if str(_optional(l, 'Name', '')) == layer_name:
                        return l
                raise ValueError(f"LAYER_NOT_FOUND: Layer '{layer_name}' not found")
        active_layer = _optional(doc, 'ActiveLayer', None)
        if active_layer is not None:
            return active_layer
        page = _optional(doc, 'ActivePage', None)
        if page is not None and hasattr(page, 'ActiveLayer'):
            return page.ActiveLayer
    return None


def apply_create_symbol_instance(
    op: Any,
    doc: Any = None,
    geo: PageGeometry | None = None,
    layer: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Creates a new symbol instance on the target layer and positions it via geometry."""
    values = _normalize_op(op)
    pre = preflight_create_symbol_instance(values, doc=doc, geo=geo, layer=layer)
    defn_name = pre['definition_name']
    x_mm = pre['x_mm']
    y_mm = pre['y_mm']

    target_layer = _resolve_target_layer(doc, layer, pre['layer'])
    if target_layer is None:
        if doc is None and hasattr(layer, '_oleobj_'):
            raise ValueError('INVALID_DOCUMENT: native symbol instantiation requires document')
        raise ValueError('MISSING_LAYER: No target layer available for symbol instance')

    if not bool(_optional(target_layer, 'Editable', True)):
        raise ValueError('LOCKED_LAYER: Target layer is not editable')

    g = _resolve_geometry(doc, geo)
    left, top = g.point(x_mm, y_mm)

    lib = _optional(doc, 'SymbolLibrary', 0) if doc is not None else 0
    instance = target_layer.CreateSymbol(left, top, defn_name, lib)
    if instance is None:
        raise RuntimeError('SYMBOL_CREATE_FAILED: Layer.CreateSymbol returned None')

    # Place via geometry without changing ruler/reference settings
    shape_height = float(_optional(instance, 'SizeHeight', 0))
    bottom = top - shape_height
    if hasattr(instance, 'SetPositionEx'):
        instance.SetPositionEx(cdr('cdrBottomLeft'), left, bottom)
    elif hasattr(instance, 'SetPosition'):
        instance.SetPosition(left, bottom)
    else:
        if hasattr(instance, 'LeftX'):
            instance.LeftX = left
        if hasattr(instance, 'BottomY'):
            instance.BottomY = bottom
        if hasattr(instance, 'TopY'):
            instance.TopY = top

    if pre['name']:
        instance.Name = pre['name']

    inst_id = _get_shape_id(instance)
    state = read_symbol_state(instance)
    if state is None or not state.get('is_symbol'):
        raise RuntimeError('SYMBOL_CREATE_FAILED: readback failed on created instance')
    if state['definition_name'].strip().lower() != defn_name.strip().lower():
        raise RuntimeError('SYMBOL_CREATE_FAILED: created instance definition does not match requested name')

    return instance, {
        'op': 'symbol.create_instance',
        'shape_id': inst_id,
        'instance_id': inst_id,
        'name': str(_optional(instance, 'Name', '')),
        'definition_name': defn_name,
        'definition': state['definition'],
        'x_mm': x_mm,
        'y_mm': y_mm,
    }


def preflight_detach_symbol(shape: Any, op: Any = None, doc: Any = None) -> dict[str, Any]:
    """Preflight checks for symbol.detach."""
    if shape is None:
        raise ValueError('INVALID_SHAPE: Shape is None')
    sid = _editable(shape)

    kind = _optional(shape, 'Type', None)
    if kind is None or int(kind) != 23:
        raise ValueError(f'UNSUPPORTED_SHAPE: symbol.detach requires a symbol shape (Type 23), got Type {kind}')

    sym = _optional(shape, 'Symbol')
    if sym is None:
        raise RuntimeError(f'DETACH_FAILED: Shape {sid} missing Symbol interface')

    return {'shape_id': sid, 'op': 'symbol.detach'}


def apply_detach_symbol(shape: Any, op: Any = None, doc: Any = None) -> tuple[Any, dict[str, Any]]:
    """Reverts a symbol instance back to shapes and returns the detached shapes/range."""
    values = _normalize_op(op)
    preflight_detach_symbol(shape, values, doc=doc)
    original_id = _get_shape_id(shape)

    sym = _optional(shape, 'Symbol', None)
    if sym is None:
        raise RuntimeError('DETACH_FAILED: Shape missing Symbol interface')

    range_or_shapes = sym.RevertToShapes()
    if range_or_shapes is None:
        raise RuntimeError('DETACH_FAILED: RevertToShapes returned None')

    detached_ids: list[str] = []
    if hasattr(range_or_shapes, 'Count'):
        count = int(range_or_shapes.Count)
        for i in range(1, count + 1):
            s = range_or_shapes.Item(i) if hasattr(range_or_shapes, 'Item') else range_or_shapes(i)
            detached_ids.append(_get_shape_id(s))
    elif hasattr(range_or_shapes, '__iter__'):
        for s in range_or_shapes:
            detached_ids.append(_get_shape_id(s))
    else:
        detached_ids.append(_get_shape_id(range_or_shapes))

    return range_or_shapes, {
        'op': 'symbol.detach',
        'shape_id': original_id,
        'original_id': original_id,
        'detached_ids': detached_ids,
        'count': len(detached_ids),
    }


def preflight_symbol(
    shape: Any,
    op: Any,
    doc: Any = None,
    geo: PageGeometry | None = None,
    layer: Any = None,
) -> dict[str, Any]:
    """Unified preflight dispatcher for symbol operations."""
    values = _normalize_op(op)
    name = values.get('op')
    if name == 'symbol.define':
        return preflight_define_symbol(shape, values, doc=doc)
    if name == 'symbol.create_instance':
        return preflight_create_symbol_instance(values, doc=doc, geo=geo, layer=layer)
    if name == 'symbol.detach':
        return preflight_detach_symbol(shape, values, doc=doc)
    raise ValueError(f'UNKNOWN_OP: {name}')


def apply_symbol(
    shape: Any,
    op: Any,
    doc: Any = None,
    geo: PageGeometry | None = None,
    layer: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Unified apply dispatcher for symbol operations."""
    values = _normalize_op(op)
    name = values.get('op')
    if name == 'symbol.define':
        return apply_define_symbol(shape, values, doc=doc)
    if name == 'symbol.create_instance':
        return apply_create_symbol_instance(values, doc=doc, geo=geo, layer=layer)
    if name == 'symbol.detach':
        return apply_detach_symbol(shape, values, doc=doc)
    raise ValueError(f'UNKNOWN_OP: {name}')
