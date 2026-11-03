"""Native v21 Mesh section encoding and isolated CDR container rewriting.

Provides exact round-trip inverse encoding for native rectangular Mesh sections
and safe rewriting of CDR archives containing an isolated native Mesh.
Preserves all native control points, knots, selection flags, matrix frame,
raw node color records, unrelated ZIP members, and non-target bytes.
"""
import copy
import hashlib
import math
from pathlib import Path
import struct
import zipfile

from core.cdr_mesh import decode_mesh_section,mesh_node_anchor


def encode_mesh_section(mesh: dict) -> bytes:
    """Encode a native Mesh dictionary into raw section bytes.

    Exact inverse of core.cdr_mesh.decode_mesh_section. Preserves all control
    points, knots, point flags, index pairs, affine matrix, raw node color
    records, and trailers. Validated with decode_mesh_section.
    """
    if not isinstance(mesh, dict):
        raise TypeError("mesh must be a dict")

    grid = mesh.get("grid")
    if not isinstance(grid, dict):
        raise ValueError("mesh['grid'] must be a dict")
    node_rows = grid.get("node_rows")
    node_columns = grid.get("node_columns")
    if not (isinstance(node_rows, int) and isinstance(node_columns, int)):
        raise ValueError("node_rows and node_columns must be integers")
    if not (2 <= node_rows <= 51 and 2 <= node_columns <= 51):
        raise ValueError("Unsupported native Mesh grid dimensions")

    splines = mesh.get("splines")
    if not isinstance(splines, dict):
        raise ValueError("mesh['splines'] must be a dict")
    rows = splines.get("rows")
    columns = splines.get("columns")
    if not (isinstance(rows, list) and isinstance(columns, list)):
        raise ValueError("splines['rows'] and splines['columns'] must be lists")
    if len(rows) != node_rows:
        raise ValueError(f"Expected {node_rows} row splines, got {len(rows)}")
    if len(columns) != node_columns:
        raise ValueError(f"Expected {node_columns} column splines, got {len(columns)}")

    def _encode_spline(spline_dict, expected_points):
        if not isinstance(spline_dict, dict):
            raise ValueError("Spline item must be a dict")
        curve_version = spline_dict["version"]
        if curve_version != 150:
            raise ValueError("Unsupported native Mesh spline version")

        pts = spline_dict.get("points_native")
        if not isinstance(pts, list) or len(pts) != expected_points:
            raise ValueError(
                f"Expected {expected_points} spline points, got {len(pts) if isinstance(pts, list) else pts}"
            )

        flags = spline_dict.get("point_flags")
        if not isinstance(flags, (list, bytes, bytearray)) or len(flags) != expected_points:
            raise ValueError("Spline point_flags count mismatch")

        indices = spline_dict.get("native_index_pairs")
        if not isinstance(indices, list) or len(indices) != expected_points:
            raise ValueError("Spline native_index_pairs count mismatch")

        knots = spline_dict.get("knots")
        if not isinstance(knots, list) or len(knots) != expected_points:
            raise ValueError("Spline knots count mismatch")
        if not all(math.isfinite(v) for v in knots):
            raise ValueError("Nonfinite native Mesh knot")

        trailer = spline_dict.get("trailer")
        if not isinstance(trailer, list) or len(trailer) != 3:
            raise ValueError("Spline trailer must have 3 uint32 elements")

        header = struct.pack("<2I", curve_version, expected_points)
        xy_flat = [coord for pt in pts for coord in pt]
        if len(xy_flat) != 2 * expected_points:
            raise ValueError("Each point in points_native must contain 2 integer coordinates")
        xy_bytes = struct.pack(f"<{2 * expected_points}i", *xy_flat)
        flags_bytes = bytes(flags)
        idx_flat = [idx for pair in indices for idx in pair]
        if len(idx_flat) != 2 * expected_points:
            raise ValueError("Each pair in native_index_pairs must contain 2 integer indices")
        indices_bytes = struct.pack(f"<{2 * expected_points}i", *idx_flat)
        knots_bytes = struct.pack(f"<{expected_points}d", *knots)
        trailer_bytes = struct.pack("<3I", *trailer)

        return header + xy_bytes + flags_bytes + indices_bytes + knots_bytes + trailer_bytes

    spline_rows = [_encode_spline(r, len(r["points_native"])) for r in rows]

    spline_cols = [_encode_spline(c, len(c["points_native"])) for c in columns]

    matrix = mesh.get("matrix")
    if not isinstance(matrix, list) or len(matrix) != 6 or not all(math.isfinite(v) for v in matrix):
        raise ValueError("Nonfinite native Mesh affine frame")
    matrix_bytes = struct.pack("<6d", *matrix)

    matrix_metadata = mesh["matrix_metadata"]
    if not isinstance(matrix_metadata, list) or len(matrix_metadata) != 3:
        raise ValueError("Invalid native Mesh matrix metadata")
    if matrix_metadata != [150, node_columns, node_rows]:
        raise ValueError("Native Mesh frame dimensions disagree with the grid")
    matrix_meta_bytes = struct.pack("<3I", *matrix_metadata)

    nodes = mesh.get("nodes")
    if not isinstance(nodes, list) or len(nodes) != node_rows * node_columns:
        raise ValueError(
            f"Expected {node_rows * node_columns} nodes, got {len(nodes) if isinstance(nodes, list) else nodes}"
        )

    node_map = {}
    for n in nodes:
        if isinstance(n, dict) and "row" in n and "column" in n:
            node_map[(n["row"], n["column"])] = n

    node_parts = []
    for r in range(node_rows):
        for c in range(node_columns):
            row_anchor = rows[r]["points_native"][mesh_node_anchor(rows[r], r, c)]
            col_anchor = columns[c]["points_native"][mesh_node_anchor(columns[c], r, c)]
            if row_anchor != col_anchor:
                raise ValueError("Native Mesh row and column anchors disagree")

            n = node_map.get((r, c))
            if n is None:
                n = nodes[r * node_columns + c]

            color = n.get("color")
            if isinstance(color, (bytes, bytearray)):
                raw_rec = bytes(color)
            elif isinstance(color, dict):
                if "raw_hex" in color:
                    raw_rec = bytes.fromhex(color["raw_hex"])
                elif "raw_bytes" in color:
                    raw_rec = bytes(color["raw_bytes"])
                else:
                    raise ValueError(f"Node ({r}, {c}) color missing raw record")
            else:
                raise ValueError(f"Unsupported node ({r}, {c}) color representation")

            if len(raw_rec) not in (43, 304):
                raise ValueError(f"Unsupported native Mesh node color record length: {len(raw_rec)}")

            node_parts.append(struct.pack("<I", len(raw_rec)) + raw_rec)

    trailer = mesh["trailer"]
    if not isinstance(trailer, list) or len(trailer) != 3:
        raise ValueError("Invalid native Mesh trailer")
    trailer_bytes = struct.pack("<3I", *trailer)

    body = (
        b"".join(spline_rows)
        + b"".join(spline_cols)
        + matrix_bytes
        + matrix_meta_bytes
        + b"".join(node_parts)
        + trailer_bytes
    )
    total_size = 16 + len(body)
    header = struct.pack("<4I", total_size, 150, node_rows, node_columns)
    encoded = header + body

    # Validate output with the supplied native decoder
    decode_mesh_section(encoded)

    return encoded


def rewrite_single_mesh_cdr(source_path, destination_path, mesh_payload: bytes, *, geometry_bounds=None) -> dict:
    """Rewrite a single native Mesh in an isolated CDR archive.

    The source archive must contain exactly one isolated native Mesh and no
    other native shapes. Preserves unrelated ZIP members and non-target bytes,
    corrects the object record argument tables, and updates root.dat loda
    stream length and offset references.
    """
    src = Path(source_path).resolve()
    dst = Path(destination_path).resolve()

    if not src.is_file():
        raise FileNotFoundError(f"Source CDR file not found: {source_path}")
    if src == dst:
        raise ValueError(
            f"Source and destination must be distinct paths (source overwrite identity rejected: {src})"
        )
    if dst.exists():
        raise FileExistsError(f"Destination CDR already exists: {dst}")

    if not isinstance(mesh_payload, (bytes, bytearray)):
        raise TypeError("mesh_payload must be bytes or bytearray")
    mesh_payload = bytes(mesh_payload)

    # Pre-validate mesh_payload with decoder
    decode_mesh_section(mesh_payload)

    if not zipfile.is_zipfile(src):
        raise ValueError(f"Source file is not a valid ZIP archive: {source_path}")

    with zipfile.ZipFile(src, "r") as archive:
        namelist = set(archive.namelist())
        if len(namelist) != len(archive.infolist()):
            raise ValueError("Duplicate native CDR archive member names")
        if "content/root.dat" not in namelist or "content/dataFileList.dat" not in namelist:
            raise ValueError("Unsupported native CDR container (missing root.dat or dataFileList.dat)")

        root_data = bytearray(archive.read("content/root.dat"))
        files_raw = archive.read("content/dataFileList.dat").decode("utf8")
        files = files_raw.splitlines()

        if (len(root_data) < 12 or root_data[:4] != b"RIFF" or not root_data[8:12].startswith(b"CDR")
                or struct.unpack_from("<I", root_data, 4)[0] + 8 != len(root_data)):
            raise ValueError("Unsupported native CDR RIFF container")
        if not files or any(not name or "/" in name or "\\" in name or name in (".", "..") for name in files):
            raise ValueError("Invalid native CDR data stream list")

        # Format reference: libcdr CDRParser::_redirectX6Chunk, MPL-2.0,
        # https://github.com/LibreOffice/libcdr/blob/master/src/lib/CDRParser.cpp
        # For v16+ all 16-byte chunks redirect to stream/length/offset, or use
        # 0xffffffff for inline data. Apply that format to every reference,
        # including ftil/trfd; moving only loda corrupts fill/transformation data.
        references = []
        streams = {}
        for tag, payload, payload_offset in _iter_riff_chunks(root_data, 12, len(root_data)):
            if len(payload) != 16:
                if tag == b"loda":
                    raise ValueError("Unsupported native CDR object resource reference")
                continue
            stream, length, offset, reserved = struct.unpack("<4I", payload)
            if stream == 0xffffffff:
                continue
            if stream >= len(files):
                raise ValueError("Invalid native CDR external data stream index")
            if stream not in streams:
                member = "content/data/" + files[stream]
                if member not in namelist:
                    raise ValueError(f"Missing native CDR stream: {member}")
                streams[stream] = bytearray(archive.read(member))
            if offset + length > len(streams[stream]):
                raise ValueError("Native CDR external resource exceeds its stream")
            references.append({
                "tag": tag,
                "stream": stream,
                "length": length,
                "offset": offset,
                "reserved": reserved,
                "payload_offset": payload_offset,
            })

        loda_chunks = [reference for reference in references if reference["tag"] == b"loda"]
        mesh_targets = []
        other_shapes = []

        for c in loda_chunks:
            s_idx = c["stream"]
            if s_idx not in streams:
                member_name = "content/data/" + files[s_idx]
                if member_name not in namelist:
                    raise ValueError(f"Missing data stream member: {member_name}")
                streams[s_idx] = bytearray(archive.read(member_name))
            data = streams[s_idx]
            offset = c["offset"]
            length = c["length"]
            if length < 20 or offset + length > len(data):
                raise ValueError("Native CDR object resource is outside its data stream")
            record = data[offset:offset + length]
            size, count, offsets_at, types_at, kind = struct.unpack_from("<5I", record)
            if kind == 32:
                mesh_targets.append((c, record))
            elif kind not in (0, 11, 12, 17):
                other_shapes.append((c, kind))

        if other_shapes:
            kinds = [k for _, k in other_shapes]
            raise ValueError(
                f"Source CDR contains non-mesh shapes (kinds: {kinds}); expected isolated Mesh only"
            )
        if len(mesh_targets) == 0:
            raise ValueError("Source CDR contains no native Mesh (kind 32)")
        if len(mesh_targets) > 1:
            raise ValueError(
                f"Source CDR contains {len(mesh_targets)} native Meshes; expected exactly one isolated Mesh"
            )

        target_loda, record = mesh_targets[0]
        mesh_stream = target_loda["stream"]
        mesh_stream_name = files[mesh_stream]
        mesh_offset = target_loda["offset"]
        mesh_length = target_loda["length"]
        stream_data = streams[mesh_stream]
        for reference in references:
            if reference is target_loda or reference["stream"] != mesh_stream:
                continue
            if (reference["offset"] < mesh_offset + mesh_length
                    and reference["offset"] + reference["length"] > mesh_offset):
                raise ValueError("Ambiguous overlapping native Mesh resource references")
        geometry_update = (_update_mesh_bounds(stream_data, references, target_loda, geometry_bounds)
                           if geometry_bounds is not None else None)

        size, count, offsets_at, types_at, kind = struct.unpack_from("<5I", record)
        if (size != mesh_length or not 1 <= count <= 256 or offsets_at < 20
                or offsets_at + 4 * (count + 1) > mesh_length or types_at < 20
                or types_at + 4 * count > mesh_length):
            raise ValueError("Invalid native CDR Mesh argument tables")
        offsets = list(struct.unpack_from(f"<{count + 1}I", record, offsets_at))
        types = list(struct.unpack_from(f"<{count}I", record, types_at))
        if (offsets != sorted(offsets) or offsets[0] < types_at + 4 * count
                or offsets[-1] > mesh_length or types.count(100) != 1):
            raise ValueError("Invalid native CDR Mesh argument boundaries")

        arg_idx = types.index(100)
        old_mesh_start = offsets[arg_idx]
        old_mesh_end = offsets[arg_idx + 1]
        old_mesh_bytes = bytes(record[old_mesh_start:old_mesh_end])
        old_mesh_sha256 = hashlib.sha256(old_mesh_bytes).hexdigest()

        delta = len(mesh_payload) - len(old_mesh_bytes)
        new_record_size = mesh_length + delta
        new_offsets = [off if i <= arg_idx else off + delta for i, off in enumerate(offsets)]

        new_header = bytearray(record[:offsets[0]])
        struct.pack_into("<I", new_header, 0, new_record_size)
        struct.pack_into(f"<{count + 1}I", new_header, offsets_at, *new_offsets)

        new_record = (
            bytes(new_header)
            + record[offsets[0]:old_mesh_start]
            + mesh_payload
            + record[old_mesh_end:mesh_length]
        )
        if len(new_record) != new_record_size:
            raise ValueError("Recomputed mesh record size mismatch")

        new_stream = (
            stream_data[:mesh_offset]
            + new_record
            + stream_data[mesh_offset + mesh_length:]
        )
        streams[mesh_stream] = new_stream

        shifted_loda_count = 0
        shifted_reference_count = 0
        for c in references:
            if c["stream"] == mesh_stream:
                p_off = c["payload_offset"]
                if c is target_loda:
                    struct.pack_into("<I", root_data, p_off + 4, new_record_size)
                elif c["offset"] >= mesh_offset + mesh_length:
                    new_off = c["offset"] + delta
                    struct.pack_into("<I", root_data, p_off + 8, new_off)
                    shifted_reference_count += 1
                    if c["tag"] == b"loda":
                        shifted_loda_count += 1

        dst.parent.mkdir(parents=True, exist_ok=True)
        target_member = "content/data/" + mesh_stream_name

        with zipfile.ZipFile(dst, "x") as out_zip:
            out_zip.comment = archive.comment
            for item in archive.infolist():
                zinfo = copy.copy(item)
                if item.filename == "content/root.dat":
                    out_zip.writestr(zinfo, bytes(root_data))
                elif item.filename == target_member:
                    out_zip.writestr(zinfo, bytes(streams[mesh_stream]))
                else:
                    out_zip.writestr(zinfo, archive.read(item.filename))

    return {
        "source": str(src),
        "destination": str(dst),
        "stream_name": mesh_stream_name,
        "stream_index": mesh_stream,
        "old_resource_bytes": len(old_mesh_bytes),
        "new_resource_bytes": len(mesh_payload),
        "old_resource_sha256": old_mesh_sha256,
        "new_resource_sha256": hashlib.sha256(mesh_payload).hexdigest(),
        "delta": delta,
        "record_offset": mesh_offset,
        "old_record_size": mesh_length,
        "new_record_size": new_record_size,
        "shifted_loda_count": shifted_loda_count,
        "shifted_reference_count": shifted_reference_count,
        "geometry_bounds_update": geometry_update,
    }


def _update_mesh_bounds(data, references, target, requested):
    """Update the native geometry and outline cache rectangles, not the page.

    Controlled native UI gold shows bbox = [left,top,right,bottom] and obbx =
    bbox followed by its outline-inclusive rectangle. The isolated document's
    ancestor caches can share the same extents. Preserve their exact individual
    outline padding while updating caches belonging to this single Mesh stream.
    """
    before, after = requested.get("before"), requested.get("after")
    for box in (before, after):
        if (not isinstance(box, (list, tuple)) or len(box) != 4
                or any(type(value) is not int or not -(2 ** 31) <= value < 2 ** 31 for value in box)
                or box[0] > box[2] or box[3] > box[1]):
            raise ValueError("Invalid native Mesh geometry bounds")
    candidates = [ref for ref in references if ref["stream"] == target["stream"]
                  and ref["tag"] == b"bbox" and ref["length"] == 16
                  and ref["payload_offset"] < target["payload_offset"]]
    if not candidates:
        raise ValueError("Native Mesh bounds reference is unavailable")
    nearest = max(candidates, key=lambda ref: ref["payload_offset"])
    old = list(struct.unpack_from("<4i", data, nearest["offset"]))
    if any(abs(a - b) > 1 for a, b in zip(old, before)):
        raise ValueError("Native Mesh bounds do not match the verified outer-curve frame")
    if list(before) == list(after):
        return {"before": old, "after": old, "bbox_references": 0, "obbx_references": 0}
    bbox_count, obbx_count = 0, 0
    for ref in references:
        if ref["stream"] != target["stream"]:
            continue
        offset = ref["offset"]
        if ref["tag"] == b"bbox" and ref["length"] == 16:
            if list(struct.unpack_from("<4i", data, offset)) == old:
                struct.pack_into("<4i", data, offset, *after)
                bbox_count += 1
        elif ref["tag"] == b"obbx" and ref["length"] == 32:
            values = list(struct.unpack_from("<8i", data, offset))
            if values[:4] == old:
                expanded = [values[index + 4] + after[index] - old[index] for index in range(4)]
                if any(not -(2 ** 31) <= value < 2 ** 31 for value in expanded):
                    raise ValueError("Native outline bounds exceed signed coordinates")
                struct.pack_into("<8i", data, offset, *after, *expanded)
                obbx_count += 1
    if not bbox_count or not obbx_count:
        raise ValueError("Native Mesh bounds cache layout is unsupported")
    return {"before": old, "after": list(after), "bbox_references": bbox_count,
            "obbx_references": obbx_count}


def _iter_riff_chunks(data, start, end, depth=0):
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
            yield from _iter_riff_chunks(data, cursor + 12, stop, depth + 1)
        else:
            yield tag, data[cursor + 8:stop], cursor + 8
        cursor = stop + (size & 1)
    if cursor != end:
        raise ValueError("Invalid native CDR RIFF alignment")
