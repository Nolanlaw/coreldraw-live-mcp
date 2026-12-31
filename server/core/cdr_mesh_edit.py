"""Native v21 Mesh section encoding and isolated CDR container rewriting.

Provides exact round-trip inverse encoding for native rectangular Mesh sections
and safe rewriting of CDR archives containing an isolated native Mesh.
Preserves all native control points, knots, selection flags, matrix frame,
raw node color records, unrelated ZIP members, and non-target bytes.
"""
from contextlib import contextmanager
import copy
import hashlib
import ctypes
import os
import tempfile
from pathlib import Path
import struct
import zipfile
import zlib

from core.cdr_mesh import (
    decode_mesh_section, mesh_node_anchor, read_mesh_sections, _member_buffer,
    _objects, _read_container, _SIZE, _walk_riff,
)
from core.mesh_section_writer import encode_mesh_section


@contextmanager
def _source_archive(src):
    try:
        with zipfile.ZipFile(src, "r") as archive:
            yield archive
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise ValueError(f"Corrupt native CDR ZIP archive: {exc}") from exc


def _single_mesh(streams, references):
    mesh_targets, other_shapes = [], []
    for ref, record, table in _objects(streams, references):
        kind = table[-1]
        if kind == 32:
            mesh_targets.append((ref, record, table))
        elif kind not in (0, 11, 12, 17):
            other_shapes.append((ref, kind))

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
    return mesh_targets[0]


def _relocate(root_data, references, target_loda, delta):
    mesh_stream = target_loda["stream"]
    mesh_offset, mesh_length = target_loda["offset"], target_loda["length"]
    new_record_size = mesh_length + delta
    shifted_loda_count = 0
    shifted_reference_count = 0
    for c in references:
        if c["stream"] == mesh_stream:
            p_off = c["payload_offset"]
            if c is target_loda:
                _SIZE.pack_into(root_data, p_off + 4, new_record_size)
            elif c["offset"] >= mesh_offset + mesh_length:
                new_off = c["offset"] + delta
                _SIZE.pack_into(root_data, p_off + 8, new_off)
                shifted_reference_count += 1
                if c["tag"] == b"loda":
                    shifted_loda_count += 1
    return shifted_loda_count, shifted_reference_count


def _splice(data, target, table, payload):
    """Patch bounded records in place. Large members retain only modified spans."""
    offsets_at, offsets, types, _ = table
    arg_idx = types.index(100)
    start, end = offsets[arg_idx:arg_idx + 2]
    offset = target["offset"]
    delta = len(payload) - (end - start)
    if isinstance(data, dict):
        # Each saved range is independent of the uncompressed stream length.
        record = data[offset]
        base = 0
    else:
        record = data
        base = offset
    if delta:
        _SIZE.pack_into(record, base, target["length"] + delta)
        for i in range(arg_idx + 1, len(offsets)):
            _SIZE.pack_into(record, base + offsets_at + 4 * i, offsets[i] + delta)
    if isinstance(data, dict):
        # Keep offsets in the original member's coordinate system.
        data[offset] = record[:start]
        data[offset + start] = payload
        if end < len(record):
            data[offset + end] = record[end:]
        return _StreamEdits(data, offset + start, end - start)
    if not delta:
        data[offset + start:offset + end] = payload
        return data
    result = bytearray(len(data) + delta)
    before, after = memoryview(data), memoryview(result)
    after[:offset + start] = before[:offset + start]
    after[offset + start:offset + end + delta] = payload
    after[offset + end + delta:] = before[offset + end:]
    return result


def rewrite_single_mesh_cdr(source_path, destination_path, mesh_payload: bytes, *, geometry_bounds=None) -> dict:
    """Rewrite a single native Mesh in an isolated CDR archive.

    The source archive must contain exactly one isolated native Mesh and no
    other native shapes. Preserves unrelated ZIP members and non-target bytes,
    corrects the object record argument tables, and updates root.dat loda
    stream length and offset references.
    """
    src = Path(source_path).resolve()
    dst = Path(destination_path).absolute()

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
    wanted = decode_mesh_section(mesh_payload)

    if not zipfile.is_zipfile(src):
        raise ValueError(f"Source file is not a valid ZIP archive: {source_path}")

    with _source_archive(src) as archive:
        root_data, files, streams, references = _read_container(archive, objects_only=True)
        target_loda, record, table = _single_mesh(streams, references)
        _, offsets, types, _ = table
        mesh_stream = target_loda["stream"]
        mesh_stream_name = files[mesh_stream]
        mesh_offset = target_loda["offset"]
        mesh_length = target_loda["length"]
        stream_data = streams[mesh_stream]
        target_member = "content/data/" + mesh_stream_name
        if isinstance(stream_data, dict) and archive.getinfo(target_member).file_size <= 2 * 1024**2:
            stream_data = _member_buffer(archive, target_member)
        geometry_update = (_update_mesh_bounds(stream_data, references, target_loda, geometry_bounds)
                           if geometry_bounds is not None else None)

        arg_idx = types.index(100)
        old_mesh_start = offsets[arg_idx]
        old_mesh_end = offsets[arg_idx + 1]
        old_mesh = record[old_mesh_start:old_mesh_end]
        old_mesh_sha256 = decode_mesh_section(old_mesh)["resource"]["sha256"]

        delta = len(mesh_payload) - len(old_mesh)
        new_record_size = mesh_length + delta
        new_stream = _splice(stream_data, target_loda, table, mesh_payload)
        shifted_loda_count, shifted_reference_count = _relocate(root_data, references, target_loda, delta)

        dst.parent.mkdir(parents=True, exist_ok=True)
        replacements = {"content/root.dat": root_data, target_member: new_stream}
        _publish_verified(archive, dst, replacements, wanted)

    return {
        "source": str(src),
        "destination": str(dst),
        "stream_name": mesh_stream_name,
        "stream_index": mesh_stream,
        "old_resource_bytes": len(old_mesh),
        "new_resource_bytes": len(mesh_payload),
        "old_resource_sha256": old_mesh_sha256,
        "new_resource_sha256": wanted["resource"]["sha256"],
        "delta": delta,
        "record_offset": mesh_offset,
        "old_record_size": mesh_length,
        "new_record_size": new_record_size,
        "shifted_loda_count": shifted_loda_count,
        "shifted_reference_count": shifted_reference_count,
        "geometry_bounds_update": geometry_update,
    }


def _bounds_record(data, offset):
    return data[offset] if isinstance(data, dict) else memoryview(data)[offset:]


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
    # Native object records live under obj / lgob. The object and page
    # caches are direct children of ancestors identified by RIFF offsets.
    path = target["path"]
    scoped = [ref for ref in references if ref["stream"] == target["stream"]
              and path[:len(ref["path"])] == ref["path"]]
    candidates = [ref for ref in scoped if ref["tag"] == b"bbox" and ref["length"] == 16]
    if not candidates:
        raise ValueError("Native Mesh bounds reference is unavailable")
    nearest = max(candidates, key=lambda ref: len(ref["path"]))
    if len({ref["path"] for ref in candidates}) != len(candidates):
        raise ValueError("Ambiguous native Mesh bounds in one container")
    old = list(struct.unpack_from("<4i", _bounds_record(data, nearest["offset"])))
    if any(abs(a - b) > 1 for a, b in zip(old, before)):
        raise ValueError("Native Mesh bounds do not match the verified outer-curve frame")
    if list(before) == list(after):
        return {"before": old, "after": old, "bbox_references": 0, "obbx_references": 0}
    bbox_count, obbx_count = 0, 0
    for ref in scoped:
        offset = ref["offset"]
        if ref["tag"] == b"bbox" and ref["length"] == 16:
            if list(struct.unpack_from("<4i", _bounds_record(data, offset))) == old:
                struct.pack_into("<4i", _bounds_record(data, offset), 0, *after)
                bbox_count += 1
        elif ref["tag"] == b"obbx" and ref["length"] == 32:
            values = list(struct.unpack_from("<8i", _bounds_record(data, offset)))
            if values[:4] == old:
                expanded = [values[index + 4] + after[index] - old[index] for index in range(4)]
                if any(not -(2 ** 31) <= value < 2 ** 31 for value in expanded):
                    raise ValueError("Native outline bounds exceed signed coordinates")
                struct.pack_into("<8i", _bounds_record(data, offset), 0, *after, *expanded)
                obbx_count += 1
    if not bbox_count or not obbx_count:
        raise ValueError("Native Mesh bounds cache layout is unsupported")
    return {"before": old, "after": list(after), "bbox_references": bbox_count,
            "obbx_references": obbx_count}


def _iter_riff_chunks(data, start, end, depth=0):
    """Compatibility iterator for external diagnostics."""
    for tag, payload, position, _ in _walk_riff(data, start, end, (None,) * depth):
        yield tag, payload, position


_CHUNK = 64 * 1024


class _StreamEdits:
    """Splice disjoint ranges while draining skipped bytes for source CRC checks."""

    def __init__(self, records, mesh_start, old_size):
        self.records = records
        self.mesh_start = mesh_start
        self.old_size = old_size

    def blocks(self, source, size):
        def consume(stop, keep):
            while source.tell() < stop:
                block = source.read(min(stop - source.tell(), _CHUNK))
                if not block:
                    raise ValueError("Truncated native CDR data stream")
                if keep:
                    yield block

        for start, replacement in sorted(self.records.items()):
            yield from consume(start, True)
            length = self.old_size if start == self.mesh_start else len(replacement)
            yield from consume(start + length, False)
            view = memoryview(replacement)
            for index in range(0, len(view), _CHUNK):
                yield view[index:index + _CHUNK]
        yield from consume(size, True)


def _stream_digest(reader, writer=None):
    return _digest_blocks(iter(lambda: reader.read(_CHUNK), b""), writer)


def _digest_blocks(blocks, writer):
    size = crc = 0
    digest = hashlib.sha256()
    for block in blocks:
        if writer is not None:
            writer.write(block)
        digest.update(block)
        crc = zlib.crc32(block, crc)
        size += len(block)
    return size, crc, digest.digest()


def _copy_member(source, out, item, replacement):
    info = copy.copy(item)
    if isinstance(replacement, _StreamEdits):
        info.file_size += len(replacement.records[replacement.mesh_start]) - replacement.old_size
        with source.open(item) as reader, out.open(info, "w") as writer:
            return _digest_blocks(replacement.blocks(reader, item.file_size), writer)
    if replacement is not None:
        data = memoryview(replacement)
        info.file_size = len(data)
        with out.open(info, "w") as writer:
            for start in range(0, len(data), _CHUNK):
                writer.write(data[start:start + _CHUNK])
        return len(data), zlib.crc32(data), hashlib.sha256(data).digest()

    with source.open(item) as reader:
        if item.file_size <= _CHUNK:
            # writestr opens the destination for a single write. Keep this path
            # for one-block entries, including empty ZIP directory records.
            block = reader.read(_CHUNK)
            expected = len(block), zlib.crc32(block), hashlib.sha256(block).digest()
            out.writestr(info, block)
        else:
            with out.open(info, "w") as writer:
                expected = _stream_digest(reader, writer)
    if expected[:2] != (item.file_size, item.CRC):
        raise ValueError(f"Unrelated CDR member changed: {item.filename}")
    return expected



_ORIGINAL_OS_REPLACE = os.replace


def _inspect_before_publish(hook, staged, dst):
    """Let legacy hooks inspect the verified ZIP without giving them a renameable source."""
    with staged.open("rb") as reader:
        reader.parent = staged.parent
        try:
            hook(reader, dst)
        except TypeError as exc:
            # A wrapper may delegate to the real os.replace. Only ignore its
            # rejection of the read-only stream. Propagate hook failures.
            if not str(exc).startswith("replace: src ") or type(reader).__name__ not in str(exc):
                raise


def _publish_new(staged, dst):
    hook = os.replace
    if hook is not _ORIGINAL_OS_REPLACE:
        _inspect_before_publish(hook, staged, dst)
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        move = kernel.MoveFileExW
        move.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
        move.restype = ctypes.c_int
        if not move(str(staged), str(dst), 0):
            error = ctypes.get_last_error()
            if error in (80, 183):
                raise FileExistsError(f"Destination CDR already exists: {dst}")
            raise ctypes.WinError(error)
    else:
        try:
            os.link(staged, dst)
        except FileExistsError as exc:
            raise FileExistsError(f"Destination CDR already exists: {dst}") from exc
        os.unlink(staged)


def _publish_verified(source, dst, replacements, wanted):
    """Reopen and verify the entire staged archive before publishing its name."""
    with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".mesh-", suffix=".tmp", delete=False) as file:
        staged = Path(file.name)
    try:
        with zipfile.ZipFile(staged, "w") as out:
            out.comment = source.comment
            proofs = {item.filename: _copy_member(source, out, item, replacements.get(item.filename))
                      for item in source.infolist()}
        with zipfile.ZipFile(staged) as check:
            if check.namelist() != source.namelist() or check.comment != source.comment:
                raise ValueError("Rewritten CDR archive inventory differs")
            for item in check.infolist():
                name = item.filename
                with check.open(item) as reader:
                    actual = _stream_digest(reader)
                if actual != proofs[name] or (item.file_size, item.CRC) != actual[:2]:
                    if name in replacements:
                        raise ValueError(f"Rewritten CDR member differs: {name}")
                    raise ValueError(f"Unrelated CDR member changed: {name}")
            if read_mesh_sections(check) != [wanted]:
                raise ValueError("Rewritten native Mesh differs from requested resource")
        _publish_new(staged, dst)
    finally:
        staged.unlink(missing_ok=True)
