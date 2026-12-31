"""Instance state, library and definitions."""
from __future__ import annotations

from .symbol_models import _extract_nested_names, _get_shape_id, _optional
from typing import Any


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
