"""Native identity and command acknowledgements at the session boundary."""
import copy

import pytest

from test_coreldraw_phase1_tx_protocol import bridge, submit


@pytest.mark.parametrize("when", ["begin", "action", "end", "verification", "generation", "page"])
def test_identity_loss_never_commits_or_undoes(bridge, when):
    b = bridge
    peer = b.manager.attach_active()
    calls = []

    def detach(*args):
        b.conn.app.Documents.values.clear()

    def action(doc, before):
        calls.append(doc)
        if when == "action":
            detach()
            raise ValueError("interrupted")
        if when == "generation":
            b.conn.instance_generation += 1
        if when == "page":
            doc.pages_list[0] = copy.copy(doc.ActivePage)

    def verify(doc, before, after, value):
        if when == "verification":
            detach()

    if when == "begin":
        b.doc.BeginCommandGroup = detach
    if when == "end":
        b.doc.EndCommandGroup = detach
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.execute(b.sid, action, mutation=True, with_before_snapshot=True, postflight=verify)
    assert when != "begin" or not calls
    assert b.session.recovery_required and peer.recovery_required
    assert b.session.revision == b.doc.undo_calls == 0
    assert not b.manager._undo[b.sid]


def test_lost_begin_ack_locks_all_aliases(bridge):
    b = bridge
    peer = b.manager.attach_active()

    def lost(label):
        b.doc.begin_calls += 1
        raise RuntimeError("ack lost")

    b.doc.BeginCommandGroup = lost
    assert submit(b).code == "RECOVERY_REQUIRED"
    receipt = b.journal.get("edit")
    assert receipt["status"] == "recovery_required"
    assert "BeginCommandGroup" in receipt["result"]["error"]
    assert b.session.recovery_required and peer.recovery_required
    assert submit(b, "another").code == "RECOVERY_REQUIRED"
    assert (b.doc.begin_calls, b.doc.end_calls, b.doc.undo_calls) == (1, 0, 0)
