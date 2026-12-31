"""Production preflight of semantic CorelDRAW document snapshots."""
from __future__ import annotations

import sys
import types

import core.preflight_inputs as _preflight_inputs
import core.preflight_page as _preflight_page
import core.preflight_text as _preflight_text
import core.preflight_fonts as _preflight_fonts
import core.preflight_raster as _preflight_raster
import core.preflight_ink as _preflight_ink
import core.preflight_report as _preflight_report

import collections
import math
import typing
from core.preflight_inputs import (
    _unit_factor, _is_finite_number, _json_numbers, _validate_expected_page_mm, _validate_tolerance_mm,
    _validate_min_bitmap_dpi, _validate_font_probe, _collect_shapes, CDR_BITMAP_SHAPE, CDR_TEXT_SHAPE,
    _MM_PER_UNIT,
)
from core.preflight_page import _check_page_dimensions
from core.preflight_text import _check_text_overflow
from core.preflight_fonts import _check_fonts_and_glyphs
from core.preflight_raster import _check_bitmaps
from core.preflight_ink import _paint_colors, _check_color_inventory, _box_mm, _check_bleed, _check_lines
from core.preflight_report import assess_document

_PARTS = (
    _preflight_inputs, _preflight_page, _preflight_text, _preflight_fonts, _preflight_raster,
    _preflight_ink, _preflight_report,
)


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
