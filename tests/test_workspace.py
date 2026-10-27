import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.journal import Journal


def commit(journal, request_id, session_id='session', result=None):
    journal.claim(request_id, {'session_id': session_id, 'label': request_id, 'operations': []})
    journal.set(request_id, 'committed', result or {'verification': {'after': request_id}})


def test_preview_attachment_does_not_reorder_confirmed_native_history(tmp_path):
    journal = Journal(tmp_path / 'events.sqlite3')
    commit(journal, 'first')
    commit(journal, 'second')
    journal.attach_preview('first', 'first', {'path': 'first.png', 'sha256': 'unused'})
    assert [row['id'] for row in journal.committed('session')] == ['first', 'second']


def test_history_exposes_running_progress_and_keeps_failed_out_of_committed(tmp_path):
    journal = Journal(tmp_path / 'events.sqlite3')
    journal.claim('running', {'session_id': 'session', 'operations': []})
    journal.set('running', 'running', {'progress': {'completed': 2, 'total': 5, 'object_name': 'fault'}})
    journal.claim('failed', {'session_id': 'session', 'operations': []})
    journal.set('failed', 'rejected_or_rolled_back', {'error': 'native failure'})
    assert {row['status'] for row in journal.history('session')} == {'running', 'rejected_or_rolled_back'}
    assert journal.get('running')['result']['progress']['object_name'] == 'fault'
    assert journal.committed('session') == []
    with pytest.raises(ValueError):
        journal.history('session', limit=0)


def test_checkpoints_are_immutable_records_and_scoped_to_their_session(tmp_path):
    journal = Journal(tmp_path / 'events.sqlite3')
    receipt = {'path': str(tmp_path / 'checkpoint.cdr'), 'sha256': 'a' * 64,
               'source_path': str(tmp_path / 'mother.cdr'), 'content_fingerprint': 'verified-native',
               'native_reopen_verified': True, 'association_preserved': True}
    checkpoint = journal.add_checkpoint('owner', receipt)
    assert journal.checkpoints('owner')[0]['checkpoint_id'] == checkpoint['checkpoint_id']
    assert journal.checkpoints('other') == []
    assert journal.checkpoint(checkpoint['checkpoint_id'], 'owner')['receipt'] == receipt
    with pytest.raises(ValueError):
        journal.checkpoint(checkpoint['checkpoint_id'], 'other')
    with pytest.raises(ValueError):
        journal.add_checkpoint('owner', {**receipt, 'native_reopen_verified': False})
    assert json.loads(json.dumps(checkpoint)) == checkpoint
