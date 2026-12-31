"""Modes, conversion options and preflight."""
from __future__ import annotations

from core.contract_base import Bounds, Subpath, Target
from enum import IntEnum
from pydantic import Field, model_validator
from typing import Any, Literal


class BitmapColorMode(IntEnum):
    """Bitmap.Mode/ConvertTo use cdrImageType, not IVGImage's cdrImageMode."""
    BLACK_WHITE = 0
    COLORS16 = 1
    GRAYSCALE = 2
    PALETTED = 3
    RGB = 4
    CMYK = 5
    DUOTONE = 6
    LAB = 7
    CMYK_MULTI_CHANNEL = 8
    RGB_MULTI_CHANNEL = 9
    SPOT_MULTI_CHANNEL = 10


MODE_ENUM_TO_NAME: dict[int, str] = {
    BitmapColorMode.BLACK_WHITE: "black_white",
    BitmapColorMode.COLORS16: "colors16",
    BitmapColorMode.GRAYSCALE: "grayscale",
    BitmapColorMode.PALETTED: "paletted",
    BitmapColorMode.RGB: "rgb",
    BitmapColorMode.CMYK: "cmyk",
    BitmapColorMode.DUOTONE: "duotone",
    BitmapColorMode.LAB: "lab",
    BitmapColorMode.CMYK_MULTI_CHANNEL: "cmyk_multi_channel",
    BitmapColorMode.RGB_MULTI_CHANNEL: "rgb_multi_channel",
    BitmapColorMode.SPOT_MULTI_CHANNEL: "spot_multi_channel",
}

MODE_NAME_TO_ENUM: dict[str, BitmapColorMode] = {
    "black_white": BitmapColorMode.BLACK_WHITE,
    "blackwhite": BitmapColorMode.BLACK_WHITE,
    "bw": BitmapColorMode.BLACK_WHITE,
    "1bit": BitmapColorMode.BLACK_WHITE,
    "monochrome": BitmapColorMode.BLACK_WHITE,
    "grayscale": BitmapColorMode.GRAYSCALE,
    "gray": BitmapColorMode.GRAYSCALE,
    "colors16": BitmapColorMode.COLORS16,
    "paletted": BitmapColorMode.PALETTED,
    "palette": BitmapColorMode.PALETTED,
    "indexed": BitmapColorMode.PALETTED,
    "rgb": BitmapColorMode.RGB,
    "cmyk": BitmapColorMode.CMYK,
    "duotone": BitmapColorMode.DUOTONE,
    "lab": BitmapColorMode.LAB,
    "cmyk_multi_channel": BitmapColorMode.CMYK_MULTI_CHANNEL,
    "rgb_multi_channel": BitmapColorMode.RGB_MULTI_CHANNEL,
    "spot_multi_channel": BitmapColorMode.SPOT_MULTI_CHANNEL,
}

# Verified filter constants from CorelDRAW v21 TLB (cdrFilter)
CDR_FILTERS: dict[str, int] = {
    ".bmp": 769,
    "bmp": 769,
    ".tif": 772,
    "tif": 772,
    ".tiff": 772,
    "tiff": 772,
    ".gif": 773,
    "gif": 773,
    ".jpg": 774,
    "jpg": 774,
    ".jpeg": 774,
    "jpeg": 774,
    ".png": 802,
    "png": 802,
    ".cpt": 1808,
    "cpt": 1808,
}


# ---------------------------------------------------------------------------
# Typed Pydantic Operation Contracts
# ---------------------------------------------------------------------------
class RasterizeVector(Target):
    """B03: Converts a vector shape to a native bitmap.

    Source vector shape is retained by default (retain_source=True), creating a
    duplicate first and returning deterministic new object mapping.
    """
    op: Literal["bitmap.rasterize_vector"] = "bitmap.rasterize_vector"
    name:str=''
    retain_source: bool = True
    mode: str = "rgb"
    resolution: int = Field(default=300, gt=0, le=2400)
    transparent: bool = True
    anti_aliasing: str = "normal"  # "none", "normal", "supersampling"
    dithered: bool = False
    use_color_profile: bool = True
    always_overprint_black: bool = False
    overprint_black_limit: int = 95

    @model_validator(mode="after")
    def validate_rasterize(self):
        m = self.mode.lower().strip()
        if m not in MODE_NAME_TO_ENUM:
            raise ValueError(
                f"Unsupported color mode for rasterization: '{self.mode}'. "
                f"Allowed: {sorted(set(MODE_NAME_TO_ENUM.keys()))}"
            )
        aa = self.anti_aliasing.lower().strip()
        if aa not in ("none", "normal", "supersampling"):
            raise ValueError(
                f"Unsupported anti_aliasing setting: '{self.anti_aliasing}'. "
                "Allowed: 'none', 'normal', 'supersampling'"
            )
        self.mode=m;self.anti_aliasing=aa
        return self


class ResampleBitmap(Target):
    """B03: Changes bitmap pixel dimensions and/or DPI using native Resample.

    Rejects all-zero no-ops and invalid negative dimensions.
    """
    op: Literal["bitmap.resample"] = "bitmap.resample"
    width_px: int = Field(default=0, ge=0)
    height_px: int = Field(default=0, ge=0)
    resolution_x: float = Field(default=0.0, ge=0.0)
    resolution_y: float = Field(default=0.0, ge=0.0)
    anti_alias: bool = True

    @model_validator(mode="after")
    def validate_resample_params(self):
        if self.width_px <= 0 and self.height_px <= 0 and self.resolution_x <= 0.0 and self.resolution_y <= 0.0:
            raise ValueError("Resampling requires either pixel dimensions or resolution to be specified (> 0)")
        return self


class ConvertBitmapMode(Target):
    """B08: Converts bitmap color mode via native ConvertTo/ConvertToBW/ConvertToPaletted.

    Includes parameters for Black/White dithering/thresholding and 8-bit Paletted generation.
    """
    op: Literal["bitmap.convert_mode"] = "bitmap.convert_mode"
    mode: str
    # ConvertToBW parameters
    render_type: int = Field(default=0, ge=0, le=6)
    intensity: int = Field(default=100, ge=0, le=100)
    threshold: int = Field(default=128, ge=0, le=255)
    halftone: int = 0
    halftone_angle: int = 45
    halftone_size: int = 0
    # ConvertToPaletted parameters
    palette_type: int = 2  # cdrPaletteAdaptive
    dither_type: int = 0   # cdrDitherNone
    dither_intensity: int = Field(default=100, ge=0, le=100)
    smoothing: int = 0
    num_colors: int = Field(default=256, ge=2, le=256)
    color_sensitive: bool = False
    target_color: int = 16777215
    importance: int = 500
    lightness: int = 300
    tolerance_a: int = 300
    tolerance_b: int = 100

    @model_validator(mode="after")
    def validate_convert_mode(self):
        m = self.mode.lower().strip()
        if m not in MODE_NAME_TO_ENUM:
            raise ValueError(
                f"Unsupported color mode for conversion: '{self.mode}'. "
                f"Allowed: {sorted(set(MODE_NAME_TO_ENUM.keys()))}"
            )
        self.mode=MODE_ENUM_TO_NAME[MODE_NAME_TO_ENUM[m]]
        return self


class CropBitmap(Target):
    """B03: Non-destructive crop envelope modification, destructive crop, or reset.

    Non-destructive crop requires explicit geometry coordinates (rect, crop_envelope,
    curve_coords, or paths). CropEnvelopeModified and Cropped in CorelDRAW v21 TLB
    are read-only and modified via native CropEnvelope.CopyAssign(...).
    """
    op: Literal["bitmap.crop"] = "bitmap.crop"
    destructive: bool = False
    reset: bool = False
    rect: Bounds | None = None
    paths:list[Subpath]|None=Field(default=None,min_length=1,max_length=100)

    @model_validator(mode="after")
    def validate_crop(self):
        if self.rect is not None and self.paths is not None:raise ValueError('Select either rect or paths')
        if self.reset and (self.destructive or self.rect is not None or self.paths is not None):raise ValueError('Reset cannot also crop')
        if not self.reset and not self.destructive and self.rect is None and self.paths is None:
            raise ValueError('Non-destructive crop requires explicit crop coordinates (rect or paths)')
        if self.paths and any(not path.closed for path in self.paths):raise ValueError('Crop paths must be closed')
        return self


BITMAP_OPERATION_NAMES={'bitmap.rasterize_vector','bitmap.resample','bitmap.convert_mode','bitmap.crop'}


def preflight_bitmap(shape:Any,op:dict) -> None:
    name=op['op']
    if name=='bitmap.crop' and op.get('destructive'):
        raise ValueError('Destructive crop needs the pixel-grid preservation verifier')
    if name in {'bitmap.rasterize_vector','bitmap.convert_mode'} and MODE_NAME_TO_ENUM[op['mode']] not in {0,2,3,4,5,6,7}:
        raise ValueError('MODE_NOT_VERIFIED: legacy 16-color and multichannel modes require their dedicated native verifier')
    kind=int(shape.Type)
    if name=='bitmap.rasterize_vector':
        if kind not in {1,2,3,4,6}:raise ValueError('Rasterization requires a native vector or editable text source')
        if int(shape.Effects.Count) or int(shape.Shapes.Count):raise ValueError('Composite rasterization needs its separate object-graph verifier')
    elif kind!=5:raise ValueError('Bitmap operation requires a native bitmap')
    if name=='bitmap.resample' and (shape.Bitmap.Cropped or shape.Bitmap.CropEnvelopeModified):
        raise ValueError('Reset the clipping envelope before resampling this bitmap')


# ---------------------------------------------------------------------------
# Central Capability: Native Pixel Readback and Verification Fingerprint
# ---------------------------------------------------------------------------
