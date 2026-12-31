# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compatibility bindings for export tools."""

import sys
import types
from tools import export_io, export_pdf_settings, export_vector, export_bitmap

import os
import math
import re
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from core.connection import get_connection, operation_timeout
from core.coordinates import PageGeometry
from core.models import ToolResult
from tools.export_io import (
    _PROJECT_ROOT, _CDR_DXF, _CDR_AI, _CDR_SVG, _CDR_PNG, _CDR_JPEG, _CDR_ALL_PAGES, _CDR_CURRENT_PAGE,
    _PDF_CURRENT_PAGE, _CDR_RGB_COLOR_IMAGE, _CDR_NORMAL_ANTIALIASING, _CDR_COMPRESSION_NONE,
    _CDR_MILLIMETER, _DXF_VERSION, resolve_export_path, _ensure_dir, _page_size_mm, _page_export_area,
    _shape_count, _run_export, _file_size, _export_header, _verify_exported, _write_export,
)
from tools.export_pdf_settings import (
    _validate_pdfx, _PDF_STATE_FIELDS, _pdf_equal, _snapshot_pdf_settings, _restore_pdf_settings,
    export_pdf_document, export_pdf,
)
from tools.export_vector import _basic_export, _dxf, _FilterFailed, export_dxf, export_ai, export_svg
from tools.export_bitmap import _bitmap, export_png, export_jpeg, export_preview_png, batch_export

_CHILDREN = (
    export_io, export_pdf_settings, export_vector, export_bitmap,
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
