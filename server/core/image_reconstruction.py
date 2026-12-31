"""Compatibility surface for core.image_reconstruction."""
from __future__ import annotations

import sys
import types
from . import image_ocr as _image_ocr
from . import image_regions as _image_regions
from . import image_source as _image_source
from . import image_analysis as _image_analysis
import hashlib
import io
import math
from .image_analysis import analyze_image
from .image_ocr import (
    _build_ocr_engine, _import_legacy_rapidocr, _import_modern_rapidocr, _import_rasterio, _match_boxes,
    _polygon_iou, _run_single_ocr, _signed_area,
)
from .image_regions import _region_labels, _rgba_labels, _simplify_partition
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps
from typing import Any, Sequence


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _image_ocr,
                _image_regions,
                _image_source,
                _image_analysis,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
