"""Actual v21 empty-CJK refill resolves dormant Latin metadata, keeping used glyphs."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from core.verification import check_patch


def native_pair():
    fixture = json.loads((Path(__file__).parent / 'fixtures/text/native-empty-cjk-refill.json').read_text(encoding='utf8'))
    old, new = fixture['before'], fixture['after']
    # The direct font-method probe omits the production operation's top-left
    # anchor restoration. Keep that independent geometry behavior fixed here.
    for key in ('x', 'y'):
        new['bounds'][key] = old['bounds'][key]
    state = lambda shape: {'canvas': {}, 'layers': [], 'native_unit': 3,
                           'reference_point': 1, 'shapes': [shape]}
    return state(old), state(new)


def verify(old, new):
    return check_patch(old, new, [{'op': 'text.set_content', 'target': '5',
        'value': new['shapes'][0]['text']}], [{'shape_id': '5'}])


def test_real_empty_refill_only_resolves_unused_latin_technology_and_version():
    old, new = native_pair()
    original = deepcopy((old, new))
    assert verify(old, new)['protected_objects_unchanged']
    assert (old, new) == original


@pytest.mark.parametrize('script,key,value', [
    ('farEast', 'font', 'Wrong face'), ('farEast', 'technology', 'wrong'),
    ('farEast', 'version', 'wrong'), ('farEast', 'size', '9999'),
    ('latin', 'font', 'Wrong dormant face'), ('latin', 'charset', '99'),
    ('latin', 'weight', '128'), ('RTL', 'version', 'wrong')])
def test_real_empty_refill_rejects_other_native_character_changes(script, key, value):
    old, new = native_pair()
    new['shapes'][0]['native_styles']['character'][script][key] = value
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        verify(old, new)


@pytest.mark.parametrize('field,value', [('Font', 'Wrong glyph face'), ('Size', 17),
                                         ('Bold', True), ('CharSet', 0)])
def test_empty_refill_checks_actual_glyph_format_not_just_root_style(field, value):
    old, new = native_pair()
    new['shapes'][0]['text_runs'][0][field] = value
    with pytest.raises(RuntimeError):
        verify(old, new)


@pytest.mark.parametrize('change', ['nonempty_before', 'latin_after', 'mixed_after',
                                   'unknown_script', 'no_runs', 'lost_glyphs'])
def test_empty_refill_exception_requires_unambiguous_cjk_and_complete_native_runs(change):
    old, new = native_pair()
    shape = new['shapes'][0]
    if change == 'nonempty_before':
        old['shapes'][0]['text'] = '旧文字'
    elif change in {'latin_after', 'mixed_after', 'unknown_script'}:
        shape['text'] = {'latin_after': 'Refill', 'mixed_after': 'Refill中文',
                         'unknown_script': 'עברית'}[change]
        shape['text_runs'][0]['Text'] = shape['text']
    elif change == 'no_runs':
        shape['text_runs'] = []
    else:
        shape['text_runs'][0]['Text'] = shape['text'][:-1]
    with pytest.raises(RuntimeError):
        verify(old, new)
