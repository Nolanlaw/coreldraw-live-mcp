"""CDR resolves unused font defaults; used glyph faces remain protected."""
from copy import deepcopy

import pytest

from core.verification import reopened_content, differences


def text_state(text):
    faces = {
        script: {"font": font, "charset": 0, "technology": 1, "version": 2,
                 "size": 12, "bold": False, "fontdoc": "0123456789abcdef"}
        for script, font in (("latin", "Arial"), ("farEast", "SimSun"), ("RTL", "Arial"))
    }
    return {
        "unit": 3, "origin": [0, 0],
        "pages": [{"canvas": {"native_units_to_mm": 1}, "shapes": [{
            "shape_id": "7", "native_type": 6, "parent_path": [],
            "text_runs": [{"Text": text, "Font": "Arial", "Size": 12,
                           "native_styles": {"character": faces}}],
        }]}],
    }


def face(state, script):
    return state["pages"][0]["shapes"][0]["text_runs"][0]["native_styles"]["character"][script]


@pytest.mark.parametrize("text,used,unused", [("Latin 12", "latin", "farEast"), ("地层", "farEast", "latin"), ("90.00°", "latin", "RTL"), ("Symbol Aα", "latin", "RTL")])
def test_unused_font_resolution_is_normalized_but_used_glyph_face_is_protected(text, used, unused):
    before = text_state(text)
    after = deepcopy(before)
    face(after, unused).update(font="Resolved default", charset=134, technology=2, version=9)
    face(after, used)["fontdoc"] = "fedcba9876543210"
    assert not differences(reopened_content(before), reopened_content(after))
    for key, value in (("font", "Wrong used face"), ("charset", 77), ("technology", 7), ("version", 88)):
        wrong = deepcopy(after)
        face(wrong, used)[key] = value
        assert differences(reopened_content(before), reopened_content(wrong)), key


@pytest.mark.parametrize("text", ["Latin地层", "עברית", "עברית90°", "😀"])
def test_ambiguous_or_mixed_script_keeps_all_font_descriptors(text):
    before = text_state(text)
    for script in ("latin", "farEast", "RTL"):
        after = deepcopy(before)
        face(after, script)["font"] = "Changed face"
        assert differences(reopened_content(before), reopened_content(after)), script


def test_unused_script_resolution_cannot_hide_size_weight_or_native_font_change():
    before = text_state("Latin")
    for key, value in (("size", 17), ("bold", True)):
        after = deepcopy(before)
        face(after, "farEast")[key] = value
        assert differences(reopened_content(before), reopened_content(after)), key
    after = deepcopy(before)
    after["pages"][0]["shapes"][0]["text_runs"][0]["Font"] = "Wrong native font"
    assert differences(reopened_content(before), reopened_content(after))


def test_empty_uniform_text_reopen_handles_only_the_two_observed_inactive_default_whites():
    before=text_state('')
    shape=before['pages'][0]['shapes'][0]
    shape.update(text='',text_runs=[],native_styles={'fill':{'type':'1','primaryColor':'real CMYK black',
        'secondaryColor':'CMYK,USER,0,0,0,0,100,00000000-0000-0000-0000-000000000000'}})
    after=deepcopy(before)
    target=after['pages'][0]['shapes'][0]
    target['native_styles']['fill']['secondaryColor']='RGB255,USER,255,255,255,100,00000000-0000-0000-0000-000000000000'
    assert not differences(reopened_content(before),reopened_content(after))
    target['native_styles']['fill']['primaryColor']='wrong RGB ink'
    assert differences(reopened_content(before),reopened_content(after))
    target['native_styles']['fill']['primaryColor']='real CMYK black'
    target['native_styles']['fill']['secondaryColor']='custom nonwhite secondary'
    assert differences(reopened_content(before),reopened_content(after))
    target['native_styles']['fill']['secondaryColor']='RGB255,USER,255,255,255,100,00000000-0000-0000-0000-000000000000'
    shape['text']=target['text']='A'  # A nonempty object retains full paint comparison.
    assert differences(reopened_content(before),reopened_content(after))


def test_degree_label_normalization_keeps_dormant_font_style_and_used_glyphs():
    before=text_state('90°')
    for script,key,value in [('RTL','size',17),('RTL','bold',True),('latin','font','Wrong face')]:
        after=deepcopy(before);face(after,script)[key]=value
        assert differences(reopened_content(before),reopened_content(after)),(script,key)
    after=deepcopy(before)
    after['pages'][0]['shapes'][0]['text_runs'][0]['Text']='91°'
    assert differences(reopened_content(before),reopened_content(after))


def test_unused_symbol_master_uses_same_reopen_rules_and_protects_actual_glyphs():
    before = text_state('Symbol Aα')
    master = before['pages'][0]['shapes'].pop()
    before['symbol_library'] = [{'name': 'unused', 'instances': [], 'instance_ids': [],
                                 'definition_shapes': [master]}]
    after = deepcopy(before)
    row = after['symbol_library'][0]['definition_shapes'][0]['text_runs'][0]
    row['native_styles']['character']['RTL'].update(font='Resolved Arabic default', charset=178)
    row['native_styles']['character']['farEast'].update(font='Resolved CJK default', charset=134)
    assert not differences(reopened_content(before), reopened_content(after))
    for target, key, value in ((row, 'Font', 'Wrong actual font'),
                               (row['native_styles']['character']['latin'], 'font', 'Wrong used face'),
                               (row['native_styles']['character']['RTL'], 'bold', True)):
        original = target[key]
        target[key] = value
        assert differences(reopened_content(before), reopened_content(after)), key
        target[key] = original


def test_symbol_membership_rebinds_to_native_page_instances_at_reopen():
    before = text_state('A')
    before['symbol_library'] = [{'name': 'marker', 'instances': ['7'], 'instance_ids': ['7'],
                                 'definition_shapes': []}]
    after = deepcopy(before)
    after['pages'][0]['shapes'][0]['shape_id'] = '42'
    after['symbol_library'][0].update(instances=['42'], instance_ids=['42'])
    assert not differences(reopened_content(before), reopened_content(after))
    after['symbol_library'][0]['instance_ids'] = ['missing']
    assert differences(reopened_content(before), reopened_content(after))


def test_native_ltr_mixed_cjk_latin_range_only_normalizes_unused_rtl_identity():
    before=text_state('长度=80.0 毫米')
    before['pages'][0]['shapes'][0]['text_runs'][0]['native_styles']['paragraph']={'RTL':'0'}
    original=deepcopy(before);after=deepcopy(before)
    face(after,'RTL').update(font='Resolved Arabic default',charset=178,technology=2,version=9)
    assert not differences(reopened_content(before),reopened_content(after))
    assert before==original
    for script in ('latin','farEast'):
        wrong=deepcopy(after);face(wrong,script)['font']='Wrong used face'
        assert differences(reopened_content(before),reopened_content(wrong)),script
    for key,value in (('size',17),('bold',True)):
        wrong=deepcopy(after);face(wrong,'RTL')[key]=value
        assert differences(reopened_content(before),reopened_content(wrong)),key


@pytest.mark.parametrize('text,rtl',[('长度=80.0 עברית','0'),('长度=80.0 毫米','1'),('长度=80.0 毫米',None)])
def test_mixed_range_with_unknown_or_rtl_direction_retains_rtl_face(text,rtl):
    before=text_state(text)
    if rtl is not None:before['pages'][0]['shapes'][0]['text_runs'][0]['native_styles']['paragraph']={'RTL':rtl}
    after=deepcopy(before);face(after,'RTL')['font']='Wrong possibly used face'
    assert differences(reopened_content(before),reopened_content(after))
