"""Independent decoding of native v21 Mesh geometry and node color resources.

The v150 rectangular-grid layout is derived from controlled native CDRs. No
Corel process or rendering is involved. Unknown layouts fail explicitly; raw
flags, knots, color records and the complete resource digest remain available.
"""
import hashlib
import math
import struct


def read_mesh_sections(archive) -> list[dict]:
    """Follow native RIFF resource references in an opened CDR ZIP."""
    root = archive.read("content/root.dat")
    files = archive.read("content/dataFileList.dat").decode("utf8").splitlines()
    if (len(root) < 12 or root[:4] != b"RIFF" or not root[8:12].startswith(b"CDR")
            or struct.unpack_from("<I", root, 4)[0] + 8 != len(root)):
        raise ValueError("Unsupported native CDR RIFF container")
    if not files or any(not name or "/" in name or "\\" in name or name in (".", "..") for name in files):
        raise ValueError("Invalid native CDR data stream list")
    streams = {}
    result = []
    for tag, payload in _riff_chunks(root, 12, len(root)):
        if tag != b"loda":
            continue
        if len(payload) != 16:
            raise ValueError("Unsupported native CDR object resource reference")
        stream, length, offset, _reserved = struct.unpack("<4I", payload)
        if stream >= len(files):
            raise ValueError("Invalid native CDR object data stream")
        if stream not in streams:
            streams[stream] = archive.read("content/data/" + files[stream])
        data = streams[stream]
        if length < 20 or offset + length > len(data):
            raise ValueError("Native CDR object resource is outside its data stream")
        record = data[offset:offset + length]
        size, count, offsets_at, types_at, kind = struct.unpack_from("<5I", record)
        if kind != 32:
            continue
        if (size != length or not 1 <= count <= 256 or offsets_at < 20
                or offsets_at + 4 * (count + 1) > length or types_at < 20
                or types_at + 4 * count > length):
            raise ValueError("Invalid native CDR Mesh argument tables")
        offsets = struct.unpack_from(f"<{count + 1}I", record, offsets_at)
        types = struct.unpack_from(f"<{count}I", record, types_at)
        if (list(offsets) != sorted(offsets) or offsets[0] < types_at + 4 * count
                or offsets[-1] > length or types.count(100) != 1):
            raise ValueError("Invalid native CDR Mesh argument boundaries")
        index = types.index(100)
        result.append(decode_mesh_section(record[offsets[index]:offsets[index + 1]]))
    return result


def _riff_chunks(data, start, end, depth=0):
    if depth > 64:
        raise ValueError("Native CDR nesting exceeds the supported depth")
    cursor = start
    while cursor < end:
        if cursor + 8 > end:
            raise ValueError("Truncated native CDR RIFF header")
        tag = data[cursor:cursor + 4]
        size = struct.unpack_from("<I", data, cursor + 4)[0]
        stop = cursor + 8 + size
        if stop > end:
            raise ValueError("Native CDR RIFF chunk exceeds its container")
        if tag in (b"LIST", b"RIFF"):
            if size < 4:
                raise ValueError("Invalid native CDR RIFF list")
            yield from _riff_chunks(data, cursor + 12, stop, depth + 1)
        else:
            yield tag, data[cursor + 8:stop]
        cursor = stop + (size & 1)
    if cursor != end:
        raise ValueError("Invalid native CDR RIFF alignment")


def mesh_node_anchor(spline, row, column):
    """Locate a colored grid intersection among additional uncolored anchors."""
    found = [index for index, pair in enumerate(spline["native_index_pairs"]) if pair == [column, row]]
    if len(found) != 1 or found[0] % 3:
        raise ValueError("Native Mesh grid indices do not identify one cubic anchor")
    return found[0]


def decode_mesh_section(data: bytes) -> dict:
    """Decode a native Mesh resource, retaining every control point and color."""
    if not 16 <= len(data) <= 4_000_000:
        raise ValueError("Invalid native Mesh resource length")
    cursor = 0

    def take(size):
        nonlocal cursor
        if size < 0 or cursor + size > len(data):
            raise ValueError("Truncated native Mesh resource")
        result = data[cursor:cursor + size]
        cursor += size
        return result

    def unpack(fmt):
        return struct.unpack(fmt, take(struct.calcsize(fmt)))

    size, version, node_rows, node_columns = unpack("<4I")
    if size != len(data) or version != 150:
        raise ValueError("Unsupported native Mesh resource header")
    if not (2 <= node_rows <= 51 and 2 <= node_columns <= 51):
        raise ValueError("Unsupported native Mesh grid dimensions")

    def spline():
        curve_version, count = unpack("<2I")
        if (curve_version != 150 or count < 4 or (count - 1) % 3
                or count > (len(data) - cursor - 12) // 25):
            raise ValueError("Unsupported native Mesh spline topology")
        xy = unpack(f"<{2 * count}i")
        flags = list(take(count))
        indices = unpack(f"<{2 * count}i")
        knots = list(unpack(f"<{count}d"))
        if not all(math.isfinite(v) for v in knots):
            raise ValueError("Nonfinite native Mesh knot")
        return {
            "version": curve_version,
            "points_native": [list(xy[i:i + 2]) for i in range(0, len(xy), 2)],
            "point_flags": flags,
            "native_index_pairs": [list(indices[i:i + 2]) for i in range(0, len(indices), 2)],
            "knots": knots,
            "trailer": list(unpack("<3I")),
        }

    rows = [spline() for _ in range(node_rows)]
    columns = [spline() for _ in range(node_columns)]
    for axis, splines in (("rows", rows), ("columns", columns)):
        for index, curve in enumerate(splines):
            for point_index, pair in enumerate(curve["native_index_pairs"]):
                if pair == [-1, -1]:
                    continue
                column, row = pair
                if (point_index % 3 or not 0 <= row < node_rows or not 0 <= column < node_columns
                        or (row if axis == "rows" else column) != index):
                    raise ValueError("Unsupported native Mesh grid indices")
    matrix = list(unpack("<6d"))
    matrix_metadata = list(unpack("<3I"))
    if not all(math.isfinite(v) for v in matrix):
        raise ValueError("Nonfinite native Mesh affine frame")
    if matrix_metadata != [150, node_columns, node_rows]:
        raise ValueError("Native Mesh frame dimensions disagree with the grid")

    nodes = []
    for row in range(node_rows):
        for column in range(node_columns):
            point = rows[row]["points_native"][mesh_node_anchor(rows[row], row, column)]
            if point != columns[column]["points_native"][mesh_node_anchor(columns[column], row, column)]:
                raise ValueError("Native Mesh row and column anchors disagree")
            record_size, = unpack("<I")
            if record_size not in (43, 304):
                raise ValueError("Unsupported native Mesh node color record length")
            record = take(record_size)
            color = _decode_node_color(record)
            nodes.append({
                "index": row * node_columns + column,
                "row": row,
                "column": column,
                "position_native": point,
                "position_local_mm": [coordinate / 10000 for coordinate in point],
                "color": color,
            })
    trailer = list(unpack("<3I"))
    if cursor != len(data):
        raise ValueError("Unexpected trailing native Mesh resource data")
    return {
        "profile": ("cdr_mesh_v150_rectangular"
                    if all(len(curve["points_native"]) == 3 * (node_columns - 1) + 1 for curve in rows)
                    and all(len(curve["points_native"]) == 3 * (node_rows - 1) + 1 for curve in columns)
                    else "cdr_mesh_v150_indexed_grid"),
        "grid": {"columns": node_columns - 1, "rows": node_rows - 1,
                 "node_columns": node_columns, "node_rows": node_rows},
        "coordinate_unit_mm": 0.0001,
        "matrix": matrix,
        "matrix_metadata": matrix_metadata,
        "splines": {"rows": rows, "columns": columns},
        "nodes": nodes,
        "trailer": trailer,
        "resource": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
    }


def _decode_node_color(record):
    native_type = record[0]
    result = {"native_type": native_type, "raw_hex": record.hex()}
    if native_type == 1 and len(record) == 43:
        model = struct.unpack_from("<H", record, 5)[0]
        result.update(native_model=model, palette_guid_bytes=record[22:38].hex(),
                      opacity=1.0, transparency=0.0, alpha_u8=255)
        if model == 5:
            result.update(kind="rgb", rgb=list(reversed(record[13:16])))
        elif model == 3:
            result.update(kind="cmyk", cmyk_u8=list(record[13:17]))
        else:
            raise ValueError(f"Unsupported native Mesh solid color model {model}")
    elif native_type == 2 and len(record) == 304:
        red, green, blue, alpha = struct.unpack_from("<4I", record, 17)
        if max(red, green, blue, alpha) > 255:
            raise ValueError("Invalid native Mesh RGBA component")
        result.update(kind="rgba", rgb=[red, green, blue], alpha_u8=alpha,
                      opacity=alpha / 255, transparency=(255 - alpha) / 255)
    else:
        raise ValueError(f"Unsupported native Mesh color record type {native_type}")
    return result
