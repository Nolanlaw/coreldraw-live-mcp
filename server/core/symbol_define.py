"""Definition checks and mutation."""
from __future__ import annotations

from .symbol_library import _find_definition, read_symbol_state
from .symbol_models import _editable, _get_shape_id, _normalize_op, _optional
from typing import Any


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
    if text is not None and int(_optional(text, 'Type', 1)) in (1, 3):
        frame = _optional(text, 'Frame')
        linked = int(_optional(text, 'FramesInLink', 1)) > 1
        if frame is not None:
            linked |= _optional(frame, 'Next') is not None or _optional(frame, 'Previous') is not None
            if not hasattr(frame, '_oleobj_') and not hasattr(text, 'FramesInLink'):
                linked |= int(getattr(frame, 'FramesInLink', 1)) > 1
            if not hasattr(frame, '_oleobj_') and not hasattr(frame, 'Next') and not hasattr(frame, 'Previous'):
                # Legacy non-COM doubles expose only the old fixture attributes.
                linked |= any(getattr(frame, key, None) is not None
                              for key in ('NextLinkedFrame', 'PreviousLinkedFrame'))
        if linked:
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
