"""Offline CSV/checkpoint and v150 CDR performance and preservation oracles."""
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import struct
from time import perf_counter
import timeit
import tracemalloc
from unittest.mock import Mock
import zipfile

import pytest

from core import cdr_mesh, cdr_mesh_edit, data_merge as csv_merge
from core.models import ToolResult
from tools import data_merge_live as merge


MAP = {"value": [{"page_index": 1, "target": "name"}]}
MESH = Path(__file__).parent / "fixtures/mesh"


def _peak(fn, *args, **kwargs):
    tracemalloc.start()
    try:
        result = fn(*args, **kwargs)
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "gbk", "gb18030"])
def test_csv_equivalence_and_exact_identity(tmp_path, encoding):
    text = ('"value",file,other\r\n"地质,\r\n""图""",001,X\r\n\r\n'
            '00123,002,Y\r\n-12.5,003,Z\r\n=SUM(A1:A2),004,\r\n=1+1,005,a\r\n')
    if encoding == "utf-8":
        text = "\ufeff" + text
    raw = text.encode(encoding)
    path = tmp_path / "地质.csv"
    path.write_bytes(raw)
    mapping = {"other": [{"page_index": 3, "target": "extra"}],
               "value": [{"page_index": 3, "target": "title"}, *MAP["value"]]}
    full = csv_merge.plan_csv_merge(raw, mapping, "file", encoding)
    records = full["records"]
    assert [r["values"]["value"] for r in records] == ['地质,\r\n"图"', "00123", "-12.5", "=SUM(A1:A2)", "=1+1"]
    triples = [[r[k] for k in ("row_number", "filename", "record_sha256")] for r in records]
    for source in (raw, text, path, str(path), io.BytesIO(raw)):
        plan = csv_merge.plan_csv_merge_streaming(source, mapping, "file", encoding=encoding)
        assert plan["columns"] == full["columns"] == ["value", "file", "other"]
        assert plan["source_sha256"] == full["source_sha256"] == hashlib.sha256(raw).hexdigest()
        assert plan["plan_identity_sha256"] == hashlib.sha256(_canonical(full)).hexdigest()
        assert plan["records_digest_sha256"] == hashlib.sha256(_canonical(triples)).hexdigest()
        assert plan["records"] == records[:3] and plan["record_count"] == 5
        if isinstance(source, io.BytesIO):
            assert not source.closed
            source.seek(0)
        assert list(csv_merge.iter_csv_merge_records(source, mapping, "file", encoding=encoding)) == records


@pytest.mark.parametrize("text", [
    "", "\r\n", "value,file\n", "value,value,file\nx,y,a", "value,,file\nx,y,a",
    "other,file\nx,a", "value,name\nx,a", 'value,"file\nx,a', 'value,file\n"x,a',
    "value,file\nx,a\nx", "value,file\nx,../bad", "value,file\nx,COM¹.txt",
    "value,file\nx,Card\ny,cARD.CDR", "value,file\nx,café\ny,cafe\u0301",
])
def test_equal_csv_rejections(text):
    with pytest.raises(csv_merge.DataMergeError) as old:
        csv_merge.plan_csv_merge(text, MAP, "file")
    with pytest.raises(csv_merge.DataMergeError) as planned:
        csv_merge.plan_csv_merge_streaming(text, MAP, "file", preview_records=0)
    with pytest.raises(csv_merge.DataMergeError) as lazy:
        list(csv_merge.iter_csv_merge_records(text, MAP, "file"))
    assert str(old.value) == str(planned.value) == str(lazy.value)


@pytest.mark.parametrize("count", [249, 250, 251])
def test_all_targets_validated_even_without_preview(count):
    mapping = {"value": [{"page_index": 1, "target": str(i)} for i in range(count)]}
    raw = b"value,file\nx,a\n"
    if count > 250:
        with pytest.raises(csv_merge.DataMergeError, match="250"):
            csv_merge.plan_csv_merge_streaming(raw, mapping, "file", preview_records=0)
    else:
        plan = csv_merge.plan_csv_merge_streaming(raw, mapping, "file", preview_records=0)
        assert plan["records"] == [] and plan["record_count"] == 1
        record = next(csv_merge.iter_csv_merge_records(raw, mapping, "file"))
        assert len(record["pages"][0]["operations"]) == count


def test_csv_stream_is_lazy_bounded_and_strict():
    class OneWay:
        def __init__(self):
            self.stream = io.BytesIO(b"value,file\r\n" + b"x,A\r\n" * 30000 + b"\xff")

        def read(self, n):
            assert n == 65536
            return self.stream.read(n)

    source = OneWay()
    records = csv_merge.iter_csv_merge_records(source, MAP, "file")
    assert next(records)["filename"] == "A.cdr"
    assert source.stream.tell() == 65536
    with pytest.raises(csv_merge.DataMergeError, match="duplicate"):
        next(records)
    for encoding in ("utf-8", "gbk", "gb18030"):
        with pytest.raises(UnicodeDecodeError):
            csv_merge.plan_csv_merge_streaming(b"value,file\nx,B\n\xff", MAP, "file", encoding=encoding)


def test_100k_csv_planning_and_late_duplicate(tmp_path, monkeypatch):
    path, template = tmp_path / "large.csv", tmp_path / "template.cdr"
    template.write_bytes(b"template")
    digest = hashlib.sha256()
    with path.open("wb") as target:
        header = b'\xef\xbb\xbf"value",file\r\n'
        target.write(header)
        digest.update(header)
        for i in range(1, 100001):
            line = f'"地质, ""{i}""\r\n00123",File{i:06}\r\n'.encode()
            target.write(line)
            digest.update(line)

    def forbidden(*args):
        pytest.fail("CSV planning must not materialize the source")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    plan, peak = _peak(csv_merge.plan_csv_merge_streaming, path, MAP, "file", spool_dir=tmp_path)
    live, live_peak = _peak(merge.plan_data_merge, str(template), str(path), MAP, "file")
    print(f"CSV 100k peak bytes: planner={peak}, live={live_peak}")
    assert live.success, live
    assert max(peak, live_peak) < 64 * 1024**2
    assert plan["record_count"] == live.data["record_count"] == 100000
    assert len(plan["records"]) == len(live.data["records"]) == 3
    assert live.data["records_omitted"] == 99997
    assert plan["source_sha256"] == live.data["data_sha256"] == digest.hexdigest()
    with path.open("r+b") as stream:
        stream.seek(-len(b'File099999\r\n') - len(line), 2)
        stream.write(b"fILE000001")
    with pytest.raises(csv_merge.DataMergeError, match="Row 99999: duplicate"):
        csv_merge.plan_csv_merge_streaming(path, MAP, "file", spool_dir=tmp_path)
    assert set(tmp_path.iterdir()) == {path, template}


def _job(tmp_path, count=3, request="job"):
    template, data = tmp_path / "template.cdr", tmp_path / f"{request}.csv"
    template.write_bytes(b"template")
    data.write_bytes(b"value,file\n" + b"".join(f"{i:06},F{i:06}\n".encode() for i in range(1, count + 1)))
    return dict(template_path=str(template), data_path=str(data), field_map=MAP, filename_column="file",
                output_dir=str(tmp_path / request), request_id=request,
                expected_template_sha256=merge._sha(template), expected_data_sha256=merge._sha(data))


def _legacy_identity(job):
    fields = {k: job[k] for k in ("template_path", "data_path", "output_dir")}
    fields.update(template_sha256=job["expected_template_sha256"], data_sha256=job["expected_data_sha256"],
                  plan=csv_merge.plan_csv_merge(Path(job["data_path"]).read_bytes(), MAP, "file"))
    return hashlib.sha256(_canonical(fields)).hexdigest()


def test_checkpoint_survives_abrupt_exit_and_reconciles_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    job = _job(tmp_path)
    output = Path(job["output_dir"])
    manifest = output / "coreldraw-merge-job.json"
    checkpoint = output / ".coreldraw-merge-job.checkpoint.sqlite3"
    edits, reads = [], []

    class Aborted(BaseException):
        """Simulate termination before the ordinary failure handler."""

    def record(template, template_hash, path, record, row, state, state_path, workdir, timeout, preflight):
        edits.append(row["row_number"])
        payload = record["values"]["value"].encode()
        row.update(status="ready_to_save", expected_content_sha256=hashlib.sha256(payload).hexdigest(),
                   readback_contract_version=4, verification_page_index=1, session_id="task")
        merge._write_manifest(state_path, state)
        path.write_bytes(payload)
        if row["row_number"] == 2:
            raise Aborted
        row.update(status="verified", sha256=merge._sha(path), session_id=None)
        merge._write_manifest(state_path, state)

    def verify(path, expected, record, timeout):
        assert record["verification_readback_contract_version"] == 4
        assert merge._sha(path) == expected
        reads.append(record["row_number"])
        return expected

    monkeypatch.setattr(merge, "_record", record)
    monkeypatch.setattr(merge, "_verify_file", verify)
    with pytest.raises(Aborted):
        merge.merge_csv_records(**job)
    assert checkpoint.is_file()
    initial = json.loads(manifest.read_text(encoding="utf8"))
    assert initial["schema"] == "coreldraw-data-merge/v1" and initial["identity"] == _legacy_identity(job)
    assert [r["status"] for r in initial["records"]] == ["pending"] * 3
    result = merge.merge_csv_records(**job)
    assert result.success, result
    assert edits == [1, 2, 3] and reads == [2]
    completed = json.loads(manifest.read_text(encoding="utf8"))
    assert all(row["status"] == "verified" for row in completed["records"])
    assert completed["records"][1]["session_id"] is None
    # A v1 JSON-only request can also be resumed without regenerating any output.
    checkpoint.unlink()
    assert merge.merge_csv_records(**job).success
    assert edits == [1, 2, 3] and reads == [2]


def test_real_record_checkpoints_before_native_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    job = _job(tmp_path, 2)
    checkpoint = Path(job["output_dir"]) / ".coreldraw-merge-job.checkpoint.sqlite3"
    live = Mock()
    live.operation_timeout.side_effect = merge.live.operation_timeout
    live._validated_destination.side_effect = merge.live._validated_destination
    live.open_existing_document.return_value = ToolResult.ok(session_id="mine", opened_new=True)
    live.bind_document_page.return_value = ToolResult.ok()
    live.session_manager.get.return_value = Mock(revision=1, recovery_required=False)
    seen = []

    def checkpoint_row():
        db = sqlite3.connect(checkpoint)
        try:
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            return json.loads(db.execute("SELECT payload FROM records WHERE row_number=?",
                                         (len(seen)+1,)).fetchone()[0])
        finally:
            db.close()

    def apply(sid, revision, label, operations, request_id, **kwargs):
        row = checkpoint_row()
        assert row["status"] == "editing" and row["session_id"] == "mine"
        assert row["page_request_ids"] == {"1": request_id}
        assert Path(row["working_copy"]).read_bytes() == b"template"
        return ToolResult.ok()

    def save(sid, name, **kwargs):
        row = checkpoint_row()
        assert row["status"] == "ready_to_save" and row["expected_content_sha256"] == "expected"
        assert row["verification_page_index"] == 1 and row["readback_contract_version"] == 4
        Path(name).write_bytes(b"saved")
        seen.append(row["row_number"])
        return ToolResult.ok()

    live.apply_operations.side_effect = apply
    live.save_document_as.side_effect = save
    monkeypatch.setattr(merge, "live", live)
    monkeypatch.setattr(merge, "_snapshot", lambda *args: {"readback_contract_version": 4})
    monkeypatch.setattr(merge, "_verify_values", lambda *args: None)
    monkeypatch.setattr(merge, "_content", lambda *args: "expected")
    monkeypatch.setattr(merge, "_close", lambda *args: None)
    monkeypatch.setattr(merge, "_verify_file", lambda path, *args: merge._sha(path))
    preflighted = []
    monkeypatch.setattr(merge, "_preflight", lambda sid, plan, timeout:
                        preflighted.extend(r["row_number"] for r in plan["records"]))
    write = Mock(wraps=merge._write_manifest)
    monkeypatch.setattr(merge, "_write_manifest", write)
    result = merge.merge_csv_records(**job)
    assert result.success, result
    assert write.call_count == 2
    assert preflighted == seen == [1, 2]


@pytest.mark.parametrize("changed", ["data_path", "template_path"])
def test_same_size_timestamp_restored_during_batch(tmp_path, monkeypatch, changed):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    job = _job(tmp_path)
    calls = []

    def mutate(template, template_hash, path, record, row, *args):
        calls.append(record["row_number"])
        row.update(status="verified", sha256="saved")
        source = Path(job[changed])
        stat = source.stat()
        with source.open("r+b") as file:
            file.write(b"X")
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    monkeypatch.setattr(merge, "_record", mutate)
    result = merge.merge_csv_records(**job)
    assert not result.success and "SOURCE_CHANGED" in result.error
    assert calls == [1]
    failure = json.loads(Path(result.details["manifest_path"]).read_text(encoding="utf8"))
    assert failure["status"] == "failed" and failure["records"][0]["status"] == "verified"


def test_unowned_document_never_saved_or_closed(tmp_path, monkeypatch):
    path = tmp_path / "user.cdr"
    path.write_bytes(b"saved")
    live = Mock()
    live.open_existing_document.return_value = ToolResult.ok(session_id="user", opened_new=False)
    live.bind_document_page.return_value = ToolResult.ok()
    monkeypatch.setattr(merge, "live", live)
    monkeypatch.setattr(merge, "_snapshot", Mock(return_value={}))
    monkeypatch.setattr(merge, "_content", Mock(return_value="changed"))
    monkeypatch.setattr(merge, "_close", Mock())
    record = next(csv_merge.iter_csv_merge_records("value,file\nx,A", MAP, "file"))
    with pytest.raises(RuntimeError, match="OUTPUT_CHANGED"):
        merge._verify_file(path, "expected", record, 30)
    live.detach_document.assert_called_once_with("user")
    live.save_current_document.assert_not_called()
    live.save_document_as.assert_not_called()
    live.close_bound_document.assert_not_called()
    merge._close.assert_not_called()


def test_unowned_working_copy_only_detached(tmp_path, monkeypatch):
    template = tmp_path / "template.cdr"
    template.write_bytes(b"template")
    record = next(csv_merge.iter_csv_merge_records("value,file\nx,A", MAP, "file"))
    live = Mock()
    live.open_existing_document.return_value = ToolResult.ok(session_id="user", opened_new=False)
    monkeypatch.setattr(merge, "live", live)
    monkeypatch.setattr(merge, "_close", Mock())
    row = {}
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        merge._record(template, merge._sha(template), tmp_path / "A.cdr", record, row,
                      {"request_id": "job", "records": [row]}, tmp_path / "job.json", tmp_path, 30, None)
    live.detach_document.assert_called_once_with("user")
    live.save_current_document.assert_not_called()
    live.save_document_as.assert_not_called()
    live.close_bound_document.assert_not_called()
    live.apply_operations.assert_not_called()
    merge._close.assert_not_called()


def test_tenfold_merge_io_and_time_scale_linearly(tmp_path, monkeypatch):
    # Count actual process transfers, including overwritten WAL pages, not just
    # the size of the database after SQLite checkpoints and removes the WAL.
    import win32api
    import win32process

    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    process = win32api.GetCurrentProcess()
    original_sha, readinto = merge._sha, csv_merge._HashingReader.readinto
    hashed = 0

    def count_sha(path):
        nonlocal hashed
        hashed += Path(path).stat().st_size
        return original_sha(path)

    def count_stream(reader, buf):
        nonlocal hashed
        size = readinto(reader, buf)
        hashed += size
        return size

    def record(template, template_hash, path, record, row, manifest, manifest_path, *args):
        payload = record["values"]["value"].encode()
        row.update(status="editing", session_id="task")
        merge._write_manifest(manifest_path, manifest)
        row.update(status="ready_to_save", expected_content_sha256=hashlib.sha256(payload).hexdigest())
        merge._write_manifest(manifest_path, manifest)
        path.write_bytes(payload)
        row.update(status="verified", session_id=None, sha256=merge._sha(path))
        merge._write_manifest(manifest_path, manifest)

    monkeypatch.setattr(merge, "_sha", count_sha)
    monkeypatch.setattr(csv_merge._HashingReader, "readinto", count_stream)
    monkeypatch.setattr(merge, "_record", record)

    def measure(count, label):
        nonlocal hashed
        job = _job(tmp_path, count, label)
        hashed = 0
        before = win32process.GetProcessIoCounters(process)["WriteTransferCount"]
        start = perf_counter()
        result = merge.merge_csv_records(**job)
        seconds = perf_counter() - start
        written = win32process.GetProcessIoCounters(process)["WriteTransferCount"] - before
        assert result.success and result.data["record_count"] == count, result.error
        # Exclude the six-byte stub outputs and one-byte new lock.
        return hashed, written - 6 * count - 1, seconds

    measure(5, "warm")
    samples = {100: [], 1000: []}
    for run in range(3):
        for count in samples:
            samples[count].append(measure(count, f"job{count:04}_{run}"))
    small, large = [tuple(map(median, zip(*runs))) for runs in samples.values()]
    ratios = [b / a for a, b in zip(small, large)]
    print(f"CSV hash bytes, checkpoint+manifest bytes, seconds: 100={small}, 1000={large}, ratios={ratios}")
    assert all(0 < ratio < 13 for ratio in ratios)


# Full decoder output captured before the buffer changes, including raw color,
# palette, spline and selection fields that a byte round trip alone cannot test.
GOLD = {
    "baseline.bin": "f90372422bb7d87ed6f30b31de66c63d4a3b21ccf282a2b13fe1c39ccd1a4df6",
    "indexed-closed-curve.bin": "fd88df50f76e116caf5fc7ed1bc8224e7060cbdc199def266b0d80a859f36b7f",
    "node-alpha.bin": "c1c1e919e84c6e43c6cdbaca533d55ecf9b96471720f2f98f0ad21b5b1f056d6",
    "node-color.bin": "017200546066a1bfa60abe134da77e19f967df0782aebde1cfe75fbd4bf57315",
    "node-moved.bin": "50fa962c329141629a9f1b8fa751bf383b03e62ff700ef08ad4639a9ae60dcdc",
    "baseline.cdr": "f1c9612ec587fa3a091374fbb97b629dd142e1131cc26843b13b32ab2fc3b3d4",
    "boundary-isolated-after.cdr": "f20016bf1e8078ff8a0ac4e215f4aa2e34fc248b807f75dfb090a7bdec290874",
    "boundary-isolated-before.cdr": "f1c9612ec587fa3a091374fbb97b629dd142e1131cc26843b13b32ab2fc3b3d4",
    "isolated-native-mesh.cdr": "36046225e919fe954a231c75ad1683041936cb7db234f3cc77c9cd71a504a5e5",
}


@pytest.mark.parametrize("filename", GOLD)
def test_golden_decoded_structure_and_native_bytes(filename):
    path = MESH / filename
    if path.suffix == ".bin":
        raw = path.read_bytes()
        result = cdr_mesh.decode_mesh_section(memoryview(raw))
        assert cdr_mesh_edit.encode_mesh_section(result) == raw
    else:
        with zipfile.ZipFile(path) as archive:
            result = cdr_mesh.read_mesh_sections(archive)
    assert hashlib.sha256(_canonical(result)).hexdigest() == GOLD[filename]


def test_mesh_roundtrip_allocation_and_anchor_lookup(monkeypatch):
    raws = [p.read_bytes() for p in sorted(MESH.glob("*.bin"))]
    scan = Mock(side_effect=AssertionError("repeated linear anchor scan"))
    monkeypatch.setattr(cdr_mesh, "mesh_node_anchor", scan)
    monkeypatch.setattr(cdr_mesh_edit, "mesh_node_anchor", scan, raising=False)

    def run():
        for raw in raws:
            assert cdr_mesh_edit.encode_mesh_section(cdr_mesh.decode_mesh_section(raw)) == raw

    run()
    times = timeit.repeat(run, number=200, repeat=5)
    gc.collect()
    _, peak = _peak(run)
    print(f"Mesh roundtrip median {median(times) * 1e6 / (200 * len(raws)):.3f} us/section, peak={peak} bytes")
    # Measured on this project's CPython 3.12 x64 before optimization: 143,256 B.
    assert peak < 120 * 1024
    scan.assert_not_called()


def _synthetic(path, fault=None):
    def ref(tag, start, length, stream=0):
        return struct.pack("<4s5I", tag, 16, stream, length, start, 79)

    # Place the mesh between two arguments, followed by two resources.
    mesh = (MESH / "baseline.bin").read_bytes()
    end = 51 + len(mesh)
    record = struct.pack("<12I", end + 4, 3, 20, 36, 32, 48, 51, end, end + 4, 2, 100, 3)
    record += b"pre" + mesh + b"post"
    stream = record + b"abcXYZ"
    version = ref(b"vrsn", 2101 if fault == "version" else 2100, 2, 0xffffffff)
    refs = ref(b"loda", 0, len(record)) + ref(b"ftil", len(record), 3)
    refs += ref(b"trfd", len(record) + (2 if fault == "overlap" else 3), 3)
    if fault == "multi":
        refs += ref(b"loda", len(stream), len(record))
        stream += record
    body = b"CDRM" + version + refs
    root = b"RIFF" + struct.pack("<I", len(body)) + body
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.comment = b"metadata"
        z.writestr("content/root.dat", root[:-1] if fault == "truncated" else root)
        z.writestr("content/dataFileList.dat", b"x.dat\nX.dat" if fault == "alias" else b"x.dat")
        z.writestr("content/data/x.dat", stream)


def _references(path):
    with zipfile.ZipFile(path) as z:
        names = z.read("content/dataFileList.dat").decode().splitlines()
        streams = [z.read("content/data/" + name) for name in names]
        root = z.read("content/root.dat")
    refs = []
    for tag, block, _ in cdr_mesh_edit._iter_riff_chunks(root, 12, len(root)):
        if len(block) == 16:
            stream, length, offset, reserved = struct.unpack("<4I", block)
            if stream != 0xffffffff:
                assert offset + length <= len(streams[stream])
                refs.append((tag, stream, reserved, offset, streams[stream][offset:offset+length]))
    return refs


@pytest.mark.parametrize("synthetic", [True, False])
def test_relocates_every_external_reference_both_directions(tmp_path, synthetic):
    src = tmp_path / "source.cdr" if synthetic else MESH / "isolated-native-mesh.cdr"
    if synthetic:
        _synthetic(src)
    for index, (payload, delta) in enumerate([("node-alpha", 261), ("baseline", -261), ("node-color", 0)]):
        dst = tmp_path / f"updated{index}.cdr"
        raw = (MESH / f"{payload}.bin").read_bytes()
        before = src.read_bytes()
        proof = cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, raw)
        assert src.read_bytes() == before and proof["delta"] == delta
        moved = 0
        for old, new in zip(_references(src), _references(dst), strict=True):
            tag, stream, _, offset, data = old
            assert old[:3] == new[:3]
            same = stream == proof["stream_index"]
            if same and tag == b"loda" and offset == proof["record_offset"]:
                assert new[3] == offset and len(new[4]) == len(data) + delta
                if synthetic:
                    assert new[4][48:] == b"pre" + raw + b"post"
                    assert struct.unpack_from("<4I", new[4], 20) == (48, 51, 51 + len(raw), 55 + len(raw))
                continue
            downstream = same and offset >= proof["record_offset"] + proof["old_record_size"]
            moved += downstream
            assert new[3] == offset + (delta if downstream else 0)
            assert new[4] == data
        assert proof["shifted_reference_count"] == moved >= 2
        with zipfile.ZipFile(dst) as z:
            assert cdr_mesh.read_mesh_sections(z) == [cdr_mesh.decode_mesh_section(raw)]
        src = dst


def test_large_unrelated_member_never_buffered(tmp_path, monkeypatch):
    src, dst = tmp_path / "source.cdr", tmp_path / "result.cdr"
    _synthetic(src)
    chunk = bytes(range(256)) * 256
    expected = hashlib.sha256()
    with zipfile.ZipFile(src, "a", compression=zipfile.ZIP_DEFLATED) as z:
        with z.open("large.bin", "w") as f:
            for _ in range(192):
                f.write(chunk)
                expected.update(chunk)

    read = zipfile.ZipExtFile.read
    reads = []

    def bounded(file, n=-1):
        if file.name == "large.bin":
            assert 0 < n <= 65536
            reads.append(n)
        return read(file, n)

    monkeypatch.setattr(zipfile.ZipExtFile, "read", bounded)
    _, peak = _peak(cdr_mesh_edit.rewrite_single_mesh_cdr, src, dst, (MESH / "node-alpha.bin").read_bytes())
    print(f"CDR 12 MiB unrelated member peak={peak} bytes, bounded reads={len(reads)}")
    assert peak < 2 * 1024**2 and 384 <= len(reads) <= 386
    with zipfile.ZipFile(src) as old, zipfile.ZipFile(dst) as new:
        assert old.namelist() == new.namelist() and old.comment == new.comment == b"metadata"
        assert old.getinfo("large.bin").CRC == new.getinfo("large.bin").CRC
        with new.open("large.bin") as f:
            actual = hashlib.sha256()
            while block := f.read(65536):
                actual.update(block)
            assert actual.digest() == expected.digest()


@pytest.mark.parametrize("member", ["data1.dat", "masterPage.dat"])
def test_referenced_auxiliary_stream_is_not_materialized(tmp_path, member):
    src, dst = tmp_path / "padded.cdr", tmp_path / "result.cdr"
    auxiliary = "content/data/" + member
    with zipfile.ZipFile(MESH / "isolated-native-mesh.cdr") as original, zipfile.ZipFile(src, "w") as out:
        for info in original.infolist():
            block = original.read(info)
            if info.filename == auxiliary:
                block += bytes(5 * 1024**2)
                digest = hashlib.sha256(block).hexdigest()
            out.writestr(info, block)
    _, peak = _peak(cdr_mesh_edit.rewrite_single_mesh_cdr, src, dst, (MESH / "node-alpha.bin").read_bytes())
    print(f"CDR referenced auxiliary stream peak={peak} bytes")
    assert peak < 2 * 1024**2
    with zipfile.ZipFile(dst) as z, z.open(auxiliary) as reader:
        assert hashlib.file_digest(reader, "sha256").hexdigest() == digest


@pytest.mark.parametrize("name,delta", [("node-color", 0), ("node-alpha", 261)])
def test_large_mesh_stream_uses_original_or_single_splice(tmp_path, monkeypatch, name, delta):
    src, dst = tmp_path / "source.cdr", tmp_path / "target.cdr"
    stream = "content/data/page1.dat"
    suffix = bytes(range(256)) * 4096
    with zipfile.ZipFile(MESH / "isolated-native-mesh.cdr") as z, zipfile.ZipFile(src, "w") as out:
        for member in z.namelist():
            out.writestr(member, z.read(member) + (suffix if member == stream else b""))
    buffers = []
    read = cdr_mesh_edit._member_buffer
    publish = cdr_mesh_edit._publish_verified

    def capture(archive, member):
        data = read(archive, member)
        if member == stream:
            buffers.append(data)
        return data

    def check(archive, destination, replacements, wanted):
        assert len(buffers) == 1
        assert (buffers[0] is replacements[stream]) == (delta == 0)
        assert len(replacements[stream]) == len(buffers[0]) + delta
        return publish(archive, destination, replacements, wanted)

    monkeypatch.setattr(cdr_mesh_edit, "_member_buffer", capture)
    monkeypatch.setattr(cdr_mesh_edit, "_publish_verified", check)
    raw = (MESH / f"{name}.bin").read_bytes()
    receipt = cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, raw)
    assert receipt["delta"] == delta
    with zipfile.ZipFile(dst) as z:
        assert z.read(stream).endswith(suffix)
        assert cdr_mesh.read_mesh_sections(z) == [cdr_mesh.decode_mesh_section(raw)]


def test_corrupt_zip_payload_never_published(tmp_path):
    src, dst = tmp_path / "source.cdr", tmp_path / "target.cdr"
    _synthetic(src)
    marker = b"stored unrelated member with invalid CRC"
    with zipfile.ZipFile(src, "a", compression=zipfile.ZIP_STORED) as z:
        z.writestr("bad-member", marker)
    original = src.read_bytes().replace(marker, b"!" + marker[1:])
    src.write_bytes(original)
    with pytest.raises(ValueError, match="CRC"):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert src.read_bytes() == original and list(tmp_path.iterdir()) == [src]


def test_staged_sha_mismatch_rejected_even_with_matching_crc(tmp_path, monkeypatch):
    src, dst = tmp_path / "source.cdr", tmp_path / "target.cdr"
    _synthetic(src)
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("extra", bytes(65537))
    original = src.read_bytes()
    digest = cdr_mesh_edit._stream_digest

    def wrong_digest(reader, writer=None):
        size, crc, sha = digest(reader, writer)
        if writer is None and reader.name == "extra":
            sha = bytes(32)
        return size, crc, sha

    monkeypatch.setattr(cdr_mesh_edit, "_stream_digest", wrong_digest)
    with pytest.raises(ValueError, match="Unrelated CDR member"):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert src.read_bytes() == original and list(tmp_path.iterdir()) == [src]


@pytest.mark.parametrize("fault", ["nonzip", "corrupt", "truncated", "alias", "overlap", "version", "multi"])
def test_invalid_container_preserves_original_and_leaves_no_staging(tmp_path, fault):
    src, dst = tmp_path / "source.cdr", tmp_path / "result.cdr"
    _synthetic(src, fault)
    if fault == "nonzip":
        src.write_bytes(b"not an archive")
    elif fault == "corrupt":
        src.write_bytes(src.read_bytes()[:-22])
    before = src.read_bytes()
    with pytest.raises(ValueError):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert src.read_bytes() == before and list(tmp_path.iterdir()) == [src]
