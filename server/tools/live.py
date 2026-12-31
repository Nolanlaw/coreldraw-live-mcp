# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compatibility surface for lazily loaded live tool groups."""
from __future__ import annotations

import sys
import types
from importlib import import_module


_GROUPS = {
    "common": """ToolResult ValidationError ExitStack Path _Request _error _file_receipt _publish_copy
        _validated_destination get_connection get_journal session_manager operation_timeout hashlib
        os""",
    "documents": """list_open_documents attach_active_document attach_open_document open_existing_document
        create_new_document undo_last_edit redo_last_edit close_bound_document save_current_document
        save_document_as bind_document_page detach_document""",
    "status": """SOURCE corel_status get_operation_status set_execution_paused get_execution_state set_display_mode
        export_process_replay corel_capabilities""",
    "files": """json analyze_reference_image apply_operation_file""",
    "inspect": """Any Literal Bounds ObjectQuery PageGeometry assess_document glyph_coverage
        native_bitmap_resolution query_snapshot uses_index inspect_document preflight_document
        query_objects inspect_objects""",
    "prepare": """ShapeIndex _ReviewedSlice compile_batch prepare_operations font_reports
        inspect_document_raw""",
    "commit": """MESH_AFFINE_OPS Operation apply_operations apply_operations_raw check_patch time""",
    "checkpoints": """_state_fingerprint differences reopened_content semantic_document shutil save_document_copy
        restore_checkpoint""",
    "render": """PDFOptions export_tools inspect tempfile _bound_export render_preview view_document
        export_document""",
}
_EXPORTS = {name: group for group, names in _GROUPS.items() for name in names.split()}
__all__ = [name for name in _EXPORTS if not name.startswith("_")]


def __getattr__(name):
    if name == "BATCH":
        from core.contracts import BATCH
        return BATCH
    if name == "":
        # Historical import inventory includes the empty package alias.
        from tools import live_parts
        return live_parts
    group = _EXPORTS.get(name)
    if group is None:
        raise AttributeError(name)
    part = import_module(".live_parts." + group, __package__)
    value = getattr(part, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_EXPORTS) | {"BATCH"})


# A lazy binding can be absent from vars(live) when unittest.mock saves it.
# Its restoration then uses delattr followed by setattr. Remember which parts
# imported that binding even when the intervening delete removed their copies.
_consuming_groups = {name: set() for name in _EXPORTS}


def _consumers(name):
    # Shared imports always come from the owning part. Later imports inherit
    # its current value, and restoration updates all parts loaded meanwhile.
    owner = _EXPORTS.get(name)
    if owner:
        yield import_module(".live_parts." + owner, __package__)
    for group in _GROUPS:
        if group != owner:
            part = sys.modules.get(__package__ + ".live_parts." + group)
            if part is not None and (name in vars(part) or group in _consuming_groups[name]):
                _consuming_groups[name].add(group)
                yield part


class _FacadeModule(types.ModuleType):
    def __setattr__(self, name, value):
        if name in _EXPORTS:
            for part in _consumers(name):
                setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        if name in _EXPORTS:
            for part in _consumers(name):
                if name in vars(part):
                    delattr(part, name)
        if name in vars(self) or name not in _EXPORTS:
            super().__delattr__(name)


sys.modules[__name__].__class__ = _FacadeModule
