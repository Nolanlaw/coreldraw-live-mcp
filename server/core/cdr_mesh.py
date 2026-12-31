"""Independent decoding of native v21 Mesh geometry and node color resources.

The v150 rectangular-grid layout is derived from controlled native CDRs. No
Corel process or rendering is involved. Unknown layouts fail explicitly; raw
flags, knots, color records and the complete resource digest remain available.
"""
from functools import lru_cache
import hashlib
import math
import struct
import sys
import unicodedata
import zipfile


_U32_4 = struct.Struct("<4I")
_U32_2 = struct.Struct("<2I")
_U32_3 = struct.Struct("<3I")
_F64_6 = struct.Struct("<6d")
_U16_1 = struct.Struct("<H")
_RGBA_4I = _REFERENCE = _U32_4
_CHUNK_HEADER = struct.Struct("<4sI")
_FOURCC = struct.Struct("<4s")
_HEADER = struct.Struct("<5I")
_SIZE = struct.Struct("<I")


@lru_cache(maxsize=64)
def _array_struct(code, count):
    return struct.Struct(f"<{count}{code}")


def _numbers(view, code, count):
    if sys.byteorder == "little":
        return view.cast(code)
    return _array_struct(code, count).unpack(view)


def _walk_riff(data, start, end, path=()):
    """Container offsets disambiguate sibling LISTs with identical FourCCs."""
    if len(path) > 64:
        raise ValueError("Native CDR nesting exceeds the supported depth")
    if not isinstance(data, memoryview):
        data = memoryview(data)
    cursor = start
    while cursor < end:
        if cursor + 8 > end:
            raise ValueError("Truncated native CDR RIFF header")
        tag, size = _CHUNK_HEADER.unpack_from(data, cursor)
        stop = cursor + 8 + size
        if stop > end:
            raise ValueError("Native CDR RIFF chunk exceeds its container")
        if tag in (b"LIST", b"RIFF"):
            if size < 4:
                raise ValueError("Invalid native CDR RIFF list")
            entry = (cursor, tag, _FOURCC.unpack_from(data, cursor + 8)[0])
            yield from _walk_riff(data, cursor + 12, stop, path + (entry,))
        else:
            yield tag, data[cursor + 8:stop], cursor + 8, path
        cursor = stop + (size & 1)
    if cursor != end:
        raise ValueError("Invalid native CDR RIFF alignment")


def _resource_table(record):
    size, count, offsets_at, types_at, kind = _HEADER.unpack_from(record)
    if (size != len(record) or not 1 <= count <= 256 or offsets_at < 20
            or offsets_at + 4 * (count + 1) > types_at or types_at + 4 * count > size):
        raise ValueError("Invalid native CDR object argument tables")
    offsets = _array_struct("I", count + 1).unpack_from(record, offsets_at)
    types = _array_struct("I", count).unpack_from(record, types_at)
    if (offsets[0] < types_at + 4 * count or offsets[-1] > size
            or any(a >= b for a, b in zip(offsets, offsets[1:]))
            or (kind == 32 and types.count(100) != 1)):
        raise ValueError("Invalid native CDR object argument boundaries")
    return offsets_at, offsets, types, kind


_BUFFER_LIMIT = 8 * 1024 * 1024
_SUPPORTED_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}


def _check_compression(archive):
    for item in archive.infolist():
        if item.compress_type not in _SUPPORTED_METHODS:
            raise ValueError(f"Unsupported ZIP compression method {item.compress_type} for {item.filename}")


def _member_buffer(archive, member):
    """Bound allocations before decompressing, including invalid RIFF roots."""
    size = archive.getinfo(member).file_size
    root = member == "content/root.dat"
    if size > _BUFFER_LIMIT:
        kind = "RIFF container" if root else "data stream"
        raise ValueError(f"Native CDR {kind} exceeds buffer budget: {member}")
    data = bytearray()
    with archive.open(member) as source:
        if root:
            data.extend(source.read(12))
            if (len(data) != 12 or data[:4] != b"RIFF" or data[8:] != b"CDRM"
                    or _SIZE.unpack_from(data, 4)[0] + 8 != size):
                raise ValueError("Unsupported native CDR RIFF container")
        while block := source.read(65536):
            data.extend(block)
    if len(data) != size:
        raise ValueError(f"Truncated native CDR member: {member}")
    return data


def _object_slices(archive, member, intervals):
    """Keep only LODA ranges of a large stream, draining the rest for ZIP CRC."""
    def consume(length, target=None):
        while length:
            block = source.read(min(length, 65536))
            if not block:
                raise ValueError("Truncated native CDR data stream")
            if target is not None:
                target.extend(block)
            length -= len(block)

    records = {}
    with archive.open(member) as source:
        for start, length in sorted(intervals):
            consume(start - source.tell())
            records[start] = bytearray()
            consume(length, records[start])
        consume(archive.getinfo(member).file_size - source.tell())
    return records


def _read_container(archive, *, objects_only=False):
    members = set(archive.namelist())
    if len(members) != len(archive.infolist()):
        raise ValueError("Duplicate native CDR archive member names")
    if not {"content/root.dat", "content/dataFileList.dat"} <= members:
        raise ValueError("Unsupported native CDR container (missing root.dat or dataFileList.dat)")
    _check_compression(archive)
    root = _member_buffer(archive, "content/root.dat")
    files = _member_buffer(archive, "content/dataFileList.dat").decode("utf8").splitlines()
    normalized = set()
    for name in files:
        key = unicodedata.normalize("NFC", name).casefold().rstrip(" .")
        if not key or any(c in name for c in "/\\:\x00"):
            raise ValueError("Invalid native CDR data stream list")
        if key in normalized:
            raise ValueError("Duplicate native CDR data stream filename")
        normalized.add(key)
    if not files:
        raise ValueError("Invalid native CDR data stream list")

    # v16+ redirects every external 16-byte chunk, including ftil and trfd.
    # Each stream index now denotes a unique physical archive member.
    object_ranges, refs, ranges = {}, [], {}
    for tag, payload, position, path in _walk_riff(memoryview(root), 12, len(root)):
        if len(payload) != 16:
            if tag in (b"loda", b"vrsn", b"fver"):
                raise ValueError("Unsupported native CDR resource reference")
            continue
        stream, length, offset, reserved = _REFERENCE.unpack_from(payload)
        if stream == 0xffffffff:
            if tag == b"loda":
                raise ValueError("Unsupported inline native CDR object")
            if tag in (b"vrsn", b"fver") and (length < 2 or length > 8 or offset & 0xffff != 2100):
                raise ValueError("Unsupported native CDR version")
            continue
        if stream >= len(files) or tag in (b"vrsn", b"fver"):
            raise ValueError("Invalid native CDR external data stream index or version")
        member = "content/data/" + files[stream]
        if member not in members:
            raise ValueError(f"Missing native CDR stream: {member}")
        if offset + length > archive.getinfo(member).file_size or (tag == b"loda" and length < 20):
            raise ValueError("Native CDR external resource exceeds its stream or is truncated")
        if tag == b"loda" or (tag, length) in {(b"bbox", 16), (b"obbx", 32)}:
            object_ranges.setdefault(stream, []).append((offset, length))
        ranges.setdefault(stream, []).append((offset, offset + length))
        refs.append(dict(tag=tag, stream=stream, length=length, offset=offset,
                         reserved=reserved, payload_offset=position, path=path))
    for intervals in ranges.values():
        intervals.sort()
        if any(a[1] > b[0] for a, b in zip(intervals, intervals[1:])):
            raise ValueError("Ambiguous overlapping native CDR resource references")
    # A referenced bitmap or the unused tail of a master page can dwarf the mesh.
    return root, files, _read_streams(archive, files, ranges, object_ranges, objects_only), refs


def _read_streams(archive, files, ranges, object_ranges, objects_only):
    streams = {}
    budget = _BUFFER_LIMIT
    for i in ranges:
        member = "content/data/" + files[i]
        size = archive.getinfo(member).file_size
        sliced = objects_only and size > 65536
        intervals = object_ranges.get(i, ())
        budget -= sum(length for _, length in intervals) if sliced else size
        if budget < 0:
            raise ValueError("Native CDR object data exceeds buffer budget")
        if sliced:
            streams[i] = _object_slices(archive, member, intervals)
        else:
            streams[i] = _member_buffer(archive, member)
    return streams


def _objects(streams, refs):
    for ref in refs:
        if ref["tag"] == b"loda":
            start = ref["offset"]
            stream = streams[ref["stream"]]
            record = (memoryview(stream[start]) if isinstance(stream, dict)
                      else memoryview(stream)[start:start + ref["length"]])
            yield ref, record, _resource_table(record)


def read_mesh_sections(archive) -> list[dict]:
    """Follow validated resource references in an opened v21 CDR ZIP."""
    _, _, streams, refs = _read_container(archive, objects_only=True)
    result = []
    for _, record, (_, offsets, types, kind) in _objects(streams, refs):
        if kind == 32:
            i = types.index(100)
            result.append(decode_mesh_section(record[offsets[i]:offsets[i + 1]]))
    return result


def mesh_node_anchor(spline, row, column):
    """Locate a colored grid intersection among additional uncolored anchors."""
    found = [index for index, pair in enumerate(spline["native_index_pairs"]) if pair == [column, row]]
    if len(found) != 1 or found[0] % 3:
        raise ValueError("Native Mesh grid indices do not identify one cubic anchor")
    return found[0]


def _spline_anchors(pairs, fixed, is_row, size):
    """Index all intersections of one spline, including nonrectangular grids."""
    anchors = [None] * size
    for point, (column, row) in enumerate(pairs):
        if column == -1 and row == -1:
            continue
        position = column if is_row else row
        if point % 3 or not 0 <= position < size or (row if is_row else column) != fixed:
            raise ValueError("Unsupported native Mesh grid indices")
        if anchors[position] is not None:
            raise ValueError("Native Mesh grid indices do not identify one cubic anchor")
        anchors[position] = point
    if None in anchors:
        raise ValueError("Native Mesh grid indices do not identify one cubic anchor")
    return anchors


def decode_mesh_section(data: bytes) -> dict:
    """Decode a native Mesh resource, retaining every control point and color."""
    if not 16 <= len(data) <= 4_000_000:
        raise ValueError("Invalid native Mesh resource length")
    data = memoryview(data).cast("B")
    cursor = 0

    def take(size):
        nonlocal cursor
        if size < 0 or cursor + size > len(data):
            raise ValueError("Truncated native Mesh resource")
        result = data[cursor:cursor + size]
        cursor += size
        return result

    def unpack(layout):
        nonlocal cursor
        if cursor + layout.size > len(data):
            raise ValueError("Truncated native Mesh resource")
        values = layout.unpack_from(data, cursor)
        cursor += layout.size
        return values

    size, version, node_rows, node_columns = unpack(_U32_4)
    if size != len(data) or version != 150:
        raise ValueError("Unsupported native Mesh resource header")
    if not (2 <= node_rows <= 51 and 2 <= node_columns <= 51):
        raise ValueError("Unsupported native Mesh grid dimensions")

    def spline():
        curve_version, count = unpack(_U32_2)
        if (curve_version != 150 or count < 4 or (count - 1) % 3
                or count > (len(data) - cursor - 12) // 25):
            raise ValueError("Unsupported native Mesh spline topology")
        # Only the public lists are materialized. Native arrays stay as views.
        xy = iter(_numbers(take(8 * count), "i", 2 * count))
        flags = take(count).tolist()
        indices = iter(_numbers(take(8 * count), "i", 2 * count))
        knots = list(_numbers(take(8 * count), "d", count))
        if not all(map(math.isfinite, knots)):
            raise ValueError("Nonfinite native Mesh knot")
        return {
            "version": curve_version,
            "points_native": [[x, y] for x, y in zip(xy, xy)],
            "point_flags": flags,
            "native_index_pairs": [[c, r] for c, r in zip(indices, indices)],
            "knots": knots,
            "trailer": list(unpack(_U32_3)),
        }

    rows = [spline() for _ in range(node_rows)]
    columns = [spline() for _ in range(node_columns)]
    row_anchors = [_spline_anchors(curve["native_index_pairs"], i, True, node_columns)
                   for i, curve in enumerate(rows)]
    column_anchors = [_spline_anchors(curve["native_index_pairs"], i, False, node_rows)
                      for i, curve in enumerate(columns)]
    matrix = list(unpack(_F64_6))
    matrix_metadata = list(unpack(_U32_3))
    if not all(map(math.isfinite, matrix)):
        raise ValueError("Nonfinite native Mesh affine frame")
    if matrix_metadata != [150, node_columns, node_rows]:
        raise ValueError("Native Mesh frame dimensions disagree with the grid")

    nodes = []
    for row in range(node_rows):
        for column in range(node_columns):
            point = rows[row]["points_native"][row_anchors[row][column]]
            if point != columns[column]["points_native"][column_anchors[column][row]]:
                raise ValueError("Native Mesh row and column anchors disagree")
            record_size, = unpack(_SIZE)
            if record_size not in (43, 304):
                raise ValueError("Unsupported native Mesh node color record length")
            record = take(record_size)
            color = _decode_node_color(record)
            nodes.append({
                "index": row * node_columns + column,
                "row": row,
                "column": column,
                "position_native": point,
                "position_local_mm": [point[0] / 10000, point[1] / 10000],
                "color": color,
            })
    trailer = list(unpack(_U32_3))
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


def _color_components(record):
    """Validate the native color payload on both encode and decode."""
    if record[0] == 1 and len(record) == 43:
        model, = _U16_1.unpack_from(record, 5)
        if model not in (3, 5):
            raise ValueError(f"Unsupported native Mesh solid color model {model}")
        return model
    if record[0] == 2 and len(record) == 304:
        rgba = _RGBA_4I.unpack_from(record, 17)
        if max(rgba) > 255:
            raise ValueError("Invalid native Mesh RGBA component")
        return rgba
    raise ValueError(f"Unsupported native Mesh color record type {record[0]}")


def _decode_node_color(record):
    components = _color_components(record)
    raw = record.hex()
    if record[0] == 1:
        result = {"native_type": 1, "raw_hex": raw, "native_model": components,
                  "palette_guid_bytes": raw[44:76], "opacity": 1.0, "transparency": 0.0, "alpha_u8": 255}
        if components == 5:
            result["kind"] = "rgb"
            result["rgb"] = [record[15], record[14], record[13]]
        else:
            result["kind"] = "cmyk"
            result["cmyk_u8"] = list(record[13:17])
        return result
    red, green, blue, alpha = components
    return {"native_type": 2, "raw_hex": raw, "kind": "rgba", "rgb": [red, green, blue],
            "alpha_u8": alpha, "opacity": alpha / 255, "transparency": (255 - alpha) / 255}
