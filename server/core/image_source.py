"""Source bytes, EXIF and masks."""
from __future__ import annotations

import hashlib
import io
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps


def _load_source(source_path, decode):
    path_obj = Path(source_path).resolve()
    if not path_obj.exists() or not path_obj.is_file():
        raise FileNotFoundError(f"Source image not found: {path_obj}")

    # Read raw bytes: preserves Windows Unicode paths and protects original file from writes
    source_bytes = path_obj.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()

    oriented_img = None
    # Load PIL image via memory stream to prevent file locking
    with Image.open(io.BytesIO(source_bytes)) as pil_img:
        orig_w, orig_h = pil_img.size

        # Read EXIF orientation
        exif_orientation = 1
        try:
            exif = pil_img.getexif()
            if exif and 0x0112 in exif:
                exif_orientation = int(exif[0x0112])
        except Exception:
            exif_orientation = 1

        if decode:
            oriented_img = ImageOps.exif_transpose(pil_img)
            oriented_w, oriented_h = oriented_img.size
        else:
            # Metadata-only requests need just the orientation and dimensions.
            oriented_w, oriented_h = (orig_h, orig_w) if exif_orientation in (5, 6, 7, 8) else (orig_w, orig_h)

    source = {
        "path": str(path_obj),
        "sha256": source_sha256,
        "original_dimensions": {"width": orig_w, "height": orig_h},
        "exif_orientation": exif_orientation,
        "oriented_dimensions": {"width": oriented_w, "height": oriented_h},
    }
    return path_obj, source, oriented_img, oriented_w, oriented_h


def _physical_scale(width, oriented_w, oriented_h, include_regions):
    scale = width / float(oriented_w)
    height = float(oriented_h) * scale
    if not all(math.isfinite(v) and v > 0 for v in (width, height, scale)):
        raise ValueError("Physical dimensions and pixel scale must be positive and finite")
    # Metadata may have representable lengths without a representable area.
    # Multiplication lets us check overflow before any polygon exponentiation.
    for area in (scale * scale, width * height):
        if not math.isfinite(area) or (include_regions and area <= 0):
            raise ValueError("Physical area is outside the representable positive finite range")
    return scale, height


def _points_mm(points, scale):
    result = [[x * scale, y * scale] for x, y in points]
    if any(not math.isfinite(value) for point in result for value in point):
        raise ValueError("Physical coordinates must be finite")
    return result


def _exclusion_mask(text_exclusions, oriented_w, oriented_h, limitations):
    import numpy as np

    # Approved text exclusions apply to region geometry only.
    mask = None
    valid_exclusions: list[list[list[float]]] = []
    if text_exclusions:
        mask_img = Image.new("1", (oriented_w, oriented_h), 1)
        draw = ImageDraw.Draw(mask_img)
        for item in text_exclusions:
            if len(item) == 4 and all(len(pt) == 2 for pt in item):
                quad_pts = [(float(pt[0]), float(pt[1])) for pt in item]
                if not all(math.isfinite(v) for p in quad_pts for v in p):
                    raise ValueError("Exclusion coordinates must be finite")
                draw.polygon(quad_pts, fill=0)
                valid_exclusions.append([[p[0], p[1]] for p in quad_pts])
            else:
                limitations.append(f"Ignored malformed text exclusion quad: {item}")
        if valid_exclusions:
            mask = np.array(mask_img, dtype=bool)
            limitations.append(f"Excluded {len(valid_exclusions)} approved text exclusion quad(s) from vectorization.")
    return mask
