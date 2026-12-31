# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compatibility bindings for document tools."""

import sys
import types
from tools import document_files, document_pages, document_inventory

import os
from pathlib import Path
from core.connection import get_connection
from core.models import ToolResult
from tools.document_files import (
    _CDR_MILLIMETER, _UNIT_MAP, _get_page_size, _get_page, open_template, create_document, save_document,
    close_document,
)
from tools.document_pages import add_page, set_page_size, add_guideline, switch_page, delete_page
from tools.document_inventory import get_document_info, list_all_text_shapes

_CHILDREN = (
    document_files, document_pages, document_inventory,
)


class _FacadeModule(types.ModuleType):
    """Keep the historical patch points shared by all implementation modules."""

    def __setattr__(self, name, value):
        if not name.startswith("__"):
            for child in _CHILDREN:
                if name in vars(child):
                    setattr(child, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
