"""Mode, monochrome and mutation checks."""
from __future__ import annotations

import uuid
import tempfile
from .bitmap_models import BitmapColorMode, CDR_FILTERS, MODE_ENUM_TO_NAME, MODE_NAME_TO_ENUM
from .bitmap_readback import _image_info
from pathlib import Path
from typing import Any


def _decode_export(path):
    """Metadata inspection alone cannot prove the exported raster is readable."""
    from PIL import Image

    try:
        with Image.open(path) as img:
            header = img.size
            limit = Image.MAX_IMAGE_PIXELS
            if limit is not None and img.width * img.height > limit:
                raise ValueError("image exceeds pixel budget")
            img.load()
            if img.size != header or img.im.size != header:
                raise ValueError("decoded size differs from header")
            return _image_info(img)
    except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as exc:
        raise RuntimeError(f"MODE_VERIFICATION_FAILED: invalid exported bitmap: {exc}") from exc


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
        info = _decode_export(tmp_file_path)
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
        alpha_before = (before.get('content_components') or {}).get('alpha')
        alpha_after = (after.get('content_components') or {}).get('alpha')
        if alpha_before != alpha_after or (before['transparent'] and not alpha_before):
            raise RuntimeError('PRESERVATION_FAILED: mode conversion changed or lost alpha pixels')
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
