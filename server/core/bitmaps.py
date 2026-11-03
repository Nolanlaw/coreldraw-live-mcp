"""CorelDRAW v21 bitmap operations, typed contracts, native dispatch, and verification.

Covers:
- B02: BMP/TIFF/PNG/JPEG formats, resolution/DPI handling, color spaces
- B03: Vector rasterization (retaining source vector by default, deterministic mapping),
       resampling (pixel dimensions and DPI), and non-destructive / destructive crop
- B08: Color mode conversion (Black/White, Grayscale, Paletted, RGB, CMYK, etc.)
       with dual verification via native COM metadata AND exported image format
- Central Capability: Native pixel readback and fingerprinting (via raw image tiles or
       isolated export hashing) without mutating selection, document, or active page.
"""
from __future__ import annotations

import hashlib
import io
import json
import struct
import tempfile
import uuid
from enum import IntEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from core.contract_base import Bounds, Model, Target,Subpath
from core.geometry import native_curve


# ---------------------------------------------------------------------------
# Enums and Constants from Installed CorelDRAW 21.0 TypeLib
# ---------------------------------------------------------------------------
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
    name=op['op'];kind=int(shape.Type)
    if name=='bitmap.rasterize_vector':
        if kind not in {1,2,3,4,6}:raise ValueError('Rasterization requires a native vector or editable text source')
        if int(shape.Effects.Count) or int(shape.Shapes.Count):raise ValueError('Composite rasterization needs its separate object-graph verifier')
    elif kind!=5:raise ValueError('Bitmap operation requires a native bitmap')
    if name in {'bitmap.rasterize_vector','bitmap.convert_mode'} and MODE_NAME_TO_ENUM[op['mode']] not in {0,2,3,4,5,6,7}:
        raise ValueError('MODE_NOT_VERIFIED: legacy 16-color and multichannel modes require their dedicated native verifier')
    if name=='bitmap.crop' and op['destructive']:
        raise ValueError('Destructive crop needs the pixel-grid preservation verifier')
    if name=='bitmap.resample' and (shape.Bitmap.Cropped or shape.Bitmap.CropEnvelopeModified):
        raise ValueError('Reset the clipping envelope before resampling this bitmap')


# ---------------------------------------------------------------------------
# Central Capability: Native Pixel Readback and Verification Fingerprint
# ---------------------------------------------------------------------------
def _canonical_image_rows(img: Any):
    """Yield complete logical rows, excluding padding and tile layout.

    Native buffers are held once. No incomplete read can become zero pixels.
    Packed monochrome is copied by bit when tile edges are not byte aligned.
    """
    width,height=int(img.Width),int(img.Height)
    tiles=img.Tiles
    if width<=0 or height<=0 or int(tiles.Count)<=0:
        raise RuntimeError('PIXEL_READBACK_FAILED: empty native image or tile collection')
    records=[];bpp=None
    for i in range(1,int(tiles.Count)+1):
        tile=tiles.Item(i)
        left,bottom,w,h=(int(getattr(tile,k)) for k in ('Left','Bottom','Width','Height'))
        pixel_bytes,stride=int(tile.BytesPerPixel),int(tile.BytesPerLine)
        if bpp is None:bpp=pixel_bytes
        if pixel_bytes!=bpp or bpp<0 or w<=0 or h<=0 or left<0 or bottom<0 or left+w>width or bottom+h>height:
            raise RuntimeError('PIXEL_READBACK_FAILED: invalid native tile bounds or pixel format')
        meaningful=w*bpp if bpp else (w+7)//8
        raw=memoryview(tile.PixelData).cast('B')
        if stride<meaningful or len(raw)<(h-1)*stride+meaningful:
            raise RuntimeError('PIXEL_READBACK_FAILED: truncated native pixel buffer')
        records.append((left,bottom,w,h,stride,raw))
    row_size=width*bpp if bpp else (width+7)//8
    for y in range(height):
        row=bytearray(row_size);covered=0
        for left,bottom,w,h,stride,raw in sorted((r for r in records if r[1]<=y<r[1]+r[3]),key=lambda r:r[0]):
            if left!=covered:raise RuntimeError('PIXEL_READBACK_FAILED: missing or overlapping native tile pixels')
            start=(y-bottom)*stride
            if bpp:row[left*bpp:(left+w)*bpp]=raw[start:start+w*bpp]
            elif left%8==0 and w%8==0:row[left//8:(left+w)//8]=raw[start:start+w//8]
            else:
                for x in range(w):
                    bit=(raw[start+x//8]>>(7-x%8))&1
                    row[(left+x)//8]|=bit<<(7-(left+x)%8)
            covered+=w
        if covered!=width:raise RuntimeError('PIXEL_READBACK_FAILED: incomplete native image row')
        yield bytes(row)


def _extract_canonical_image_bytes(img: Any) -> bytes:
    return b''.join(_canonical_image_rows(img))


def _palette_size_from_bmp(data:bytes,img:Any) -> int:
    """Read the defined palette size and prove native indices were not remapped."""
    if len(data)<54 or data[:2]!=b'BM':raise RuntimeError('PIXEL_READBACK_FAILED: invalid palette metadata export')
    offset,header=struct.unpack_from('<I',data,10)[0],struct.unpack_from('<I',data,14)[0]
    width,height=struct.unpack_from('<ii',data,18)
    bits=struct.unpack_from('<H',data,28)[0];compression=struct.unpack_from('<I',data,30)[0]
    count=struct.unpack_from('<I',data,46)[0] or 256
    if (header!=40 or bits!=8 or compression!=0 or width!=int(img.Width) or abs(height)!=int(img.Height)
            or not 1<=count<=256 or offset<54+4*count):
        raise RuntimeError('PIXEL_READBACK_FAILED: palette export changed native image representation')
    stride=(width+3)&~3
    if len(data)<offset+stride*abs(height):raise RuntimeError('PIXEL_READBACK_FAILED: truncated palette metadata export')
    rows=range(abs(height)) if height>0 else range(abs(height)-1,-1,-1)
    actual=b''.join(data[offset+y*stride:offset+y*stride+width] for y in rows)
    expected=_extract_canonical_image_bytes(img)
    if actual!=expected or any(value>=count for value in expected):
        raise RuntimeError('PIXEL_READBACK_FAILED: palette export remapped original pixel indices')
    return count


def _native_palette_size(shape:Any,img:Any,colors:list|None=None) -> int:
    """Obtain the defined count from a native, index-preserving BMP export.

    Alpha/duotone images use an owned temporary document with the detached
    native image and no softmask. Restore the previous active document/page;
    original documents, selections, pixels and undo stacks stay untouched.
    """
    root=Path(__file__).resolve().parents[2]/'output'/'.palette-readback'
    root.mkdir(parents=True,exist_ok=True)
    bitmap=shape.Bitmap
    with tempfile.TemporaryDirectory(prefix='defined-',dir=root) as directory:
        filename=Path(directory)/'palette.bmp'
        if int(bitmap.Mode)==3 and not bool(bitmap.Transparent):
            bitmap.SaveAs(str(filename),CDR_FILTERS['.bmp'],0).Finish()
        else:
            from core.connection import get_connection
            app=get_connection().app;active=app.ActiveDocument
            active_page=active.ActivePage if active is not None else None
            scratch=app.CreateDocument()
            try:
                temporary=scratch.ActiveLayer.CreateBitmap2(0,0,10,10,img.GetCopy(),None)
                temporary.Bitmap.SaveAs(str(filename),CDR_FILTERS['.bmp'],0).Finish()
            finally:
                scratch.Dirty=False;scratch.Close()
                if active is not None:
                    active.Activate();active_page.Activate()
        data=filename.read_bytes();count=_palette_size_from_bmp(data,img)
        if colors is not None:
            # BMP's RGBQUAD table is the native defined indexed-color table.
            # Do not rewrite copy pixels to query it: v21's Pixel(0,0) can
            # retain an old cached color after PixelData assignment.
            for index in range(count):
                blue,green,red,_=struct.unpack_from('<BBBB',data,54+4*index)
                colors.append(f'RGB255,USER,{red},{green},{blue},100,00000000-0000-0000-0000-000000000000')
        return count


def read_image_palette(img:Any,count:int|None=None) -> list[str]:
    """Read every defined entry through a detached, writable native image copy.

    IVGImage has no palette collection. Its copy retains the palette; writing
    index values into the copy exposes even unused entries through Pixel.
    Count comes from native export metadata with identical pixel indices.
    Invalid unused slots must never be queried.
    """
    if count is None:
        if hasattr(img,'_oleobj_'):raise ValueError('Native palette read requires the verified defined entry count')
        count=256  # Explicit full-table synthetic image fixtures.
    if not 1<=count<=256:raise ValueError('Invalid native palette count')
    image=img.GetCopy();tile=image.Tiles.Item(1)
    if image.ReadOnly or tile.ReadOnly or int(tile.BytesPerPixel)!=1:
        raise RuntimeError('PIXEL_READBACK_FAILED: palette copy is not a writable indexed image')
    w,h,stride=int(tile.Width),int(tile.Height),int(tile.BytesPerLine)
    if w<=0 or h<=0:raise RuntimeError('PIXEL_READBACK_FAILED: palette copy has no pixels')
    raw=bytearray(tile.PixelData);capacity=w*h;result=[]
    if stride<w or len(raw)<(h-1)*stride+w:raise RuntimeError('PIXEL_READBACK_FAILED: palette tile is truncated')
    for base in range(0,count,capacity):
        batch_count=min(capacity,count-base)
        for i in range(batch_count):raw[(i//w)*stride+i%w]=base+i
        tile.PixelData=bytes(raw)
        result.extend(str(image.Pixel(int(tile.Left)+i%w,int(tile.Bottom)+i//w).ToString()) for i in range(batch_count))
    return result


def read_duotone(bitmap:Any) -> dict[str,Any]:
    value=bitmap.Duotone
    inks=[]
    for i in range(1,int(value.InkCount)+1):
        ink=value.Inks(i)
        levels=list(ink.GetCurveLevels())
        if len(levels)!=256:raise RuntimeError('PIXEL_READBACK_FAILED: incomplete duotone curve')
        inks.append({'color':str(ink.Color.ToString()),'levels':levels,'handles':list(ink.GetHandles())})
    return {'type':int(value.Type),'use_overprints':bool(value.UseOverprints),'inks':inks,
            'overprints':[{k:int(getattr(value.Overprints(i),k)) for k in ('Cyan','Magenta','Yellow','Black')}
                          for i in range(1,int(value.OverprintCount)+1)]}


def compute_bitmap_digest(
    shape: Any,
    export_dir: str | Path | None = None,
    method: Literal["auto", "tiles", "export"] = "auto",
    components:dict|None=None,
) -> str:
    """Computes a deterministic cryptographic SHA-256 fingerprint of the bitmap's full raster content.

    Canonical native tiles cover every logical pixel, defined palette entry
    and alpha value. File hashes never replace native pixels; BMP export only
    supplies the verified valid palette count.

    Does NOT mutate selection, document active page, or application settings.
    """
    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    img = getattr(bm, "Image", None)
    if method in ("tiles", "auto") and img is not None:
        h = hashlib.sha256()
        w = int(getattr(bm, "SizeWidth", 0))
        height = int(getattr(bm, "SizeHeight", 0))
        mode = int(getattr(bm, "Mode", -1))
        h.update(f"W:{w}|H:{height}|M:{mode}\n".encode("utf-8"))

        img_type = int(getattr(img, "Type", -1))
        h.update(f"IMG_TYPE:{img_type}\n".encode("utf-8"))
        h.update(struct.pack('<II',int(img.Width),int(img.Height)))
        pixel_hash=hashlib.sha256()
        for row in _canonical_image_rows(img):h.update(row);pixel_hash.update(row)
        parts={'pixels':pixel_hash.hexdigest(),'palette':None,'duotone':None,'alpha':None}
        if img_type==3 and mode!=6:
            if hasattr(img,'_oleobj_'):
                palette=[];_native_palette_size(shape,img,palette)
            else:palette=read_image_palette(img)
            payload=json.dumps(palette,ensure_ascii=False,separators=(',',':')).encode('utf8')
            h.update(payload);parts['palette']=hashlib.sha256(payload).hexdigest()
        if mode==6:
            # A duotone stores gray samples plus editable ink transfer curves.
            # Its RGB display LUT is regenerated by preview/export and is not
            # an independent palette. Preserve every gray sample, ink color,
            # 256-level curve, handle and overprint, together with the document
            # color context protected by the surrounding snapshot.
            payload=json.dumps(read_duotone(bm),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf8')
            h.update(payload);parts['duotone']=hashlib.sha256(payload).hexdigest()

        alpha_img = getattr(bm, "ImageAlpha", None)
        if alpha_img is not None:
            alpha_type = int(getattr(alpha_img, "Type", -1))
            h.update(f"ALPHA_TYPE:{alpha_type}\n".encode("utf-8"))
            if (int(alpha_img.Width),int(alpha_img.Height))!=(int(img.Width),int(img.Height)):
                raise RuntimeError('PIXEL_READBACK_FAILED: alpha dimensions differ from image')
            alpha_hash=hashlib.sha256()
            for row in _canonical_image_rows(alpha_img):h.update(row);alpha_hash.update(row)
            parts['alpha']=alpha_hash.hexdigest()
        else:
            h.update(b"ALPHA_NONE\n")

        if components is not None:components.update(parts)
        return h.hexdigest()

    raise RuntimeError('PIXEL_READBACK_FAILED: complete native image unavailable; exported file hashes do not replace native pixels')


def inspect_exported_bitmap(target: str | Path | bytes) -> dict[str, Any]:
    """Inspects an exported bitmap using PIL for independent format, mode, and dimension verification."""
    from PIL import Image

    if isinstance(target, (str, Path)):
        with Image.open(target) as img:
            return {
                "format": str(img.format).upper() if img.format else "",
                "width": int(img.width),
                "height": int(img.height),
                "mode": str(img.mode),
                "dpi": tuple(float(v) for v in (img.info.get("dpi") or img.info.get("resolution") or (0,0))),
            }
    elif isinstance(target, bytes):
        with Image.open(io.BytesIO(target)) as img:
            return {
                "format": str(img.format).upper() if img.format else "",
                "width": int(img.width),
                "height": int(img.height),
                "mode": str(img.mode),
                "dpi": tuple(float(v) for v in (img.info.get("dpi") or img.info.get("resolution") or (0,0))),
            }
    else:
        raise TypeError(f"Target must be a path or bytes, got {type(target)}")


def verify_bitmap_mode(
    shape: Any,
    expected_mode: str | int | BitmapColorMode,
    export_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Independently verifies that a bitmap's mode was converted.

    Checks:
    1. Native COM metadata (shape.Bitmap.Mode matches expected enum)
    2. Actual exported bitmap file format (SaveAs output opened and verified via PIL)
    Does NOT mutate selection, document, or active tool.
    """
    if isinstance(expected_mode, str):
        m_lower = expected_mode.lower().strip()
        if m_lower not in MODE_NAME_TO_ENUM:
            raise ValueError(f"Unknown expected mode: {expected_mode}")
        expected_enum = MODE_NAME_TO_ENUM[m_lower]
        expected_name = MODE_ENUM_TO_NAME.get(expected_enum, m_lower)
    else:
        expected_enum = BitmapColorMode(int(expected_mode))
        expected_name = MODE_ENUM_TO_NAME.get(expected_enum, str(expected_enum))

    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    # 1. Native metadata check
    native_mode_int = int(bm.Mode)
    if native_mode_int != int(expected_enum):
        raise RuntimeError(
            f"MODE_VERIFICATION_FAILED: Native mode {native_mode_int} "
            f"({MODE_ENUM_TO_NAME.get(native_mode_int, 'unknown')}) != expected {expected_enum} ({expected_name})"
        )

    # 2. Exported format check
    pil_mode_map = {
        BitmapColorMode.BLACK_WHITE: {"1", "BLACK_WHITE"},
        BitmapColorMode.GRAYSCALE: {"L", "GRAYSCALE"},
        BitmapColorMode.COLORS16: {"P"},
        BitmapColorMode.PALETTED: {"P", "PALETTED"},
        BitmapColorMode.RGB: {"RGB"},
        BitmapColorMode.CMYK: {"CMYK"},
        BitmapColorMode.LAB: {"LAB"},
    }
    if expected_enum not in pil_mode_map:
        raise RuntimeError('INDEPENDENT_MODE_UNSUPPORTED: a rendered RGB/CMYK export cannot verify editable duotone inks or multichannel structure')

    ext = ".tif" if expected_enum in {BitmapColorMode.CMYK,BitmapColorMode.LAB} else ".bmp"
    filter_id = CDR_FILTERS[ext]

    def _do_export_check(tmp_file_path: Path):
        export=bm.SaveAs(str(tmp_file_path), filter_id, 0)
        if export is not None:export.Finish()
        info = inspect_exported_bitmap(tmp_file_path)
        actual_mode = info["mode"].upper()
        allowed_modes = pil_mode_map.get(expected_enum, {expected_name.upper()})
        if actual_mode not in allowed_modes and actual_mode != expected_name.upper():
            raise RuntimeError(
                f"MODE_VERIFICATION_FAILED: Exported image mode '{info['mode']}' "
                f"does not match expected mode '{expected_name}' (allowed: {allowed_modes})"
            )
        return info

    unique_name = f"_verify_mode_{getattr(shape, 'StaticID', '0')}_{uuid.uuid4().hex}{ext}"
    if export_dir is not None:
        p = Path(export_dir) / unique_name
        try:
            info = _do_export_check(p)
        finally:
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
    else:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / unique_name
            info = _do_export_check(p)

    return {
        "verified": True,
        "native_mode": expected_name,
        "exported_mode": info["mode"],
        "width": info["width"],
        "height": info["height"],
    }


def inspect_bitmap(shape: Any, geo: Any = None, export_dir: str | Path | None = None) -> dict[str, Any]:
    """Produces complete native bitmap inspection: mode, pixel dimensions, DPI/alpha, and content digest."""
    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' is not a bitmap shape (missing Bitmap property)")

    mode_int = int(getattr(bm, "Mode", -1))
    mode_name = MODE_ENUM_TO_NAME.get(mode_int, "unknown")
    w = int(getattr(bm, "SizeWidth", 0))
    h = int(getattr(bm, "SizeHeight", 0))
    rx = float(getattr(bm, "ResolutionX", 0.0))
    ry = float(getattr(bm, "ResolutionY", 0.0))
    transparent = bool(getattr(bm, "Transparent", False))
    cropped = bool(getattr(bm, "Cropped", False))
    crop_envelope_modified = bool(getattr(bm, "CropEnvelopeModified", False))

    geo_data = None
    if geo is not None:
        geo_data = geo.read_bounds(shape)

    components={}
    digest = compute_bitmap_digest(shape, export_dir=export_dir,components=components)
    image=bm.Image
    if (int(image.Width),int(image.Height))!=(w,h):raise RuntimeError('PIXEL_READBACK_FAILED: image and bitmap dimensions differ')
    image_type=int(image.Type)
    image_modes={0:{0},1:{3},2:{1,2},3:{3},4:{4,8},5:{5},6:{3},7:{7}}
    if mode_int not in image_modes:raise RuntimeError('PIXEL_READBACK_UNSUPPORTED: native multichannel ink/channel model is not yet modeled')
    if image_type not in image_modes[mode_int]:raise RuntimeError('PIXEL_READBACK_FAILED: native bitmap type does not match actual image mode')
    pixel_bytes=int(image.Tiles.Item(1).BytesPerPixel)

    return {
        "shape_id": str(getattr(shape, "StaticID", "")),
        "name": str(getattr(shape, "Name", "")),
        "mode": mode_name,
        "mode_code": mode_int,
        'native_image_type':image_type,
        'bits_per_pixel':8*pixel_bytes if pixel_bytes else 1,
        "pixel_width": w,
        "pixel_height": h,
        "dpi_x": rx,
        "dpi_y": ry,
        "transparent": transparent,
        "cropped": cropped,
        "crop_envelope_modified": crop_envelope_modified,
        "content_digest": digest,
        "content_components":components,
        "content_digest_format":'native_pixels_defined_palette_or_duotone_inks_alpha_v4',
        "geo": geo_data,
    }


def verify_bitmap_mutation(before:dict,after:dict,op:dict,receipt:dict) -> None:
    """Verify actual pixel metadata and complete content, not echoed setters."""
    name=op['op']
    if name=='bitmap.resample':
        for argument,key in (('width_px','pixel_width'),('height_px','pixel_height')):
            wanted=op[argument] or before[key]
            if after[key]!=wanted:raise RuntimeError('READBACK_FAILED: resampled pixel dimensions differ')
        for argument,key in (('resolution_x','dpi_x'),('resolution_y','dpi_y')):
            wanted=op[argument] or before[key]
            if abs(after[key]-wanted)>0.51:raise RuntimeError('READBACK_FAILED: resampled native DPI differs')
        for key in ('mode_code','transparent','cropped','crop_envelope_modified'):
            if before[key]!=after[key]:raise RuntimeError('PRESERVATION_FAILED: resample changed '+key)
        if (before['pixel_width'],before['pixel_height'])==(after['pixel_width'],after['pixel_height']) and before['content_digest']!=after['content_digest']:
            raise RuntimeError('PRESERVATION_FAILED: DPI-only resampling changed pixels')
    elif name=='bitmap.convert_mode':
        if after['mode_code']!=int(MODE_NAME_TO_ENUM[op['mode']]):raise RuntimeError('READBACK_FAILED: native bitmap mode differs')
        for key in ('pixel_width','pixel_height','dpi_x','dpi_y','transparent','cropped','crop_envelope_modified','crop_curve','source_frame'):
            if before[key]!=after[key]:raise RuntimeError('PRESERVATION_FAILED: mode conversion changed '+key)
    elif name=='bitmap.crop':
        for key in ('content_digest','mode_code','pixel_width','pixel_height','dpi_x','dpi_y','transparent','source_frame'):
            if before[key]!=after[key]:raise RuntimeError('PRESERVATION_FAILED: non-destructive clipping changed '+key)
        expected=before['source_frame'] if op['reset'] else receipt['expected_crop_curve']
        if after['crop_curve']!=expected:raise RuntimeError('READBACK_FAILED: actual clipping curve differs')
        if bool(after['cropped'])==bool(op['reset']) or bool(after['crop_envelope_modified'])==bool(op['reset']):
            raise RuntimeError('READBACK_FAILED: native clipping state differs')
    if before==after:raise RuntimeError('READBACK_FAILED: bitmap mutation was a no-op')


def verify_monochrome_paint(before:dict,after:dict) -> None:
    """BW pixels use fill as background and outline as foreground ink in v21.

    Converting an RGB bitmap legitimately installs white/black inks. Permit
    only those native fields; all remaining paint attributes stay protected.
    """
    from copy import deepcopy
    old,new=deepcopy(before),deepcopy(after)
    for paint,black in (('fill',0),('outline',100)):
        value=new[paint];color=value['color']
        if value['type']!=1 or color.get('Type')!=2 or any(color.get(key)!=wanted for key,wanted in
                (('CMYKCyan',0),('CMYKMagenta',0),('CMYKYellow',0),('CMYKBlack',black))):
            raise RuntimeError('READBACK_FAILED: monochrome '+paint+' ink is not native white/black')
        if paint=='outline' and abs(value['width_mm']-0.005)>1e-5:
            raise RuntimeError('READBACK_FAILED: monochrome foreground width differs')
        old.pop(paint,None);new.pop(paint,None)
    for paint,fields in (('fill',{'type','primaryColor','screenSpec'}),('outline',{'type','color','width'})):
        left=old.get('native_styles',{}).get(paint,{})
        right=new.get('native_styles',{}).get(paint,{})
        for key in fields:left.pop(key,None);right.pop(key,None)
    old['shape_id']=new['shape_id']
    old.pop('bitmap',None);new.pop('bitmap',None)
    if old!=new:
        raise RuntimeError('PRESERVATION_FAILED: monochrome conversion changed unrelated object/style properties')


# ---------------------------------------------------------------------------
# Native COM Dispatch Handlers
# ---------------------------------------------------------------------------
def apply_rasterize_vector(op: RasterizeVector | dict,doc: Any=None,shape: Any=None) -> dict[str,Any]:
    """Rasterize the resolved vector, retaining it by default."""
    if isinstance(op,dict):op=RasterizeVector(**op)
    if shape is None:
        if doc is None or not hasattr(doc,'resolve'):raise ValueError('Pass the resolved source shape')
        shape=doc.resolve(op.shape_id or op.target)
    source_id,source_name=str(shape.StaticID),str(shape.Name)
    target=shape.Duplicate() if op.retain_source else shape
    converted=target.ConvertToBitmapEx(int(MODE_NAME_TO_ENUM[op.mode]),op.dithered,op.transparent,
        op.resolution,{'none':0,'normal':1,'supersampling':2}[op.anti_aliasing],
        op.use_color_profile,op.always_overprint_black,op.overprint_black_limit)
    result_id=str(converted.StaticID)
    converted.Name=op.name or ('agent_bitmap_'+result_id if op.retain_source else source_name)
    if doc is not None and hasattr(doc,'add_shape'):doc.add_shape(converted)
    return {'source_shape_id':source_id,'created_shape_id':result_id,
        'created_ids':[result_id] if result_id!=source_id else [],
        'deleted_ids':[source_id] if not op.retain_source and result_id!=source_id else [],
        'retained_source':op.retain_source,'mode':op.mode,'resolution':op.resolution}


def apply_resample_bitmap(op: ResampleBitmap | dict, shape: Any) -> dict[str, Any]:
    """Resamples an existing bitmap shape to new pixel dimensions and/or DPI.

    Rejects no-ops when target dimensions and resolutions already match current values.
    """
    if isinstance(op, dict):
        op = ResampleBitmap(**op)

    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    curr_w = int(getattr(bm, "SizeWidth", 0))
    curr_h = int(getattr(bm, "SizeHeight", 0))
    curr_rx = float(getattr(bm, "ResolutionX", 0.0))
    curr_ry = float(getattr(bm, "ResolutionY", 0.0))

    target_w = op.width_px if op.width_px > 0 else curr_w
    target_h = op.height_px if op.height_px > 0 else curr_h
    target_rx = op.resolution_x if op.resolution_x > 0.0 else curr_rx
    target_ry = op.resolution_y if op.resolution_y > 0.0 else curr_ry

    if (
        target_w == curr_w
        and target_h == curr_h
        and abs(target_rx - curr_rx) < 1e-4
        and abs(target_ry - curr_ry) < 1e-4
    ):
        raise ValueError(
            f"NO_OP_RESAMPLE: Bitmap already has width={curr_w}, height={curr_h}, res_x={curr_rx}, res_y={curr_ry}"
        )

    bm.Resample(
        target_w,
        target_h,
        bool(op.anti_alias),
        float(target_rx),
        float(target_ry),
    )

    return {
        "shape_id": str(getattr(shape, "StaticID", op.shape_id or op.target)),
        "width_px": target_w,
        "height_px": target_h,
        "resolution_x": target_rx,
        "resolution_y": target_ry,
        "anti_alias": op.anti_alias,
    }


def apply_convert_mode(op: ConvertBitmapMode | dict, shape: Any) -> dict[str, Any]:
    """Converts a bitmap to a target color mode using native v21 methods.

    Rejects no-ops when the bitmap is already in the requested mode.
    Dispatches to ConvertToBW for black_white, ConvertToPaletted for paletted, or ConvertTo for other modes.
    """
    if isinstance(op, dict):
        op = ConvertBitmapMode(**op)

    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")

    target_mode = MODE_NAME_TO_ENUM[op.mode.lower().strip()]
    curr_mode = int(getattr(bm, "Mode", -1))

    if int(target_mode) == curr_mode:
        raise ValueError(
            f"NO_OP_MODE_CONVERSION: Bitmap shape '{getattr(shape, 'StaticID', op.shape_id)}' "
            f"is already in mode '{op.mode}' ({target_mode})"
        )

    if target_mode == BitmapColorMode.BLACK_WHITE:
        bm.ConvertToBW(
            int(op.render_type),
            int(op.intensity),
            int(op.threshold),
            int(op.halftone),
            int(op.halftone_angle),
            int(op.halftone_size),
        )
    elif target_mode == BitmapColorMode.PALETTED:
        bm.ConvertToPaletted(
            int(op.palette_type),
            int(op.dither_type),
            int(op.dither_intensity),
            int(op.smoothing),
            int(op.num_colors),
            bool(op.color_sensitive),
            int(op.target_color),
            int(op.importance),
            int(op.lightness),
            int(op.tolerance_a),
            int(op.tolerance_b),
        )
    else:
        bm.ConvertTo(int(target_mode))

    return {
        "shape_id": str(getattr(shape, "StaticID", op.shape_id or op.target)),
        "mode": op.mode,
        "mode_code": int(target_mode),
        "previous_mode": MODE_ENUM_TO_NAME.get(curr_mode, str(curr_mode)),
    }




def apply_curve_crop(shape: Any, curve_source: Any) -> dict[str, Any]:
    """Applies an explicit native or prepared IVGCurve to shape.Bitmap.CropEnvelope via CopyAssign."""
    bm = getattr(shape, "Bitmap", None)
    if bm is None:
        raise ValueError(f"Shape '{getattr(shape, 'StaticID', shape)}' has no Bitmap property")
    envelope = getattr(bm, "CropEnvelope", None)
    if envelope is None or not hasattr(envelope, "CopyAssign"):
        raise AttributeError(f"Bitmap shape '{getattr(shape, 'StaticID', shape)}' has no CropEnvelope supporting CopyAssign")
    envelope.CopyAssign(curve_source)
    return {
        "shape_id": str(getattr(shape, "StaticID", "")),
        "cropped": bool(getattr(bm, "Cropped", False)),
        "crop_envelope_modified": bool(getattr(bm, "CropEnvelopeModified", False)),
        "reset": False,
        "destructive": False,
    }


def apply_crop_bitmap(op: CropBitmap | dict,shape: Any,doc: Any=None,geo: Any=None,read_curve:Any=None) -> dict[str,Any]:
    """Modify the native clipping curve, commit its crop, or reset it."""
    if isinstance(op,dict):op=CropBitmap(**op)
    bm=shape.Bitmap
    expected=None
    if op.reset:bm.ResetCropEnvelope()
    else:
        if op.rect is not None or op.paths is not None:
            if doc is None or geo is None:raise ValueError('Crop coordinates require the bound document and page geometry')
            if op.paths is not None:paths=[p.model_dump() for p in op.paths]
            else:
                r=op.rect;x,y,w,h=r.x,r.y,r.width,r.height
                paths=[{'start':[x,y],'closed':True,'segments':[
                    {'kind':'line','end':[x+w,y]},{'kind':'line','end':[x+w,y+h]},{'kind':'line','end':[x,y+h]}]}]
            curve=native_curve(doc,geo,paths)
            if read_curve is not None:expected=read_curve(curve)
            apply_curve_crop(shape,curve)
        if op.destructive:bm.Crop()
    return {'shape_id':str(shape.StaticID),'cropped':bool(bm.Cropped),
            'crop_envelope_modified':bool(bm.CropEnvelopeModified),'reset':op.reset,'destructive':op.destructive,
            **({'expected_crop_curve':expected} if expected is not None else {})}


def apply_bitmap_operation(
    op: dict | Model,
    doc: Any,
    geo: Any = None,
    export_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Unified dispatcher for bitmap operations in CorelDRAW batches."""
    op_name = op.get("op") if isinstance(op, dict) else getattr(op, "op", "")

    if op_name not in ("bitmap.rasterize_vector", "bitmap.resample", "bitmap.convert_mode", "bitmap.crop"):
        raise ValueError(f"Unsupported bitmap operation: '{op_name}'")

    if op_name == "bitmap.rasterize_vector":
        validated_rv = op if isinstance(op, RasterizeVector) else RasterizeVector(**op)
        return apply_rasterize_vector(validated_rv, doc)

    target_id = op.get("shape_id") or op.get("target") if isinstance(op, dict) else (op.shape_id or op.target)
    if not target_id:
        raise ValueError(f"Operation {op_name} requires a shape_id or target")

    if hasattr(doc, "resolve"):
        shape = doc.resolve(target_id)
    elif hasattr(doc, "Shapes"):
        shape = doc.Shapes.Item(target_id)
    else:
        raise AttributeError(f"Document object {doc} has neither 'resolve' nor 'Shapes'")

    if op_name == "bitmap.resample":
        validated_rs = op if isinstance(op, ResampleBitmap) else ResampleBitmap(**op)
        return apply_resample_bitmap(validated_rs, shape)
    elif op_name == "bitmap.convert_mode":
        validated_cm = op if isinstance(op, ConvertBitmapMode) else ConvertBitmapMode(**op)
        return apply_convert_mode(validated_cm, shape)
    elif op_name == "bitmap.crop":
        validated_cr = op if isinstance(op, CropBitmap) else CropBitmap(**op)
        return apply_crop_bitmap(validated_cr, shape, doc=doc, geo=geo)
