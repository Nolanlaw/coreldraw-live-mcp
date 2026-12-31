"""Offline proofs of transaction order, scope, final intent and preflight compatibility."""
from copy import deepcopy

import pytest

from core import (
    preflight_fonts, preflight_ink, preflight_inputs, preflight_page, preflight_raster,
    preflight_report, preflight_text, production_preflight, verification,
)
from core.verify import (
    delta, final, flow, hierarchy, intent, pipeline, preservation, proofs, reopen, resources, targets,
)


def test_verification_facade_keeps_all_historical_bindings():
    names = """
    ADVANCED_FILL_OPS ARTISTIC_CREATE BITMAP_OPERATION_NAMES BLENDS CLONE_OP_NAMES
    CORNER_OP_NAMES CREATE_EFFECT_TYPES DIMENSION_DETACH DIMENSION_OPS EFFECT_LIFECYCLE
    MESH_AFFINE_OPS MESH_FILL_OPS MESH_NODE_OP NODE_TOPOLOGY_OP_NAMES SPECIAL_FILL_OPS
    TEXT_FLOW_OP_NAMES TEXT_PATH_OP_NAMES _BITMAP_FRAME _TRANSFORMS _bind_targets
    _creates_shape _curve_box _curve_matches _final_curve_readback _requested_curve _resolve_id
    _restrict_permissions _transform_curve _validate_patch_inputs _verify_final_fill
    _verify_final_intent _verify_final_outline _verify_final_transparency _verify_flow_chain
    artistic_edit_permissions artistic_fill_permissions canonical_dimension_parts check_patch
    clone_patch_permissions color_matches corner_parameters deepcopy differences
    dimension_restoration_differences empty_cjk_refill_character_unchanged math
    mesh_affine_parameters reopened_content style_field symbol_patch_permissions
    table_patch_permissions unicodedata verify_baked_shape verify_calligraphic verify_contour
    verify_created_arc verify_created_code verify_dimension_detach verify_dimension_graph
    verify_dimension_requested verify_effect verify_effect_edit verify_gradient
    verify_lens_paint verify_mesh_grid_bounds verify_mesh_intent
    verify_mesh_intrinsic_placement verify_mesh_node_result verify_mesh_transparency_patch
    verify_monochrome_paint verify_page_layout verify_reflow_frame_paint verify_repetition
    verify_separated_shadow_part verify_special_fill verify_text_path_patch
    """.split()
    parts = (delta, reopen, targets, intent, flow, proofs, resources, hierarchy, preservation, final, pipeline)
    for name in names:
        bindings = [vars(part)[name] for part in parts if name in vars(part)]
        assert bindings and all(value is getattr(verification, name) for value in bindings), name
    assert verification.check_patch is pipeline.check_patch
    assert verification.differences is delta.differences


def _shape(sid, **extra):
    return {'shape_id': sid, 'name': 'item-' + sid, 'parent_path': [], 'layer': 'L',
            'bounds': dict(x=0, y=0, width=10, height=10), **extra}


def _page(*shapes):
    return {'canvas': {'width': 100, 'height': 80}, 'shapes': list(shapes)}


def _move():
    return {'op': 'shape.move', 'target': 'item-a', 'x': 5, 'y': 4}


def _observe(monkeypatch, module, name, events):
    original = getattr(module, name)

    def observe(*args, **kwargs):
        events.append(name)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, observe)


def test_pipeline_order_and_first_failure(monkeypatch):
    before = _page(_shape('a'), _shape('b'))
    after = deepcopy(before)
    after['shapes'][0]['bounds'].update(x=5, y=4)
    ops = [_move(), {'op': 'shape.resize', 'target': 'a', 'width': 10, 'height': 10}]
    receipts = [{'shape_id': 'a', 'index': i, 'op': op['op']} for i, op in enumerate(ops)]
    stages = ['bind_patch', 'initialize_proofs', 'verify_resources', 'verify_target',
              'verify_resources', 'verify_target', 'expand_hierarchy', 'verify_preservation', 'verify_final']
    events = []
    for name in dict.fromkeys(stages):
        _observe(monkeypatch, pipeline, name, events)
    original = deepcopy((before, after, ops, receipts))
    assert verification.check_patch(before, after, ops, receipts) == {
        'protected_objects_unchanged': True, 'changed': [{'shape_id': 'a', 'properties': ['bounds']}],
        'created': [], 'deleted': [],
    }
    assert events == stages
    assert (before, after, ops, receipts) == original
    events.clear()
    after['shapes'][0]['bounds']['x'] = 0
    after['shapes'][1]['name'] = 'unrelated'
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED: object b changed protected fields'):
        verification.check_patch(before, after, ops, receipts)
    assert events == stages[:-1]


def test_patching_verification_reaches_imported_consumers_and_restores(monkeypatch):
    original = intent._verify_final_intent
    calls = []
    with monkeypatch.context() as mp:
        _observe(mp, verification, '_verify_final_intent', calls)
        assert intent._verify_final_intent is final._verify_final_intent is verification._verify_final_intent
        verification.check_patch(_page(), _page(), [], [])
        assert calls == ['_verify_final_intent']
    assert intent._verify_final_intent is final._verify_final_intent is original


@pytest.mark.parametrize('side', ['before', 'after'])
def test_duplicate_ids_rejected_independently_on_both_snapshots(side):
    states = {name: _page(_shape('a')) for name in ('before', 'after')}
    states[side]['shapes'].append(_shape('a'))
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED: duplicate shape identities'):
        verification.check_patch(**states, operations=[], results=[])


@pytest.mark.parametrize('receipts, error', [
    ([], 'receipt count'),
    ([{}], 'missing receipt shape_id'),
    ([{'shape_id': 'a', 'index': False}], 'invalid operation receipt at index 0'),
    ([{'shape_id': 'a', 'op': 'shape.resize'}], 'invalid operation receipt at index 0'),
    ([{'shape_id': 'b'}], 'receipt identity differs'),
    ([{'shape_id': 'b', 'replaced_source_id': 'a'}], 'unrequested identity replacement'),
])
def test_invalid_receipts_precede_any_geometry_check(receipts, error):
    page = _page(_shape('a'), _shape('b'))
    with pytest.raises(RuntimeError, match=error):
        verification.check_patch(page, page, [_move()], receipts)


@pytest.mark.parametrize('retain', [True, False])
def test_rasterization_accounts_for_exact_source_and_destination(retain):
    source = _shape('v')
    bitmap = _shape('b', bitmap={'pixel_width': 40})
    before = _page(source, _shape('peer'))
    after = _page(*(before['shapes'] if retain else before['shapes'][1:]), bitmap)
    operation = {'op': 'bitmap.rasterize_vector', 'target': 'item-v', 'retain_source': retain}
    receipt = {'shape_id': 'b', 'deleted_ids': [] if retain else ['v'], 'created_ids': ['b'],
               'bitmap_after': dict(bitmap['bitmap'])}
    report = verification.check_patch(before, after, [operation], [receipt])
    assert report['created'] == ['b'] and report['deleted'] == receipt['deleted_ids']
    with pytest.raises(RuntimeError, match='receipt deleted unrelated objects'):
        verification.check_patch(before, after, [operation], [{**receipt, 'deleted_ids': ['peer']}])
    bitmap['bitmap']['pixel_width'] = 41
    with pytest.raises(RuntimeError, match='final bitmap pixel_width differs'):
        verification.check_patch(before, after, [operation], [receipt])


def test_derived_parent_permission_is_intersected_with_explicit_limits():
    before = _page(_shape('g'), _shape('a', parent_path=['g']))
    after = deepcopy(before)
    for shape in after['shapes']:
        shape['bounds'].update(x=5, y=4)
    args = before, after, [_move()], [{'shape_id': 'a'}]
    limits = [{'object_id': 'a', 'properties': ['text_bounds']}]
    with pytest.raises(RuntimeError, match='object g changed protected fields'):
        verification.check_patch(*args, allowed_changes=limits)
    limits.append({'object_id': 'g', 'properties': ['bounds', 'name']})
    assert {s['shape_id'] for s in verification.check_patch(*args, limits)['changed']} == {'a', 'g'}
    after['shapes'][0]['name'] = 'unauthorized'
    with pytest.raises(RuntimeError, match='object g changed protected fields'):
        verification.check_patch(*args, limits)


def test_delete_subtree_requires_complete_receipt_and_per_object_allowance():
    before = _page(_shape('g'), _shape('a', parent_path=['g']), _shape('b'))
    after = _page(_shape('b'))
    op = [{'op': 'shape.delete', 'target': 'g'}]
    row = {'shape_id': 'g', 'deleted_ids': ['g', 'a']}
    with pytest.raises(RuntimeError, match='deletion receipt differs'):
        verification.check_patch(before, after, op, [{**row, 'deleted_ids': ['g', 'b']}])
    limits = [{'object_id': 'g', 'properties': ['delete']}]
    with pytest.raises(RuntimeError, match='unauthorized object deletion a'):
        verification.check_patch(before, after, op, [row], limits)
    limits.append({'object_id': 'a', 'properties': ['deletion']})
    assert verification.check_patch(before, after, op, [row], limits)['deleted'] == ['a', 'g']


def test_intent_replays_geometry_and_only_last_fill():
    before = _page(_shape('a', curve=[{'nodes': [(0, 0), (10, 10)]}], fill=None))
    after = deepcopy(before)
    result = after['shapes'][0]
    result['bounds'].update(x=5, y=4, width=20)
    result['curve'][0]['nodes'] = [(5, 4), (25, 14)]
    result['fill'] = {'type': 1, 'rgb': [1, 2, 3]}
    ops = [_move(), {'op': 'fill.set_rgb', 'value': [9, 9, 9]},
           {'op': 'shape.resize', 'width': 20, 'height': 10},
           {'op': 'fill.set_rgb', 'value': [1, 2, 3]}]
    args = before, after, ops, [{'shape_id': 'a'} for _ in ops]
    assert verification.check_patch(*args)['changed'][0]['properties'] == ['bounds', 'curve', 'fill']
    assert before['shapes'][0]['curve'][0]['nodes'] == [(0, 0), (10, 10)]
    result['curve'][0]['nodes'][1] = (24, 14)
    with pytest.raises(RuntimeError, match='final curve geometry differs'):
        verification.check_patch(*args)
    result['curve'][0]['nodes'][1] = (25, 14)
    result['fill']['rgb'] = [9, 9, 9]
    with pytest.raises(RuntimeError, match='requested rgb fill differs'):
        verification.check_patch(*args)


def test_compact_curve_proof_must_match_the_final_digest():
    paths = [{'start': [0, 0], 'segments': [{'kind': 'line', 'end': [1, 1]}]}]
    op = {'op': 'curve.set_paths', 'target': 'a', 'paths': paths}
    before = _page(_shape('a', curve={'sha256': 'old'}))
    after = _page(_shape('a', curve={'sha256': 'new'}))
    row = {'shape_id': 'a', 'curve_after': [{'nodes': [(0, 0), (1, 1)]}], 'curve_after_sha256': 'new'}
    verification.check_patch(before, after, [op], [row])
    row['curve_after_sha256'] = 'stale'
    with pytest.raises(RuntimeError, match='final curve geometry differs'):
        verification.check_patch(before, after, [op], [row])


def _linked_pair():
    story = 'A🧪B'
    runs = [dict(Start=0, Length=4, Text=story, Font='Arial')]
    head = _shape('a', text=story, text_runs=runs, text_flow={'chain_shape_ids': ['a']})
    tail = _shape('b', text='', text_runs=[], text_flow={'chain_shape_ids': ['b']})
    before = _page(head, tail)
    after = deepcopy(before)
    for i, shape in enumerate(after['shapes']):
        flow_data = dict(chain_shape_ids=['a', 'b'], shape_id=shape['shape_id'], frame_index=i + 1,
                         previous_shape_id='a' if i else None, next_shape_id=None if i else 'b',
                         frame_interval_utf16={'start': 3 if i else 0, 'count': 1 if i else 3},
                         frame_text='B' if i else 'A🧪', story_text=story)
        shape.update(text=story, text_runs=deepcopy(runs), text_flow=flow_data)
    op = {'op': 'text.link_frames', 'shape_id': 'a', 'target_shape_id': 'b'}
    receipt = {'shape_id': 'a', 'target_shape_id': 'b', 'flow_participant_ids': ['a', 'b']}
    return before, after, [op], [receipt]


@pytest.mark.parametrize('index, damage, error', [
    (0, {'next_shape_id': None}, 'adjacency or chain order'),
    (1, {'chain_shape_ids': ['b', 'a']}, 'adjacency or chain order'),
    (1, {'story_text': 'A-B'}, 'linked story content differs'),
    (0, {'frame_interval_utf16': {'start': 0, 'count': 2}}, 'frame splits UTF-16 character'),
    (1, {'frame_interval_utf16': {'start': 4, 'count': 0}}, 'noncontiguous UTF-16'),
    (1, {'frame_text': 'C'}, 'incorrect UTF-16 text allocation'),
    (1, {'frame_text': '', 'frame_interval_utf16': {'start': 3, 'count': 0}}, 'unallocated UTF-16 text'),
])
def test_linked_story_is_rechecked_after_all_operations(index, damage, error):
    args = _linked_pair()
    verification.check_patch(*args)
    args[1]['shapes'][index]['text_flow'].update(damage)
    with pytest.raises(RuntimeError, match=error):
        verification.check_patch(*args)


def test_link_requires_exact_participants_and_complete_style_proof():
    before, after, ops, results = _linked_pair()
    with pytest.raises(RuntimeError, match='unexpected text flow participant'):
        verification.check_patch(before, after, ops, [{**results[0], 'flow_participant_ids': ['a']}])
    after['shapes'][1]['text_runs'][0]['Font'] = 'Other'
    with pytest.raises(RuntimeError, match='final linked story differs'):
        verification.check_patch(before, after, ops, results)


def test_reopen_rebinds_local_and_cross_page_ids_but_keeps_shared_identity():
    def document(a, b):
        master = _shape(a, name='master')
        clone = _shape(b, name='clone', clone={'parent_id': a, 'child_ids': []})
        page = _page(master)
        page['master_shape_ids'] = [a]
        pages = [page, _page(clone)]
        for item in pages:
            item['canvas']['native_units_to_mm'] = 2
        return {'pages': pages, 'master_page': deepcopy(page), 'origin': [1, 2], 'unit': 3}

    first, second = document('1', '2'), document('100', '200')
    original = deepcopy(first)
    canonical = verification.reopened_content(first)
    assert first == original
    assert canonical == reopen.reopened_content(second)
    assert canonical['origin'] == [2, 4]
    assert canonical['pages'][1]['shapes'][0]['clone']['parent_id'] == 'page:0:object:0'
    assert canonical['pages'][0]['shapes'][0]['master_shape_ref'] == 'master:object:0'
    second['pages'][0]['shapes'][0]['shape_id'] = 'copy'
    assert canonical != verification.reopened_content(second)


def test_preflight_facade_uses_each_domain_and_forwards_patches(monkeypatch):
    facade = production_preflight
    parts = {
        '_collect_shapes': preflight_inputs, '_check_page_dimensions': preflight_page,
        '_check_text_overflow': preflight_text, '_check_fonts_and_glyphs': preflight_fonts,
        '_check_bitmaps': preflight_raster, '_check_color_inventory': preflight_ink,
        '_check_lines': preflight_ink, '_check_bleed': preflight_ink,
    }
    assert facade.assess_document is preflight_report.assess_document
    calls = []
    for name, part in parts.items():
        assert getattr(facade, name) is getattr(part, name) is getattr(preflight_report, name)
        _observe(monkeypatch, facade, name, calls)
    page = _page(_shape('a', native_type=6, type='text', text='abc', text_overflow=True,
                        text_style={'Font': 'Arial'}))
    page['canvas']['unit'] = 'mm'
    page['truncated'] = True
    original = deepcopy(page)
    report = facade.assess_document({'pages': [page]}, expected_page_mm=(100, 80),
                                    expected_bleed_mm=0, min_line_width_mm=.1, min_bitmap_dpi=300)
    assert page == original
    assert calls == list(parts)
    assert report['status'] == 'fail' and not report['snapshot_complete']
    assert report['checks']['page_dimensions']['status'] == 'pass'
    assert report['checks']['bitmaps']['coverage'] == 'dpi_threshold'
    assert report['summary']['checks_status']['text_overflow'] == 'fail'
    assert {'SNAPSHOT_TRUNCATED', 'text_overflow'} <= {f['code'] for f in report['findings']}
