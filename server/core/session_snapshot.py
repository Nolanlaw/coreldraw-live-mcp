# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Session metadata and complete semantic snapshots for native verification."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from typing import Literal

from core.connection import get_connection

SessionMode = Literal["edit_active", "edit_file", "create_new", "duplicate_then_edit"]
OperationMode = Literal["read", "edit", "history", "persist", "recovery", "close"]


@dataclass
class DocumentSession:
    session_id: str
    mode: SessionMode
    document_name: str
    file_path: str
    document_ordinal: int
    revision: int = 0
    fingerprint: str = ""
    created_at: str = ""
    identity_token: str = ""
    page_id: str = ""
    page_index: int = 1
    paused: bool = False
    display_mode: str = 'quick'
    recovery_required: bool = False
    binding_generation: int = 0
    instance_generation: int | None = None
    host_pid: int | None = None

    def public(self):
        return {**asdict(self), "coordinate_space": "page_top_left", "unit": "mm",
                "instance_id": getattr(get_connection().status, "instance_id", None)}


def _safe_attr(obj, name, default=""):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _full_path(doc):
    folder = str(_safe_attr(doc, "FilePath", "") or "")
    name = str(_safe_attr(doc, "FileName", "") or _safe_attr(doc, "Name", "") or "Untitled")
    return os.path.normcase(os.path.abspath(os.path.join(folder, name))) if folder else ""


def semantic_document(doc,*,reader_contract_version=None):
    from core.text_style_boundaries import native_text_readback
    from core.hidden_geometry import hidden_geometry_context
    with native_text_readback(complete=reader_contract_version not in (2,3)), hidden_geometry_context():
        return _semantic_document(doc,reader_contract_version=reader_contract_version)


def _semantic_document(doc,*,reader_contract_version=None):
    from core.operations import inspect_document_raw
    from core.named_style_readback import read_stylesheet
    if reader_contract_version not in (None,2,3,4) or isinstance(reader_contract_version,bool):
        raise ValueError('Unsupported native snapshot reader contract')
    # Old saved CSV checkpoints require the old native storage representation,
    # including v21's inherited child serialization. Current sessions use the
    # complete v4 character boundaries, v3 style graph and effective paints.
    sheet=read_stylesheet(doc) if reader_contract_version!=2 else None
    style_names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]}
                 if sheet is not None else None)
    def read_page(document,*args,**kwargs):
        if style_names is not None:kwargs['_style_names']=style_names
        return inspect_document_raw(document,*args,**kwargs)
    pages = []
    first_page=None
    for page in doc.Pages:
        state = read_page(doc, int(page.Index), max_shapes=100000, curve_detail=False)
        if state["truncated"]:
            raise RuntimeError("Document exceeds the verified inspection scope")
        if first_page is None:first_page=state
        pages.append({key: state[key] for key in ("canvas", "layers", "shapes")})
        if reader_contract_version not in (2,3) and hasattr(doc,'_oleobj_'):
            pages[-1]['name']=str(_safe_attr(page,'Name',''))
        for key in ("color_context", "background", "master_layers", "all_layers"):
            if key in state:pages[-1][key]=state[key]
    result = {"unit": int(_safe_attr(doc, "Unit", 3)),
            "reference_point": _safe_attr(doc, "ReferencePoint", None),
            "origin": [_safe_attr(doc, "DrawingOriginX", 0), _safe_attr(doc, "DrawingOriginY", 0)],
            "rulers": {"horizontal": _safe_attr(_safe_attr(doc, "Rulers", None), "HUnits", None),
                       "vertical": _safe_attr(_safe_attr(doc, "Rulers", None), "VUnits", None)},
            "pages": pages}
    from core.layout_readback import master_snapshot
    master = master_snapshot(doc, read_page,first_page=first_page)
    if master is not None:
        result.update(readback_contract_version=2, master_page=master)
        master_ids={shape['shape_id'] for shape in master['shapes']}
        for page in pages:
            page['master_shape_ids']=[s['shape_id'] for s in page['shapes'] if s['shape_id'] in master_ids]
            source={s['shape_id']:s for s in master['shapes']}
            offsets=[(round(s['bounds']['x']-source[s['shape_id']]['bounds']['x'],5)+0.0,
                      round(s['bounds']['y']-source[s['shape_id']]['bounds']['y'],5)+0.0)
                     for s in page['shapes'] if s['shape_id'] in master_ids]
            if offsets and any(abs(dx-offsets[0][0])>.00002 or abs(dy-offsets[0][1])>.00002 for dx,dy in offsets):
                raise RuntimeError('MASTER_PROJECTION_INCONSISTENT: shared objects do not have one native page placement')
            page['master_projection_offset_mm']=list(offsets[0]) if offsets else None
    if hasattr(doc, '_oleobj_') or hasattr(doc, 'SymbolLibrary'):
        from core.symbols import read_symbol_library
        result['symbol_library'] = read_symbol_library(doc, include_geometry=True,
            **({'style_names':style_names} if style_names is not None else {}))
    if sheet is not None:result.update(readback_contract_version=3 if reader_contract_version==3 else 4,style_sheet=sheet)
    return result


def _document_fingerprint(doc):
    return _state_fingerprint(semantic_document(doc))


def _state_fingerprint(state):
    from core.verification import canonical_dimension_parts
    return hashlib.sha256(json.dumps(canonical_dimension_parts(state), sort_keys=True,
                                    ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
