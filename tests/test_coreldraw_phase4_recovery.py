"""Only a fully verified, fresh working copy may become writable."""
from pathlib import Path

import pytest

from test_coreldraw_phase1_tx_protocol import bridge, saved_drawing, live, native


@pytest.mark.parametrize("fault", ["source", "other", "path", "activation", "postcheck", None])
def test_restore_binding_publication(bridge, tmp_path, fault):
    b = bridge
    source = saved_drawing(b, tmp_path)
    content = live._state_fingerprint(live.reopened_content(live.semantic_document(b.doc)))
    cp = b.journal.add_checkpoint(b.sid, {**live._file_receipt(source), "source_path": str(source),
        "native_reopen_verified": True, "association_preserved": True, "content_fingerprint": content})
    app = b.conn.app
    other = native.Document()
    app.Documents.values.append(other)
    closed = []
    b.doc.Close = other.Close = lambda: closed.append(True)
    opened = []

    def open_copy(filename):
        if fault == "source":
            return b.doc
        doc = other if fault == "other" else native.Document()
        doc.pages_list = b.doc.pages_list
        doc.ActivePage = b.doc.ActivePage
        path = source if fault == "path" else Path(filename)
        doc.FullFileName = str(path)
        doc.FilePath, doc.FileName = str(path.parent), path.name
        doc.Application = app
        doc.Close = lambda: closed.append(True)
        if doc is not other:
            app.Documents.values.append(doc)
        opened.append(doc)

        def activate():
            assert len(b.manager._sessions) == 1
            if fault == "activation":
                raise ValueError("activation failed")
            if fault == "postcheck":
                doc.FullFileName = str(source)
            app.ActiveDocument = doc

        doc.Activate = activate
        return doc

    app.OpenDocument = open_copy
    result = live.restore_checkpoint(b.sid, cp["checkpoint_id"], "recover")
    assert not closed and source.read_bytes() == b"saved drawing"
    if fault:
        assert not result.success and result.code == "RESTORE_FAILED"
        assert "new_session_id" not in result.details
        assert b.journal.get("recover")["status"] == "recovery_required"
        assert list(b.manager._sessions) == [b.sid]
        assert list(b.manager._documents.values()) == [b.doc]
        assert not b.manager._pending_pages
    else:
        assert result.success, result.error
        session = result.data["result"]["new_session"]
        assert b.manager._documents[session["identity_token"]] is opened[0]
        assert session["session_id"] != b.sid
        assert live.restore_checkpoint(b.sid, cp["checkpoint_id"], "recover").success
        assert len(opened) == 1
