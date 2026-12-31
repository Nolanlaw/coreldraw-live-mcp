import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from core.journal import Journal
from core.sessions import SessionManager
from tools import live


@pytest.mark.parametrize("field", ["body", "result"])
def test_corrupt_row_visible_but_not_replayable(tmp_path, monkeypatch, field):
    journal = Journal(tmp_path / "events.db")
    monkeypatch.setattr(live, "get_journal", lambda: journal)
    monkeypatch.setattr(live, "session_manager", SessionManager())
    try:
        body = {"session_id": "s", "label": "batch"}
        for key in ("good", "bad"):
            journal.claim(key, body)
            journal.set(key, "committed", {"preview": {"path": "p.png"}})
        with journal.connect() as db:
            db.execute(f"UPDATE requests SET {field}='{{' WHERE id='bad'")
        for _ in range(2):
            bad, good = journal.history()
            assert bad["corrupt"] and not bad["replayable"] and good["id"] == "good"
        data = live.get_execution_state()
        assert data.success, data.error
        bad, good = data.data["history"]
        assert bad["corrupt"] and not bad["replayable"] and good["replayable"]
        for read in (lambda: journal.claim("bad", body), lambda: journal.get("bad"),
                     lambda: journal.committed("s")):
            with pytest.raises((ValueError, RuntimeError)):
                read()
    finally:
        journal.close()
