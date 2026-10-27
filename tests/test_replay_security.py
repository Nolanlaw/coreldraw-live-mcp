import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.replay import frames_for_rows, build_replay
from core.journal import Journal


def recorded(tmp_path, svg=True):
    png = tmp_path / 'frame.png'
    png.write_bytes(b'\x89PNG\r\n\x1a\nfixture')
    preview = {'path': str(png), 'sha256': hashlib.sha256(png.read_bytes()).hexdigest()}
    if svg:
        vector = tmp_path / 'frame.svg'
        vector.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path id="fault" d="M0 0L10 10"/></svg>', encoding='utf-8')
        preview['vector'] = {'path': str(vector), 'sha256': hashlib.sha256(vector.read_bytes()).hexdigest()}
    return {'id': 'confirmed', 'status': 'committed',
            'body': {'session_id': 's', 'label': '</script><img src=https://invalid.example>',
                     'operations': [{}, {}]},
            'result': {'preview': preview, 'result': {'after': {'shapes': []}, 'operations': [
                {'index': 0, 'op': 'shape.create_curve', 'shape_id': '42', 'name': 'fault'},
                {'index': 1, 'op': 'outline.set', 'shape_id': '42', 'name': 'fault'}]}}}


def test_only_committed_history_and_real_saved_order_are_replayed(tmp_path):
    row = recorded(tmp_path)
    frames = frames_for_rows([{**row, 'status': 'rejected_or_rolled_back'}, row])
    assert len(frames) == 1
    assert frames[0]['order'] == [{'name': 'fault', 'shape_id': '42', 'operation': 'shape.create_curve', 'command_index': 0}]
    assert frames[0]['svg'].startswith('<svg')
    Path(row['result']['preview']['vector']['path']).write_text('<svg/>')
    with pytest.raises(RuntimeError, match='SVG snapshot changed'):
        frames_for_rows([row])


def test_missing_historical_vectors_remain_explicit_and_json_cannot_break_script(tmp_path):
    row = recorded(tmp_path, svg=False)
    result = build_replay([row], tmp_path / 'replay.html')
    html = (tmp_path / 'replay.html').read_text(encoding='utf-8')
    assert '</script><img src=https://invalid.example>' not in html
    assert '\\u003c/script>' in html
    assert result['vector_frames'] == 0 and result['model_calls'] == result['host_mutations'] == 0
    assert result['original_pen_motion'] is False
    assert frames_for_rows([row])[0]['svg'] is None


def test_native_png_bytes_are_checked_before_presentation(tmp_path):
    row = recorded(tmp_path)
    Path(row['result']['preview']['path']).write_bytes(b'changed')
    with pytest.raises(RuntimeError, match='preview changed'):
        frames_for_rows([row])


def test_checkpoint_can_be_selected_after_explicit_reattach_to_same_native_file(tmp_path):
    journal = Journal(tmp_path / 'journal.sqlite3')
    source = str(tmp_path / 'mother.cdr')
    receipt = {'path': str(tmp_path / 'cp.cdr'), 'sha256': 'a' * 64, 'source_path': source,
               'content_fingerprint': 'native', 'native_reopen_verified': True, 'association_preserved': True}
    cp = journal.add_checkpoint('old_session', receipt)
    assert journal.checkpoint(cp['checkpoint_id'], 'reattached', source)['receipt'] == receipt
    assert len(journal.checkpoints('reattached', source)) == 1
    with pytest.raises(ValueError):
        journal.checkpoint(cp['checkpoint_id'], 'reattached', str(tmp_path / 'other.cdr'))
