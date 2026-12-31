"""Label partition, simplification and tracing."""
from __future__ import annotations

import math
from .image_ocr import _import_rasterio, _signed_area
from .image_source import _points_mm
from PIL import Image
from typing import Any


def _rgba_labels(flat_rgba):
    """Big-endian packing preserves lexicographic RGBA order, including alpha."""
    import numpy as np
    keys = np.ascontiguousarray(flat_rgba, dtype=np.uint8).view(">u4").reshape(-1)
    # Flat fills and map scans often contain long constant runs. Sort only
    # their heads and expand indices, preserving the full four-channel key.
    if keys.size >= 4096:
        # Equality is byte-order independent. Only swap run heads for sorting.
        native = keys.view(np.uint32)
        changes = native[1:] != native[:-1]
        if np.count_nonzero(changes) < keys.size // 4:
            starts = np.r_[0, np.flatnonzero(changes) + 1, keys.size]
            heads = keys[starts[:-1]].astype(np.uint32, copy=False)
            colors, labels = np.unique(heads, return_inverse=True)
            lengths = np.diff(starts)
            span = np.gcd.reduce(lengths)
            if span > 1:
                # Broadcast aligned fills in blocks, retaining NumPy's index dtype.
                blocks = np.repeat(labels, lengths // span)
                inverse = np.broadcast_to(blocks[:, None], (blocks.size, span)).copy().ravel()
            else:
                inverse = np.repeat(labels, lengths)
            return colors.astype(">u4", copy=False).view(np.uint8).reshape(-1, 4), inverse
    # Native uint32 sorting avoids byte swapping inside the indirect sort.
    colors, inverse = np.unique(keys.astype(np.uint32, copy=False), return_inverse=True)
    return colors.astype(">u4", copy=False).view(np.uint8).reshape(-1, 4), inverse


def _region_labels(image, limit, mask, limitations):
    import numpy as np
    rgba = np.asarray(image if image.mode == "RGBA" else image.convert("RGBA"))
    # Exact mode retains every original RGBA value for lossless rasterization.
    # In quantized mode alpha-zero pixels are outside the color budget and geometry.
    if limit is not None:
        visible = rgba[:, :, 3] != 0
        mask = visible if mask is None else mask & visible
    pixels = rgba[mask] if limit is not None else rgba.reshape(-1, 4)
    colors, inverse = _rgba_labels(pixels)
    if limit is not None and len(colors) > limit:
        compact = Image.fromarray(pixels.reshape(1, -1, 4))
        quantized = compact.quantize(colors=limit, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        colors, inverse = _rgba_labels(np.asarray(quantized.convert("RGBA")))
        limitations.append(f"Image quantized to {len(colors)} colors using deterministic FASTOCTREE (requested {limit}).")
    if limit is None:
        labels = inverse.reshape(rgba.shape[:2]).astype(np.int32)
    else:
        labels = np.zeros(rgba.shape[:2], dtype=np.int32)
        labels[mask] = inverse
    return colors.tolist(), labels, mask


def _simplify_partition(rings, tolerance):
    """Node a raster coverage, simplify each unique interior arc, then recover the faces.

    Keep the outer footprint and exclusion boundaries fixed. If simplification
    loses a face, changes holes, or crosses another edge, retain the entire input.
    """
    import numpy as np
    import shapely
    from shapely.errors import GEOSException
    from shapely.geometry import Polygon

    polygons = np.asarray([Polygon(coords[0], coords[1:]) for coords in rings], dtype=object)
    if not polygons.size or not shapely.is_valid(polygons).all() or shapely.is_empty(polygons).any():
        return None
    try:
        footprint = shapely.union_all(polygons)
        perimeter = footprint.boundary
        shapely.prepare(perimeter)
        # Node coincident edges once. line_merge stops at every junction,
        # including a short edge ending in the middle of a long raster run.
        network = shapely.union_all(shapely.boundary(polygons))
        arcs = shapely.get_parts(shapely.line_merge(network))
        interior = ~shapely.covers(perimeter, arcs)
        arcs[interior] = shapely.simplify(arcs[interior], tolerance, preserve_topology=True)
        faces, cuts, dangles, invalid = shapely.polygonize_full(arcs)
        if any(not part.is_empty for part in (cuts, dangles, invalid)):
            return None
        # Polygonization can include masked-out holes. A unique interior seed
        # binds each original color to its own rebuilt face, in original order.
        tree = shapely.STRtree(shapely.get_parts(faces))
        sources, hits = tree.query(shapely.point_on_surface(polygons), predicate="within")
        if (hits.size != polygons.size or np.unique(sources).size != polygons.size
                or np.unique(hits).size != polygons.size):
            return None
        rebuilt = np.empty_like(polygons)
        rebuilt[sources] = tree.geometries[hits]
        if (not shapely.is_valid(rebuilt).all()
                or not np.array_equal(shapely.get_num_interior_rings(rebuilt), shapely.get_num_interior_rings(polygons))
                or not shapely.coverage_is_valid(rebuilt)
                or not shapely.coverage_union_all(rebuilt).equals(footprint)):
            return None
        return [[np.asarray(ring.coords).tolist() for ring in (p.exterior, *p.interiors)] for p in rebuilt]
    except GEOSException:
        return None


def _region(index, geom, val, palette, simplified, scale_mm_per_pixel):
    color_idx = int(val)
    color_rgba = list(palette[color_idx])
    original = geom["coordinates"]
    source_area_px = abs(_signed_area(original[0])) - sum(abs(_signed_area(h)) for h in original[1:])
    coordinates = original if simplified is None else simplified[index]
    exterior_px, holes_px = coordinates[0], coordinates[1:]

    # Counter-oriented ring paths verification
    ext_area_px = _signed_area(exterior_px)
    oriented_holes_px: list[list[list[float]]] = []
    for hole in holes_px:
        h_area = _signed_area(hole)
        if ext_area_px != 0 and h_area != 0 and (ext_area_px * h_area > 0):
            oriented_holes_px.append([list(p) for p in reversed(hole)])
        else:
            oriented_holes_px.append([list(p) for p in hole])

    exterior_mm = _points_mm(exterior_px, scale_mm_per_pixel)
    holes_mm = [_points_mm(h, scale_mm_per_pixel) for h in oriented_holes_px]

    # Native closed line-path proposal matching Subpath contract
    subpaths: list[dict[str, Any]] = []
    if len(exterior_mm) >= 2:
        subpaths.append({
            "start": (exterior_mm[0][0], exterior_mm[0][1]),
            "segments": [{"kind": "line", "end": (p[0], p[1])} for p in exterior_mm[1:]],
            "closed": True,
        })
    for h_mm in holes_mm:
        if len(h_mm) >= 2:
            subpaths.append({
                "start": (h_mm[0][0], h_mm[0][1]),
                "segments": [{"kind": "line", "end": (p[0], p[1])} for p in h_mm[1:]],
                "closed": True,
            })

    min_x_mm = min(p[0] for p in exterior_mm)
    max_x_mm = max(p[0] for p in exterior_mm)
    min_y_mm = min(p[1] for p in exterior_mm)
    max_y_mm = max(p[1] for p in exterior_mm)

    area_px = abs(_signed_area(exterior_px)) - sum(abs(_signed_area(h)) for h in oriented_holes_px)
    area_mm2 = area_px * (scale_mm_per_pixel * scale_mm_per_pixel)
    if not math.isfinite(area_mm2) or area_mm2 <= 0:
        raise ValueError("Region area must be positive and finite")
    return {
        "region_id": index,
        "color_index": color_idx,
        "color_rgba": color_rgba,
        "area_pixels": float(area_px),
        "source_area_pixels": float(source_area_px),
        "area_mm2": float(area_mm2),
        "bounds_mm": {
            "x": min_x_mm,
            "y": min_y_mm,
            "width": max_x_mm - min_x_mm,
            "height": max_y_mm - min_y_mm,
        },
        "polygon_pixels": {
            "exterior": exterior_px,
            "holes": oriented_holes_px,
        },
        "polygon_mm": {
            "exterior": exterior_mm,
            "holes": holes_mm,
        },
        "subpaths": subpaths,
    }


def _trace_regions(oriented_img, palette_colors, mask, limitations, max_regions, simplify_mm, scale_mm_per_pixel):
    from itertools import islice
    rasterio = _import_rasterio()
    palette, labels, mask = _region_labels(oriented_img, palette_colors, mask, limitations)
    shapes_gen = rasterio.features.shapes(labels, mask=mask, connectivity=4)
    # One lookahead proves truncation without materializing an unbounded raster.
    features = list(islice(shapes_gen, max_regions + 1))
    total_regions_found = len(features)
    is_truncated = total_regions_found > max_regions
    if is_truncated:
        features.pop()
        limitations.append(
            f"At least {total_regions_found} regions exceed max_regions={max_regions}; output truncated and remaining count unknown."
        )

    simplified = None
    if simplify_mm > 0 and features:
        rings = [geom["coordinates"] for geom, _ in features]
        tolerance = simplify_mm / scale_mm_per_pixel
        if not math.isfinite(tolerance) or tolerance <= 0:
            raise ValueError("Pixel simplification tolerance must be positive and finite")
        simplified = _simplify_partition(rings, tolerance)
        if simplified is None:
            limitations.append("Retained original pixel boundaries because shared-edge simplification could not preserve topology.")
        else:
            limitations.append(f"Polygon rings simplified with shared edges at tolerance {simplify_mm} mm.")

    regions = [
        _region(i, geometry, value, palette, simplified, scale_mm_per_pixel)
        for i, (geometry, value) in enumerate(features)
    ]
    return palette, regions, total_regions_found, is_truncated
