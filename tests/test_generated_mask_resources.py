"""Only content-proven internal bitmap aliases can share a semantic identity."""
from copy import deepcopy
from pathlib import Path
import sys
import struct
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))

NAME = '01234567-89ab-cdef-0123-456789abcdef.1.colorbitmap'
RESOURCE = {'format': 'cdr_embedded_pattern_v1', 'bytes': 115654, 'sha256': 'a' * 64}


def style(name=NAME):
    return {'fill': {'type': '1'}, 'transparency': {'mode': '9', 'startTransparency': '0.4',
            'fill': {'type': '9', 'fillName': name, 'tilingWidth': '352401', 'angle': '0'}}}


def test_internal_alias_is_rebound_only_to_complete_resource_content():
    from core.advanced_fills import bind_transparency_resource, generated_transparency_name
    one = style()
    two = style('fedcba98-7654-3210-fedc-ba9876543210.27.colorbitmap')
    assert generated_transparency_name(one) == NAME
    assert bind_transparency_resource(one, RESOURCE) == bind_transparency_resource(two, RESOURCE)
    assert one['transparency']['fill']['fillName'] == NAME  # No cache/source mutation.
    changed = {**RESOURCE, 'sha256': 'b' * 64}
    assert bind_transparency_resource(one, RESOURCE) != bind_transparency_resource(two, changed)
    two['transparency']['fill']['tilingWidth'] = '352402'
    assert bind_transparency_resource(one, RESOURCE) != bind_transparency_resource(two, RESOURCE)


@pytest.mark.parametrize('name', ['user-pattern.png', 'named.colorbitmap', '../styles/x', '', None])
def test_other_resource_names_are_never_ignored(name):
    from core.advanced_fills import bind_transparency_resource, generated_transparency_name
    assert generated_transparency_name(style(name)) is None
    with pytest.raises(RuntimeError, match='RESOURCE_READBACK_FAILED'):
        bind_transparency_resource(style(name), RESOURCE)


@pytest.mark.parametrize('resource', [None, {}, {**RESOURCE, 'bytes': 0},
    {**RESOURCE, 'bytes': True}, {**RESOURCE, 'sha256': 'bad'}, {**RESOURCE, 'format': 'unknown'}])
def test_missing_or_invalid_payload_proof_cannot_qualify(resource):
    from core.advanced_fills import bind_transparency_resource
    with pytest.raises(RuntimeError, match='RESOURCE_READBACK_FAILED'):
        bind_transparency_resource(style(), resource)


def native_mask():
    data = bytearray(118)
    data[:4] = b'UI\0\0'
    struct.pack_into('<I', data, 4, len(data))
    struct.pack_into('<I', data, 12, 32)
    data[32:34] = b'RI'
    for offset, value in {34: 86, 42: 78, 46: 99, 50: 1, 54: 3, 58: 2,
                          62: 1, 66: 8, 70: 4, 74: 8}.items():
        struct.pack_into('<I', data, offset, value)
    data[110:] = bytes([1, 2, 3, 99, 4, 5, 6, 98])
    return data


def test_generated_gray_mask_ignores_only_proven_row_padding():
    from core.advanced_fills import generated_mask_digest, bind_transparency_resource
    first = native_mask()
    second = bytearray(first)
    second[113] = 42
    second[117] = 43
    resource = generated_mask_digest(first)
    assert resource == generated_mask_digest(second)
    assert resource['format'] == 'cdr_generated_ri_mask_v1'
    assert resource['row_padding_bytes'] == 1
    bind_transparency_resource(style(), resource)
    for position in (0, 24, 82, 110, 112, 114, 116):
        changed = bytearray(first)
        changed[position] ^= 1
        assert generated_mask_digest(changed) != resource


@pytest.mark.parametrize('offset,value', [(4, 117), (12, 31), (34, 85), (42, 77),
    (46, 5), (50, 2), (54, 0), (58, 0), (62, 2), (66, 24), (70, 5), (74, 7)])
def test_unrecognized_mask_layout_keeps_complete_raw_digest(offset, value):
    from core.advanced_fills import generated_mask_digest
    import hashlib
    data = native_mask()
    struct.pack_into('<I', data, offset, value)
    resource = generated_mask_digest(data)
    assert resource == {'format': 'cdr_embedded_pattern_v1', 'bytes': len(data),
                        'sha256': hashlib.sha256(data).hexdigest()}


def bitmap_archive(data):
    from io import BytesIO
    from zipfile import ZipFile
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        archive.writestr('content/data/Bitmaps.dat', data)
    stream.seek(0)
    return ZipFile(stream)


def test_single_embedded_cdr_bitmap_has_same_complete_mask_identity():
    from core.advanced_fills import generated_mask_digest, embedded_resource_digest
    payload = native_mask()
    for resource_id in (5, 99):
        with bitmap_archive(struct.pack('<II', resource_id, 1) + payload) as archive:
            assert embedded_resource_digest(archive, None, generated_mask=True) == generated_mask_digest(payload)
    changed = bytearray(payload)
    changed[110] ^= 1
    with bitmap_archive(struct.pack('<II', 5, 1) + changed) as archive:
        assert embedded_resource_digest(archive, None, generated_mask=True) != generated_mask_digest(payload)


@pytest.mark.parametrize('data', [b'', struct.pack('<II', 0, 1), struct.pack('<II', 5, 2),
    struct.pack('<II', 5, 1) + native_mask() + b'extra'])
def test_unrecognized_or_multiple_embedded_bitmaps_are_not_guessed(data):
    from core.advanced_fills import embedded_resource_digest
    with bitmap_archive(data) as archive:
        with pytest.raises(RuntimeError, match='RESOURCE_READBACK_FAILED'):
            embedded_resource_digest(archive, None, generated_mask=True)
