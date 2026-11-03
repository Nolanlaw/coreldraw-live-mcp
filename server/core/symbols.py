"""Native v21 CorelDRAW Symbol adapter: definitions, instances, and detaching.

Follows CorelDRAW 2019 x64 Type Library (VGCoreAuto.tlb) conventions:
- Symbol shape type is 23 (cdrSymbolShape).
- Symbol definitions reside in doc.SymbolLibrary.Symbols and have NO StaticID.
- SymbolDefinitions populated _NewEnum throws on v21; enumeration uses Count/Item (1-based).
- Symbol instances are shapes with StaticID, positioned via PageGeometry top-left mm.
- Detaching via shape.Symbol.RevertToShapes() returns an IVGShapeRange with new StaticIDs.
"""
from __future__ import annotations

import math
from typing import Any, Literal
from pydantic import Field

from core.contract_base import Model, Target
from core.coordinates import PageGeometry
from core.constants import cdr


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


def read_symbol_state(shape: Any) -> dict[str, Any] | None:
    """Reads symbol instance state.

    Returns None for ordinary shapes without querying shape.Symbol.
    For Type 23 shapes, queries shape.Symbol.Definition and returns verified
    definition metadata and instance shape ID. Never invents definition StaticID.
    """
    if shape is None:
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing shape')
    sid = _get_shape_id(shape)
    try:
        kind = getattr(shape, 'Type')
    except AttributeError:
        if hasattr(shape, '_oleobj_'):
            raise
        kind = None
    if kind is None or int(kind) != 23:
        return None

    # For Type 23 symbol instances:
    sym = _optional(shape, 'Symbol')
    if sym is None:
        raise RuntimeError(f'SYMBOL_READBACK_FAILED: shape {sid} has Type 23 but missing Symbol interface')
    defn = _optional(sym, 'Definition', None)
    if defn is None:
        if hasattr(sym, '_oleobj_'):
            defn = sym.Definition  # Force COM error propagation if present
        raise RuntimeError(f'SYMBOL_READBACK_FAILED: shape {sid} Symbol missing Definition')

    defn_name = str(defn.Name)
    description = str(_optional(defn, 'Description', '') or '')
    linked = bool(_optional(defn, 'Linked', False))
    nested = bool(_optional(defn, 'Nested', False))
    has_links = bool(_optional(defn, 'HasLinks', False))
    editable = bool(_optional(defn, 'Editable', True))
    instance_count = int(_optional(defn, 'InstanceCount', 0))
    defn_type = int(_optional(defn, 'Type', 1))

    if linked or has_links:
        link_library_path = str(_optional(defn, 'LinkLibraryPath', '') or '')
        is_link_broken = bool(_optional(defn, 'IsLinkBroken', False))
        is_link_updated = bool(_optional(defn, 'IsLinkUpdated', False))
    else:
        link_library_path = None
        is_link_broken = None
        is_link_updated = None

    nested_symbols = _extract_nested_names(defn) if nested else []

    shape_name = str(_optional(shape, 'Name', ''))
    return {
        'shape_id': sid,
        'is_symbol': True,
        'type': 23,
        'name': shape_name,
        'symbol_name': defn_name,
        'definition_name': defn_name,
        'description': description,
        'linked': linked,
        'instance_count': instance_count,
        'definition': {
            'name': defn_name,
            'description': description,
            'linked': linked,
            'nested': nested,
            'has_links': has_links,
            'editable': editable,
            'instance_count': instance_count,
            'type': defn_type,
            'link_library_path': link_library_path,
            'is_link_broken': is_link_broken,
            'is_link_updated': is_link_updated,
            'nested_symbols': nested_symbols,
            'definition_shapes': None,
            'definition_geometry': 'NOT_EXPOSED_BY_TLB',
        },
    }


def read_symbol_library(doc: Any, *, include_geometry=False,style_names=None) -> list[dict[str, Any]]:
    """Reads document symbol library definitions using 1-based Count/Item.

    Iterators are avoided because SymbolDefinitions _NewEnum throws on v21.
    Enforces unique definition names, verifies instance count and IDs,
    and includes unused definitions. External link fields are populated only
    for applicable linked definitions.
    """
    if doc is None:
        raise ValueError('INVALID_DOCUMENT: doc is None')
    lib = _optional(doc, 'SymbolLibrary', None)
    if lib is None:
        if hasattr(doc, '_oleobj_'):
            lib = doc.SymbolLibrary
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing doc.SymbolLibrary')
    symbols_col = _optional(lib, 'Symbols', None)
    if symbols_col is None:
        if hasattr(lib, '_oleobj_'):
            symbols_col = lib.Symbols
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing SymbolLibrary.Symbols')

    try:
        count = int(symbols_col.Count)
    except AttributeError:
        if hasattr(symbols_col, '_oleobj_'):
            raise
        raise RuntimeError('SYMBOL_READBACK_FAILED: missing Symbols.Count')
    if count < 0:
        raise RuntimeError('SYMBOL_READBACK_FAILED: invalid symbol definition count')

    seen_names: set[str] = set()
    definitions: list[dict[str, Any]] = []
    for i in range(1, count + 1):
        defn = symbols_col.Item(i) if hasattr(symbols_col, 'Item') else symbols_col(i)
        name = str(defn.Name)
        name_key = name.strip().lower()
        if name_key in seen_names:
            raise RuntimeError(f"SYMBOL_READBACK_FAILED: duplicate definition name '{name}' in symbol library")
        seen_names.add(name_key)

        description = str(_optional(defn, 'Description', '') or '')
        linked = bool(_optional(defn, 'Linked', False))
        nested = bool(_optional(defn, 'Nested', False))
        has_links = bool(_optional(defn, 'HasLinks', False))
        editable = bool(_optional(defn, 'Editable', True))
        instance_count = int(_optional(defn, 'InstanceCount', 0))
        defn_type = int(_optional(defn, 'Type', 1))

        # Instance IDs from definition.Instances
        instance_ids: list[str] = []
        instances_col = _optional(defn, 'Instances', None)
        if instances_col is not None:
            inst_count = int(_optional(instances_col, 'Count', 0))
            if inst_count != instance_count:
                raise RuntimeError(
                    f"SYMBOL_READBACK_FAILED: definition '{name}' InstanceCount {instance_count} "
                    f"does not match instances collection count {inst_count}"
                )
            seen_inst_ids: set[str] = set()
            for j in range(1, inst_count + 1):
                inst_shape = instances_col.Item(j) if hasattr(instances_col, 'Item') else instances_col(j)
                inst_sid = _get_shape_id(inst_shape)
                if inst_sid in seen_inst_ids:
                    raise RuntimeError(
                        f"SYMBOL_READBACK_FAILED: definition '{name}' has duplicate instance StaticID '{inst_sid}'"
                    )
                seen_inst_ids.add(inst_sid)
                instance_ids.append(inst_sid)

        nested_symbols = _extract_nested_names(defn) if nested else []

        if linked or has_links:
            link_library_path = str(_optional(defn, 'LinkLibraryPath', '') or '')
            is_link_broken = bool(_optional(defn, 'IsLinkBroken', False))
            is_link_updated = bool(_optional(defn, 'IsLinkUpdated', False))
        else:
            link_library_path = None
            is_link_broken = None
            is_link_updated = None

        definitions.append({
            'name': name,
            'description': description,
            'linked': linked,
            'nested': nested,
            'has_links': has_links,
            'editable': editable,
            'instance_count': instance_count,
            'type': defn_type,
            'instances': instance_ids,
            'instance_ids': instance_ids,
            'nested_symbols': nested_symbols,
            'link_library_path': link_library_path,
            'is_link_broken': is_link_broken,
            'is_link_updated': is_link_updated,
            'definition_shapes': None,
            'definition_geometry': 'NOT_EXPOSED_BY_TLB',
        })

    if include_geometry:
        from core.symbol_readback import add_definition_geometry
        return add_definition_geometry(doc, definitions,**({'style_names':style_names} if style_names is not None else {}))
    return definitions


def _find_definition(doc: Any, defn_name: str) -> Any | None:
    if doc is None:
        return None
    lib = _optional(doc, 'SymbolLibrary', None)
    if lib is None:
        return None
    symbols_col = _optional(lib, 'Symbols', None)
    if symbols_col is None:
        return None
    count = int(_optional(symbols_col, 'Count', 0))
    target_key = defn_name.strip().lower()
    for i in range(1, count + 1):
        d = symbols_col.Item(i) if hasattr(symbols_col, 'Item') else symbols_col(i)
        if str(d.Name).strip().lower() == target_key:
            return d
    return None


def preflight_define_symbol(shape: Any, op: Any = None, doc: Any = None) -> dict[str, Any]:
    """Preflight checks for symbol.define."""
    if shape is None:
        raise ValueError('INVALID_SHAPE: Shape is None')
    sid = _editable(shape)

    kind = _optional(shape, 'Type', None)
    if kind is not None and int(kind) == 23:
        raise ValueError('UNSUPPORTED_SOURCE: Shape is already a symbol')
    if _optional(shape, 'ParentGroup') is not None:
        raise ValueError('UNSUPPORTED_SOURCE: Source shape is inside a group')

    effects = _optional(shape, 'Effects')
    if effects is not None and int(_optional(effects, 'Count', 0)) > 0:
        raise ValueError('UNSUPPORTED_SOURCE: Source shape has unsupported effects')

    if _optional(shape, 'CloneLink') is not None:
        raise ValueError('INVALID_SOURCE: Source has clone links')
    clones = _optional(shape, 'Clones')
    if clones is not None and int(_optional(clones, 'Count', 0)) > 0:
        raise ValueError('INVALID_SOURCE: Source is a clone master with active clone links')

    if kind is not None and int(kind)==14:
        raise ValueError('UNSUPPORTED_SOURCE: Source shape is a dimension')
    if kind is not None and int(kind) not in {1,2,3,4,5,6,7}:
        raise ValueError('UNSUPPORTED_SOURCE: unmodeled native source type')

    text = _optional(shape, 'Text') if kind is not None and int(kind)==6 else None
    if text is not None and int(_optional(text, 'Type', 1)) == 1:
        frame = _optional(text, 'Frame')
        if frame is not None and (
            _optional(frame, 'NextLinkedFrame') is not None
            or _optional(frame, 'PreviousLinkedFrame') is not None
        ):
            raise ValueError('UNSUPPORTED_SOURCE: Source shape has linked text frames')

    values = _normalize_op(op)
    defn_name = str(values.get('definition_name', '') or '').strip()
    if not defn_name:
        raise ValueError('INVALID_DEFINITION_NAME: definition_name must be non-empty')

    if doc is not None:
        existing = _find_definition(doc, defn_name)
        if existing is not None:
            raise ValueError(f"DUPLICATE_DEFINITION_NAME: Symbol definition '{defn_name}' already exists in document")

    description = str(values.get('description', '') or '')
    return {
        'source_id': sid,
        'definition_name': defn_name,
        'description': description,
        'op': 'symbol.define',
    }


def apply_define_symbol(shape: Any, op: Any = None, doc: Any = None) -> tuple[Any, dict[str, Any]]:
    """Converts shape to a symbol definition and returns the replacement instance."""
    values = _normalize_op(op)
    pre = preflight_define_symbol(shape, values, doc=doc)
    source_id = pre['source_id']
    defn_name = pre['definition_name']
    description = pre['description']

    new_instance = shape.ConvertToSymbol(defn_name)
    if new_instance is None:
        raise RuntimeError('SYMBOL_DEFINE_FAILED: ConvertToSymbol returned None')

    instance_id = _get_shape_id(new_instance)
    sym = _optional(new_instance, 'Symbol', None)
    if sym is None:
        raise RuntimeError('SYMBOL_DEFINE_FAILED: converted shape missing Symbol property')
    defn = _optional(sym, 'Definition', None)
    if defn is None:
        raise RuntimeError('SYMBOL_DEFINE_FAILED: Symbol missing Definition')

    if description:
        try:
            defn.Description = description
        except Exception:
            if hasattr(defn, '_oleobj_'):
                raise

    if values.get('name'):
        new_instance.Name = values['name']

    state = read_symbol_state(new_instance)
    if state is None or not state.get('is_symbol'):
        raise RuntimeError('SYMBOL_DEFINE_FAILED: readback failed on converted instance')

    defn_meta = state['definition']
    return new_instance, {
        'op': 'symbol.define',
        'source_id': source_id,
        'shape_id': instance_id,
        'instance_id': instance_id,
        'definition_name': defn_name,
        'description': str(_optional(defn, 'Description', '') or ''),
        'instance_count': defn_meta['instance_count'],
        'definition': defn_meta,
        'replaced_shape': source_id != instance_id,
    }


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
