"""Compatibility surface for core.bitmaps."""
from __future__ import annotations

import sys
import types
from . import bitmap_models as _bitmap_models
from . import bitmap_bytes as _bitmap_bytes
from . import bitmap_readback as _bitmap_readback
from . import bitmap_proofs as _bitmap_proofs
from . import bitmap_apply as _bitmap_apply
import hashlib
import io
import json
import struct
import tempfile
import uuid
from .bitmap_apply import (
    apply_bitmap_operation, apply_convert_mode, apply_crop_bitmap, apply_curve_crop, apply_rasterize_vector,
    apply_resample_bitmap,
)
from .bitmap_bytes import (
    _canonical_image_rows, _extract_canonical_image_bytes, _native_palette_size, _palette_size_from_bmp,
)
from .bitmap_models import (
    BITMAP_OPERATION_NAMES, BitmapColorMode, CDR_FILTERS, ConvertBitmapMode, CropBitmap, MODE_ENUM_TO_NAME,
    MODE_NAME_TO_ENUM, RasterizeVector, ResampleBitmap, preflight_bitmap,
)
from .bitmap_proofs import verify_bitmap_mode, verify_bitmap_mutation, verify_monochrome_paint
from .bitmap_readback import (
    compute_bitmap_digest, inspect_bitmap, inspect_exported_bitmap, read_duotone, read_image_palette,
)
from core.contract_base import Bounds, Model, Subpath, Target
from core.geometry import native_curve
from enum import IntEnum
from pathlib import Path
from pydantic import Field, model_validator
from typing import Any, Literal


class _FacadeModule(types.ModuleType):
    """Keep overrides visible at the implementation and its import sites."""

    def __setattr__(self, name, value):
        if name in vars(self) and not name.startswith("__"):
            for module in (
                _bitmap_models,
                _bitmap_bytes,
                _bitmap_readback,
                _bitmap_proofs,
                _bitmap_apply,
            ):
                if name in vars(module):
                    setattr(module, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
