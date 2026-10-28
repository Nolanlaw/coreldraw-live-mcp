"""Contract and preservation checks for bitmap import and native tracing."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.contracts import validate_batch
from core.operations import _bitmap_source
from core.verification import check_patch


def state():
    return {'canvas': {}, 'native_unit': 3, 'reference_point': 0, 'layers': [{'name': 'art'}],
            'shapes': [{'shape_id': '1', 'name': 'source', 'type': 'bitmap', 'layer': 'art',
                        'parent_path': [], 'bounds': {'x': 0}}]}


def test_bitmap_contract_has_bounded_parameters():
    operations = validate_batch([{'op': 'bitmap.trace', 'shape_id': '1', 'trace_type': 'line_art',
                                  'detail_percent': 50, 'remove_background': False}])
    assert operations[0]['detail_percent'] == 50
    with pytest.raises(ValueError):
        validate_batch([{'op': 'bitmap.trace', 'shape_id': '1', 'detail_percent': 101}])


def test_native_trace_preserves_source_and_accounts_for_group_children():
    before = state()
    after = copy.deepcopy(before)
    after['shapes'] += [
        {'shape_id': '2', 'name': 'trace', 'type': 'group', 'layer': 'art', 'parent_path': [], 'bounds': {'x': 0}},
        {'shape_id': '3', 'name': 'curve', 'type': 'curve', 'layer': 'art', 'parent_path': ['2'], 'bounds': {'x': 0}},
    ]
    op = {'op': 'bitmap.trace', 'shape_id': '1'}
    receipt = {'shape_id': '2', 'created_ids': ['2', '3'], 'source_shape_id': '1'}
    assert check_patch(before, after, [op], [receipt])['created'] == ['2', '3']
    after['shapes'][0]['bounds']['x'] = 10
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        check_patch(before, after, [op], [receipt])


def test_bitmap_source_is_absolute_and_hash_checked(tmp_path):
    source = tmp_path / 'fixture.png'
    source.write_bytes(b'test fixture')
    digest = _bitmap_source({'path': str(source)})
    assert len(digest) == 64
    assert _bitmap_source({'path': str(source), 'source_sha256': digest.upper()}) == digest
    with pytest.raises(ValueError, match='SHA-256'):
        _bitmap_source({'path': str(source), 'source_sha256': '0' * 64})
    with pytest.raises(ValueError, match='absolute'):
        _bitmap_source({'path': 'relative.png'})
