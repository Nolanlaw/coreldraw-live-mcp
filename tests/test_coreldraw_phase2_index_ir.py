"""Offline IDX-01..04 and compiled batch acceptance. No live COM connection."""
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from statistics import median
from time import perf_counter_ns
from types import SimpleNamespace

import pytest

import test_coreldraw_phase1_tx_protocol as tx
from test_coreldraw_phase1_tx_protocol import bridge
from core import contracts, journal, object_query, operations, sessions
from core.batch_compiler import compile_batch
from core.object_query import ObjectQuery, query_snapshot
from core.spatial_index import SpatialSnapshotIndex, get_or_build_spatial_index
from tools import live


def timed(action, *args, **kwargs):
    start = perf_counter_ns()
    result = action(*args, **kwargs)
    return (perf_counter_ns() - start) / 1e6, result


def p95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def test_idx01_history_index_equivalence_latency_and_external_writers(tmp_path, monkeypatch):
    path = tmp_path / "history.sqlite"
    log = journal.Journal(path)
    with log.connect() as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 1
        db.executemany(
            "INSERT INTO requests (id,digest,body,status,result,updated,session_id) VALUES (?,?,?,?,?,?,?)",
            ((str(i), f"d{i}", json.dumps({"session_id": f"s{i % 10}", "n": i}),
              "running" if i % 3 else "committed", json.dumps({"r": [i]}) if i % 5 else None,
              f"{10000 - i:05d}", f"s{i % 10}") for i in range(10000)))
        db.execute("INSERT INTO confirmations(request_id) SELECT id FROM requests WHERE status='committed'")
        sql = ("SELECT requests.*, confirmations.sequence FROM requests "
               "LEFT JOIN confirmations ON requests.id=confirmations.request_id ")
        plan = [row[-1] for row in db.execute("EXPLAIN QUERY PLAN " + sql +
                "WHERE session_id=? ORDER BY requests.rowid DESC LIMIT ?", ("s1", 30))]
        assert any("requests_session" in line for line in plan) and not any("TEMP B-TREE" in s for s in plan)
        assert "idx_requests_session_rowid" in {r["name"] for r in db.execute("PRAGMA index_list(requests)")}

        def scan():
            rows = db.execute(sql + "ORDER BY requests.rowid DESC").fetchall()
            by_session = {None: []}
            for row in rows:
                decoded = dict(row, body=json.loads(row['body']),
                               result=json.loads(row['result']) if row['result'] else None)
                by_session.setdefault(decoded['body']['session_id'], []).append(decoded)
                by_session[None].append(decoded)
            return by_session

        scan_time, reference = timed(scan)
    for sid, expected in reference.items():
        for limit in (1, 30, 500):
            assert log.history(sid, limit) == expected[:limit]
    assert log.history("missing") == []

    def short_lived(sid):
        with log.connect() as db:
            return [log._decode(row) for row in log._rows(db, sid, limit=30)]

    for i in range(10):
        log.history(f"s{i}")
    samples, short = [], []
    for i in range(100):
        sid = f"s{i % 10}"
        elapsed, rows = timed(log.history, sid, limit=30)
        samples.append(elapsed)
        elapsed, fresh = timed(short_lived, sid)
        short.append(elapsed)
        assert rows == fresh == reference[sid][:30]
    print(f"\nIDX-01 10k x100 cache p50/p95={median(samples):.4f}/{p95(samples):.4f} ms "
          f"short-lived={median(short):.4f}/{p95(short):.4f} ms full scan={scan_time:.3f} ms {plan}")
    assert p95(samples) < 2

    with monkeypatch.context() as patch:
        patch.setattr(log, "_rows", tx.fail("unexpected SQL reload"))
        hit = log.history("s9")
        hit[0]["body"].clear()
        hit[0]["result"]["r"].clear()
        assert log.history("s9") == reference["s9"][:30]
    with sqlite3.connect(path) as writer:
        writer.execute("UPDATE requests SET status='changed' WHERE id='9999'")
    writer.close()
    assert log.history("s9")[0]["status"] == "changed"
    code = """import sqlite3,sys
with sqlite3.connect(sys.argv[1]) as db:
    db.execute("UPDATE requests SET status='outside' WHERE id='9999'")
db.close()"""
    subprocess.run([sys.executable, "-s", "-B", "-X", "utf8", "-c", code, str(path)],
                   check=True, timeout=15)
    assert log.history("s9")[0]["status"] == "outside"
    log.claim("another", {"session_id": "s9"})
    assert log.history("s9")[0]["status"] == "queued"
    log.set("another", "running", {"progress": 3})
    assert log.history("s9")[0]["result"] == {"progress": 3}
    log.pending("another")
    assert log.history("s9")[0]["status"] == "outcome_unknown"
    log.set("another", "committed")
    assert log.history("s9")[0]["sequence"] is not None
    log.close()


def test_idx01_readers_release_handles_across_threads(tmp_path, monkeypatch):
    path = tmp_path / "shared.sqlite"
    writer = journal.Journal(path)
    writer.claim("r", {"session_id": "s"})
    monkeypatch.setattr(journal, "_process_creation", tx.fail("read-only owner probe"))
    reader = journal.Journal(path, read_only=True)
    with ThreadPoolExecutor(1) as pool:
        assert reader.history("s")[0]["status"] == "queued"
        assert pool.submit(reader.history, "s").result()[0]["status"] == "queued"
        writer.set("r", "running")
        assert reader.history("s")[0]["status"] == "running"
        assert pool.submit(reader.history, "s").result()[0]["status"] == "running"
        writer.close()
        reader.close()
        released = path.rename(tmp_path / "released.sqlite")
    assert journal.Journal(released, read_only=True).history("s")[0]["status"] == "running"
    released.rename(path)  # the last reader also releases on destruction


def test_idx01_checkpoint_lookup_uses_one_query_including_cross_session_source(tmp_path, monkeypatch):
    log = journal.Journal(tmp_path / "checkpoints.sqlite")
    receipt = dict(content_fingerprint="native", native_reopen_verified=True, association_preserved=True,
                   source_path=str(tmp_path / "source.cdr"))
    a = log.add_checkpoint("a", receipt)
    b = log.add_checkpoint("b", receipt)
    log.add_checkpoint("b", dict(receipt, source_path=str(tmp_path / "other.cdr")))
    with log.connect() as db:
        plan = db.execute("EXPLAIN QUERY PLAN SELECT * FROM checkpoints "
                          "WHERE session_id=? ORDER BY created DESC", ("a",)).fetchall()
        assert any("idx_checkpoints_session_created" in r[-1] for r in plan)
    queries = []
    connect = log.connect

    @contextmanager
    def traced(**kwargs):
        with connect(**kwargs) as db:
            db.set_trace_callback(queries.append)
            yield db

    monkeypatch.setattr(log, "connect", traced)
    assert log.checkpoints("a") == [a]
    assert log.checkpoints("a", receipt["source_path"]) == [b, a]
    assert len([q for q in queries if q.startswith("SELECT")]) == 2


def test_idx01_memory_journal_needs_no_filesystem_lease(monkeypatch):
    log = journal.Journal(":memory:")
    monkeypatch.setattr(log, "_lease_path", tx.fail("unexpected filesystem lease"))
    with log.live_writer():
        log.claim("id", {"session_id": "s"})
        assert log.history("s")[0]["status"] == "queued"
        log.set("id", "running")
        assert log.history("s")[0]["status"] == "running"
    log.close()


def shape(i, x, y, width, height):
    text = i % 4 == 0
    return dict(shape_id=str(i), name=f"Straße {i}", layer=f"Layer {i % 3}",
                native_type=6 if text else 3, type="text" if text else "curve",
                parent_path=[str(i - 1)] if i % 7 == 0 else [], locked=i % 13 == 0,
                text=f"α Fault {i}" if text else "",
                bounds=dict(x=x, y=y, width=width, height=height))


def linear(document, queries, monkeypatch):
    # Keep the original scan and row projection, disabling every index.
    with monkeypatch.context() as patch:
        patch.setattr(object_query, "MIN_INDEX_SHAPES", sys.maxsize)
        patch.setattr(object_query, "get_or_build_spatial_index", tx.fail("linear oracle used an index"))
        return [timed(query_snapshot, document, query) for query in queries]


def test_idx02_idx03_grid_and_rtree_vs_50000_shape_native_scan(monkeypatch):
    document = {"pages": [{"shapes": [
        shape(i + page * 25000, (i % 250) * 5 - 625, (i // 250) * 5 - 250,
              0 if i % 11 == 0 else 5, 0 if i % 17 == 0 else 4)
        for i in range(25000)]} for page in range(2)]}
    regions, combined = [], []
    for i in range(72):
        options = ({}, {"native_types": [6, 3], "top_level_only": True},
                   {"layer_name": "LAYER 1", "locked": False}, {"page_indices": [2, 1, 2]},
                   {"native_types": [6], "text_contains": "faulT", "layer_name": "layer 2",
                    "top_level_only": True}, {"page_indices": [2]})[i % 6]
        region = dict(x=i * 53 % 1200 - 625, y=i * 23 % 480 - 250,
                      width=12 + i % 49, height=8 + i % 31)
        regions.append(ObjectQuery(region_mm=region, offset=i % 17, limit=1 + i % 39))
        if options:
            combined.append(ObjectQuery(region_mm=region, offset=i % 17, limit=1 + i % 39, **options))
    queries = regions + combined
    oracle = linear(document, queries, monkeypatch)
    build_ms, grid = timed(get_or_build_spatial_index, document)
    assert get_or_build_spatial_index(document) is grid
    builds = [build_ms] + [timed(SpatialSnapshotIndex, document)[0] for _ in range(4)]
    tree_ms, tree = timed(SpatialSnapshotIndex, document, backend="rtree")
    samples, rtree = [], []
    for query, (_, expected) in zip(queries, oracle):
        elapsed, result = timed(query_snapshot, document, query)
        samples.append(elapsed)
        elapsed, tree_result = timed(query_snapshot, document, query, spatial_index=tree)
        rtree.append(elapsed)
        assert result == tree_result == expected
    scan = [elapsed for elapsed, _ in oracle]
    print(f"\nIDX-02/03 50k grid builds x5 median={median(builds):.3f} ms "
          f"range={min(builds):.3f}..{max(builds):.3f} ms rtree build={tree_ms:.3f} ms")
    for name, group in (("region", slice(None, len(regions))), ("combined", slice(len(regions), None))):
        print(f"{name} x{len(samples[group])} grid p50/p95={median(samples[group]):.4f}/{p95(samples[group]):.4f} "
              f"ms rtree p95={p95(rtree[group]):.4f} ms scan p95={p95(scan[group]):.3f} ms "
              f"speedup={p95(scan[group])/p95(samples[group]):.1f}x")
        assert p95(samples[group]) < 1
    filters = [dict(name_equals="STRASSE 44004"), dict(name_equals="STRASSE 44004", case_sensitive=True),
               dict(native_types=[3, 6, 3], offset=24997, limit=5),
               dict(top_level_only=True, layer_name="Layer 2", native_types=[6, 6], text_contains="α"),
               dict(locked=True, name_contains="straße 3", page_indices=[1]),
               dict(region_mm=dict(x=-1e15, y=-1e15, width=2e15, height=2e15), offset=49995)]
    for query, (_, expected) in zip(filters, linear(document, filters, monkeypatch)):
        assert query_snapshot(document, query) == query_snapshot(document, query, spatial_index=tree) == expected


@pytest.mark.parametrize("backend", ["grid", "rtree"])
def test_idx03_touching_points_negative_epsilon_overflow_and_pagination(backend, monkeypatch):
    first = [shape(0, -5, -5, 5, 5), shape(1, 0, 0, 0, 0), shape(2, 1, 1, 0, 0),
             shape(3, 1.000000000001, 1, 0, 0), shape(4, -1e5, -1e5, 2e5, 2e5),
             shape(5, 0, -4, 0, 4), shape(6, -1e-50, 0, 0, 0), shape(7, -1, 1, 2, 0)]
    first.extend(shape(i, i % 40, i // 40, 1, 1) for i in range(80, 1080))
    first.append(shape(1080, -2, -2, 20, 20))
    document = {"pages": [{"shapes": first}, {"shapes": []}, {"shapes": [shape(2000, 0, 0, 0, 0)]}]}
    index = SpatialSnapshotIndex(document, backend=backend)
    if backend == "grid":
        assert index.pages[0].overflow and index.pages[0].coarse
    queries = [dict(region_mm=dict(x=0, y=0, width=1, height=1), offset=n, limit=3)
               for n in (0, 3, 6, 9, 100)]
    seen = []
    for q, (_, expected) in zip(queries, linear(document, queries, monkeypatch)):
        result = query_snapshot(document, q, spatial_index=index)
        assert result == expected
        seen.extend(r["shape_id"] for r in result["objects"])
    assert seen == ["0", "1", "2", "4", "5", "7", "1080", "2000"]


def test_idx03_automatic_threshold_identity_shape_count_and_fingerprint(monkeypatch):
    document = {"pages": [{"shapes": [shape(i, i, i, 1, 1) for i in range(127)]}]}
    with monkeypatch.context() as patch:
        patch.setattr(object_query, "get_or_build_spatial_index", tx.fail("tiny snapshot built index"))
        assert query_snapshot(document, dict(name_equals="STRASSE 1"))["returned"] == 1
    shapes = document["pages"][0]["shapes"]
    shapes.append(shape(127, 0, 0, 0, 0))
    assert query_snapshot(document, dict(name_equals="STRASSE 127"))["returned"] == 1
    index = get_or_build_spatial_index(document)
    assert get_or_build_spatial_index(dict(document)) is not index
    shapes.append(shape(128, 0, 0, 0, 0))
    assert query_snapshot(document, dict(name_equals="Straße 128"), spatial_index=index)["returned"] == 1
    assert get_or_build_spatial_index(document) is not index
    document["fingerprint"] = "changed"
    shapes[0]["name"] = "renamed"
    assert query_snapshot(document, dict(name_equals="renamed"))["returned"] == 1
    output = query_snapshot(document, dict(name_equals="renamed"))["objects"][0]
    output["bounds"]["x"] = 1000
    output["parent_path"].clear()
    assert shapes[0]["bounds"]["x"] == 0 and shapes[0]["parent_path"]


def confirm(b):
    result = live.query_objects(b.sid, ObjectQuery(name_equals="box"))
    assert result.success, result.error
    state = b.manager.read_confirmed_snapshot(b.sid)
    assert state == sessions.semantic_document(b.doc)
    return state


def test_idx04_verified_reads_share_postings_but_refresh_rows_and_guard_writes(bridge, monkeypatch):
    b = bridge
    b.doc.ActivePage.Shapes.values.extend(tx.native.Shape(i, 1, 0, 0, 1, 1) for i in range(2, 130))
    scans, builds = [], []
    original, init = sessions.semantic_document, SpatialSnapshotIndex.__init__

    def scan(doc):
        state = original(doc)
        scans.append(state)
        return state

    def build(index, doc, **kwargs):
        builds.append(doc)
        init(index, doc, **kwargs)

    monkeypatch.setattr(sessions, "semantic_document", scan)
    monkeypatch.setattr(SpatialSnapshotIndex, "__init__", build)
    spec = ObjectQuery(name_equals="box")
    for _ in range(2):
        result = live.query_objects(b.sid, spec)
        assert result.success and result.data["result"]["objects"][0]["shape_id"] == "1"
    assert len(builds) == 1 and len(scans) == 4
    snapshot = b.manager.read_confirmed_snapshot(b.sid)
    snapshot["pages"].clear()
    assert b.manager.read_confirmed_snapshot(b.sid)["pages"]
    b.doc.ActivePage.Shapes(1).Name = "manual edit"
    assert live.query_objects(b.sid, spec).data["result"]["returned"] == 0
    assert len(builds) == 2 and len(scans) == 6
    b.doc.ActivePage.Shapes(1).PositionX += 1
    result = tx.submit(b)
    assert result.code == "REVISION_CONFLICT" and b.doc.begin_calls == 0
    assert len(scans) == 7 and b.manager.read_confirmed_snapshot(b.sid) is None
    with pytest.raises(ValueError, match="read-only"):
        b.manager.execute(b.sid, tx.fail("write authorized by cache"), mode="edit",
                          indexed_snapshot=True, with_before_snapshot=True, refresh_fingerprint=True)


@pytest.mark.parametrize("event", [
    "edit", "failed_edit", "bad_input", "undo", "redo", "bind", "transaction_page", "host", "reconnect",
    "resume", "restore", "detach", "close", "recovery", "timeout", "receipt_failure",
])
def test_idx04_invalidation_events(bridge, monkeypatch, tmp_path, event):
    b = bridge
    if event in {"undo", "redo"}:
        b.manager.execute(b.sid, lambda d: None, mode="edit")
        if event == "redo":
            b.manager.undo(b.sid)
    if event == "restore":
        source = tx.saved_drawing(b, tmp_path)
        checkpoint = b.journal.add_checkpoint(b.sid, {
            **live._file_receipt(source), "source_path": str(source), "native_reopen_verified": True,
            "association_preserved": True, "content_fingerprint": "wrong"})
        b.conn.app.OpenDocument = lambda path: tx.native.Document()
    confirm(b)
    if event == "edit":
        peer = b.manager.attach_active()
        assert live.query_objects(peer.session_id).success
        assert tx.submit(b).success
        assert b.manager.read_confirmed_snapshot(peer.session_id) is None
    elif event == "failed_edit":
        assert not tx.submit(b, ops=[dict(tx.MOVE, shape_id="absent")]).success
        assert b.doc.begin_calls == 0
    elif event == "bad_input":
        assert not tx.submit(b, allowed_changes=[{}]).success
        assert b.doc.begin_calls == 0
    elif event in {"undo", "redo"}:
        b.manager.undo(b.sid, redo=event == "redo")
    elif event == "bind":
        b.manager.bind_page(b.sid, 1)
    elif event == "transaction_page":
        monkeypatch.setattr(tx.native.Collection, "Item", tx.native.Collection.__call__, raising=False)
        b.manager._transaction_page(b.session, b.doc, dict(page_index=1, page_id=b.session.page_id))
    elif event == "host":
        b.manager.invalidate_host()
    elif event == "reconnect":
        b.conn.instance_generation += 1
        with pytest.raises(RuntimeError, match="STALE_SESSION"):
            b.manager.read_confirmed_snapshot(b.sid)
    elif event == "resume":
        b.doc.ActivePage.Shapes(1).PositionX += 1
        b.manager.set_paused(b.sid, False)
        assert b.session.revision == 1
    elif event == "restore":
        result = live.restore_checkpoint(b.sid, checkpoint["checkpoint_id"], "restore")
        assert not result.success and b.journal.get("restore")["status"] == "recovery_required"
    elif event == "detach":
        b.manager.detach(b.sid)
    elif event == "close":
        b.doc.Close = b.conn.app.Documents.values.clear
        assert b.manager.close(b.sid, expected_revision=0)["closed"]
    elif event == "recovery":
        b.doc.EndCommandGroup = tx.fail("unconfirmed end")
        assert tx.submit(b).code == "RECOVERY_REQUIRED" and b.session.recovery_required
    elif event == "timeout":
        queue = []

        def timeout(callback, **kwargs):
            queue.append(callback)
            return {"success": False, "error": "COM call timed out after 1s"}

        monkeypatch.setattr(b.conn, "safe_call", timeout)
        assert tx.submit(b).code == "OUTCOME_UNKNOWN"
        assert b.manager.read_confirmed_snapshot(b.sid) is None
        queue.pop()()  # accepted operation completes under the original lease
        assert b.journal.get("edit")["status"] == "committed"
    elif event == "receipt_failure":
        original = b.journal.set

        def fail_commit(request_id, status, result=None):
            if status == "committed":
                raise OSError("receipt write failed")
            original(request_id, status, result)

        monkeypatch.setattr(b.journal, "set", fail_commit)
        assert tx.submit(b).code == "OUTCOME_UNKNOWN" and b.session.recovery_required
    assert b.sid not in b.manager._snapshot_cache._entries


def test_ir_tracks_refs_without_suppressing_operations():
    raw = [dict(op="shape.create_rectangle", name="new", bounds=tx.BOUNDS),
           dict(op="shape.move", target="new", x=3, y=4),
           dict(op="connector.create", source_id="new", target_id="box", name="connector"),
           tx.MOVE, dict(tx.MOVE, x=42), dict(op="shape.delete", target="new")]
    batch = compile_batch(raw, allowed_changes=[{"object_id": "1", "properties": {"bounds"}}])
    assert compile_batch(batch) is batch and batch.validated
    assert batch.allowed_changes == [{"object_id": "1", "properties": ["bounds"]}]
    assert batch.compiled_ops[1].target_ref.kind == "virtual"
    assert batch.compiled_ops[3].target_ref.resolved_id == "1"
    assert batch.compiled_ops[-1].deletes_ref.value == "new"
    assert batch.op_families == {"shape", "connector"}
    assert batch.created_names == {"new", "connector"} and batch.deleted_refs == {"new"}
    assert batch.read_set == {"new", "box", "1"} and batch.write_set == {"1", "new", "connector"}
    assert [c.index for c in batch.final_intent_summary()] == [0, 1, 2, 4, 5]
    assert len(batch.operations) == len(batch.compiled_ops) == 6
    assert compile_batch(batch.operations, prevalidated=True, allowed_changes=batch.allowed_changes).batch_digest == batch.batch_digest
    with pytest.raises(FrozenInstanceError):
        batch.validated = False


@pytest.mark.parametrize("raw,allowed,reason", [
    ([dict(tx.MOVE, target="nonexistent")], None, "TARGET_CONFLICT"),
    ([tx.MOVE], [{}], "allowed_changes"),
    ([dict(op="shape.delete", target="box"), tx.MOVE], None, "deleted"),
    ([dict(op="shape.delete", shape_id="1"), tx.MOVE], None, "deleted"),
    ([dict(op="shape.create_rectangle", name="1", bounds=tx.BOUNDS)], None, "StaticID"),
    ([dict(op="shape.create_rectangle", name="v", bounds=tx.BOUNDS), dict(tx.MOVE, target="v")],
     None, "TARGET_CONFLICT"),
    ([dict(op="shape.create_rectangle", name="v", bounds=tx.BOUNDS),
      dict(op="shape.delete", target="v"), dict(op="connector.create", source_id="v", target_id="1")],
     None, "deleted"),
])
def test_ir_rejections_before_command_group(bridge, raw, allowed, reason):
    result = tx.submit(bridge, ops=raw, allowed_changes=allowed)
    assert not result.success and reason in result.error
    assert bridge.doc.begin_calls == bridge.doc.end_calls == bridge.session.revision == 0


@pytest.mark.parametrize("file_tool", [False, True])
def test_ir_live_validates_and_preflights_once_with_all_250_receipts(bridge, file_tool, tmp_path, monkeypatch):
    b = bridge
    validate, prepare, record = contracts.validate_batch, operations.prepare_operations, b.journal.set
    validations, preflights, progress = [], [], []

    def counted_validate(ops):
        validations.append(len(ops))
        return validate(ops)

    def counted_prepare(*args, **kwargs):
        preflights.append((b.doc.begin_calls, kwargs.get("compiled")))
        return prepare(*args, **kwargs)

    def observed(request_id, status, result=None):
        if status == "running" and result:
            progress.append(result["progress"]["completed"])
        record(request_id, status, result)

    monkeypatch.setattr(contracts, "validate_batch", counted_validate)
    monkeypatch.setattr(operations, "prepare_operations", counted_prepare)
    monkeypatch.setattr(live, "prepare_operations", counted_prepare)
    monkeypatch.setattr(b.journal, "set", observed)
    raw = [dict(tx.MOVE, x=i) for i in range(250)]
    if file_tool:
        path = tmp_path / "ops.json"
        path.write_bytes(json.dumps(raw).encode())
        result = live.apply_operation_file(b.sid, 0, "move", str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
                                           "edit", record_process=False)
    else:
        result = tx.submit(b, ops=raw)
    assert result.success, result.error
    assert validations == [250] and len(preflights) == 1
    assert preflights[0][0] == 0 and len(preflights[0][1].compiled_ops) == 250
    assert b.doc.begin_calls == b.doc.end_calls == b.session.revision == 1
    assert b.doc.ActivePage.Shapes(1).PositionX == 249
    receipt = b.journal.get("edit")
    assert receipt["status"] == "committed" and receipt["body"]["operations"] == raw
    assert [r["index"] for r in receipt["result"]["result"]["operations"]] == list(range(250))
    assert progress[0] == 1 and progress[-1] == 250 and len(progress) < 250
    print(f"\nIR file={file_tool} validations={len(validations)} preflights={len(preflights)} "
          f"receipts=250 progress commits={len(progress)}")


def test_ir_coalescing_keeps_exact_failure_progress(bridge, monkeypatch):
    def fail_after_seven(doc, ops, on_operation, **kwargs):
        for i in range(7):
            on_operation(dict(index=i, op="shape.move", shape_id="1"), len(ops))
        raise RuntimeError("operation 8 failed")

    monkeypatch.setattr(live, "apply_operations_raw", fail_after_seven)
    assert not tx.submit(bridge, ops=[tx.MOVE] * 250).success
    row = bridge.journal.get("edit")
    assert row["status"] == "rejected_or_rolled_back"
    assert row["result"]["progress"]["completed"] == 7
    assert bridge.doc.undo_calls == 1


def test_ir_prepared_proof_bound_to_batch_index_and_one_use(bridge):
    doc = bridge.doc
    batch = compile_batch([tx.MOVE])
    index = operations.ShapeIndex(doc.ActivePage)

    def prepare():
        operations.prepare_operations(doc, batch.operations, index=index, compiled=batch)

    def apply(idx=index, compiled=batch):
        return operations.apply_operations_raw(doc, compiled.operations, index=idx, compiled=compiled, prepared=True)

    with pytest.raises(ValueError, match="preflight"):
        apply()
    prepare()
    with pytest.raises(ValueError, match="preflight"):
        apply(operations.ShapeIndex(doc.ActivePage))
    with pytest.raises(ValueError, match="preflight"):
        apply(compiled=compile_batch([tx.MOVE]))
    prepare()
    with pytest.raises(ValueError, match="preflight"):
        operations.apply_operations_raw(doc, [dict(tx.MOVE, x=4)], index=index, compiled=batch, skip_prepare=True)
    prepare()
    with ThreadPoolExecutor(1) as pool:
        with pytest.raises(ValueError, match="preflight"):
            pool.submit(apply).result()
    prepare()
    doc.ActivePage = tx.native.Page(2)
    with pytest.raises(ValueError, match="page"):
        apply()
    doc.ActivePage = doc.pages_list[0]
    prepare()
    assert apply()[0]["shape_id"] == "1"
    with pytest.raises(ValueError, match="preflight"):
        apply()
    prepare()
    batch.operations[0]["x"] = 123
    with pytest.raises(ValueError, match="changed"):
        apply()
    assert doc.ActivePage.Shapes(1).PositionX == 20
    with pytest.raises(ValueError, match="not found"):
        operations.apply_operations_raw(doc, [dict(tx.MOVE, shape_id="absent")])


def test_ir_deletion_preflight_indexes_dimension_sources_once():
    doc = tx.native.Document()
    reads = []

    class Sentinel(tx.native.Shape):
        def __getattribute__(self, name):
            if name == "Type":
                reads.append(name)
            return super().__getattribute__(name)

    source, a, b, dimension = [tx.native.Shape(i, kind, 0, 0, 2, 2)
                                for i, kind in [(1, 1), (2, 1), (3, 1), (4, 14)]]
    link = SimpleNamespace(Point1=SimpleNamespace(Shape=source), Point2=SimpleNamespace(Shape=None))
    dimension.Dimension = SimpleNamespace(Type=0, Linear=link, TextShape=SimpleNamespace(StaticID=40))
    doc.ActivePage.Shapes.values.extend((source, a, b, dimension, Sentinel(5, 1, 0, 0, 1, 1)))

    def deletes(*ids):
        return [dict(op="shape.delete", shape_id=str(i)) for i in ids]

    with pytest.raises(ValueError, match="associated dimension"):
        operations.prepare_operations(doc, deletes(2, 3, 1))
    assert reads == ["Type"]
    reads.clear()
    assert len(operations.prepare_operations(doc, deletes(2, 3, 4, 1))) == 4
    assert reads == ["Type"]


def test_ir_250_op_preflight_speedup_and_order(bridge):
    doc = bridge.doc
    raw = [dict(tx.MOVE, x=i) for i in range(250)]

    def run(prepared):
        batch = compile_batch(raw)
        index = operations.ShapeIndex(doc.ActivePage)
        operations.prepare_operations(doc, batch.operations, compiled=batch, index=index)
        return operations.apply_operations_raw(doc, batch.operations, compiled=batch, index=index, prepared=prepared)

    once, twice = [], []
    for i in range(25):
        for prepared in (bool(i % 2), not bool(i % 2)):
            elapsed, rows = timed(run, prepared)
            assert [r["index"] for r in rows] == list(range(250))
            assert all(row["shape_id"] == "1" for row in rows)
            (once if prepared else twice).append(elapsed)
    print(f"\nIR 250 operations x25 compile+prepare+apply median single={median(once):.3f} ms "
          f"repeated={median(twice):.3f} ms speedup={median(twice)/median(once):.2f}x")
    assert median(once) < median(twice)
