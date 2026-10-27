"""Exercise the real Corel 2019 chain on task-owned documents only."""
from __future__ import annotations

import json
import sys
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from core.connection import ConnectionConfig, close_connection, get_connection, init_connection
from core.constants import SOURCE
from core.sessions import semantic_document, session_manager
from core.verification import reopened_content, differences
from tools import live


def require(result):
    if not result.success:
        raise AssertionError(result.model_dump())
    return result.data


def main():
    (ROOT / "evidence").mkdir(parents=True, exist_ok=True)
    out = ROOT / "work" / ("native-chain-" + uuid.uuid4().hex[:8])
    out.mkdir(parents=True, exist_ok=True)
    report = {"status": "running", "checks": {}}
    try:
        assert init_connection(ConnectionConfig(app_name="CorelDRAW.Application.21", attach_policy="attach_or_launch")), get_connection().status.last_error
        report["host"] = require(live.corel_status())
        report["constants"] = dict(SOURCE)
        session = require(live.create_new_document(210, 148))
        sid = session["session_id"]
        operations = [
            {"op": "shape.create_rectangle", "name": "protected", "bounds": {"x": 15, "y": 15, "width": 40, "height": 25}},
            {"op": "text.create_artistic", "name": "fault-label", "text": "断层 F1 α² H₂O", "font_family": "Microsoft YaHei", "fallback_font_family": "Segoe UI", "font_size_pt": 14,
             "bounds": {"x": 15, "y": 55, "width": 100, "height": 12}},
            {"op": "shape.create_curve", "name": "fault", "paths": [{"start": [100, 20], "closed": False,
             "segments": [{"kind": "cubic", "end": [135, 105], "c1": [105, 45], "c2": [110, 80]}]}]},
        ]
        created = require(live.apply_operations(sid, 0, "native acceptance create", operations, request_id=uuid.uuid4().hex))
        before = require(live.inspect_document(sid))["result"]
        report["before"] = before
        assert {s["type"] for s in before["shapes"]} == {"rectangle", "text", "curve"}
        label = next(s for s in before["shapes"] if s["type"] == "text")
        conn = get_connection()
        def font_ranges():
            from core.operations import ShapeIndex
            original = session_manager._resolve_document(session_manager.get(sid))
            story = ShapeIndex(original.ActivePage).resolve(label["shape_id"]).Text.Story
            return [{"character":str(story.Characters(i+1,1).Text), "font":str(story.Characters(i+1,1).Font)} for i in range(len(str(story.Text)))]
        fonts_before = conn._com_thread.call(font_ranges)
        assert next(item["font"] for item in fonts_before if item["character"] == "₂") == "Segoe UI", fonts_before
        require(live.apply_operations(sid, created["revision"], "only rename the fault", [
            {"op": "text.set_content", "shape_id": label["shape_id"], "value": "断层 F2 α² H₂O"}], request_id=uuid.uuid4().hex))
        after = require(live.inspect_document(sid))["result"]
        protected_before = [s for s in before["shapes"] if s["shape_id"] != label["shape_id"]]
        protected_after = [s for s in after["shapes"] if s["shape_id"] != label["shape_id"]]
        assert protected_before == protected_after
        assert next(s for s in after["shapes"] if s["type"] == "text")["text"] == "断层 F2 α² H₂O"
        fonts_after = conn._com_thread.call(font_ranges)
        assert [item["font"] for item in fonts_before] == [item["font"] for item in fonts_after]
        report["font_ranges_before"] = fonts_before
        report["font_ranges_after"] = fonts_after
        report["checks"]["explicit_fallback_preserved_on_local_edit"] = True
        report["checks"]["native_objects_and_local_preservation"] = True
        report["save_as"] = require(live.save_document_as(sid, str(out / "原生链路.cdr"), overwrite=True))
        report["copy"] = require(live.save_document_copy(sid, str(out / "检查点副本.cdr"), overwrite=True))
        conn = get_connection()

        def reopen():
            original = session_manager._resolve_document(session_manager.get(sid))
            expected = semantic_document(original)
            other = conn.app.OpenDocument(str(out / "检查点副本.cdr"))
            try:
                observed = semantic_document(other)
                if reopened_content(observed) != reopened_content(expected):
                    report["reopen_expected"] = expected
                    report["reopen_observed"] = observed
                    raise AssertionError(differences(reopened_content(expected), reopened_content(observed)))
                return {"equal": True, "pages": int(other.Pages.Count)}
            finally:
                other.Close()
        report["reopen"] = conn._com_thread.call(reopen)
        report["preview"] = require(live.render_preview(sid, str(out / "原生链路.png"), 1200, overwrite=True))
        report["artifacts"] = {name: str(out / name) for name in ("原生链路.cdr", "检查点副本.cdr", "原生链路.png")}
        conn._com_thread.call(lambda: session_manager._resolve_document(session_manager.get(sid)).Close())
        report["status"] = "passed"
    except Exception:
        report["status"] = "failed"
        report["traceback"] = traceback.format_exc()
    finally:
        path = ROOT / "evidence" / "native-chain.json"
        if report["status"] == "failed":
            with (ROOT / "evidence" / "native-failures.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(report, ensure_ascii=False, default=str) + "\n")
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        close_connection()
    print(json.dumps({"status": report["status"], "checks": report["checks"], "evidence": str(path),
                      "error": report.get("traceback")}, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
