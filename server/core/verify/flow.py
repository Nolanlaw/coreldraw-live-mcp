"""Validate adjacency, UTF-16 allocation and final rich text across linked frames."""
from core.text_flow import TEXT_FLOW_OP_NAMES


def _check_adjacency(flow, chain, i):
    key = chain[i]
    prev = chain[i-1] if i else None
    following = chain[i+1] if i+1 < len(chain) else None
    fields = {'shape_id': key, 'frame_index': i+1, 'chain_length': len(chain),
              'is_first': prev is None, 'is_last': following is None,
              'has_previous': prev is not None, 'has_next': following is not None,
              'previous_shape_id': prev, 'next_shape_id': following,
              'head_shape_id': chain[0], 'tail_shape_id': chain[-1],
              'chain_head_id': chain[0], 'chain_tail_id': chain[-1]}
    if (flow.get('chain_shape_ids') != chain
            or any(k in flow and flow[k] != value for k, value in fields.items())):
        raise RuntimeError(f'READBACK_FAILED: text flow adjacency or chain order differs for {key}')


def _frame_end(flow, data, cursor):
    interval = flow.get('frame_interval_utf16')
    visible = flow.get('frame_text')
    if interval is None:
        if visible and 'frame_interval_utf16' in flow:
            raise RuntimeError('READBACK_FAILED: missing text allocation')
        interval = {'start': cursor, 'count': len((visible or '').encode('utf-16-le')) // 2}
    if not isinstance(interval, dict):
        raise RuntimeError('READBACK_FAILED: invalid UTF-16 frame interval')
    start, count = interval.get('start'), interval.get('count')
    if type(start) is not int or type(count) is not int or start != cursor or count < 0:
        raise RuntimeError('READBACK_FAILED: noncontiguous UTF-16 text allocation')
    cursor += count
    if data is not None:
        try:
            part = data[2*start:2*cursor].decode('utf-16-le')
        except UnicodeDecodeError as exc:
            raise RuntimeError('READBACK_FAILED: frame splits UTF-16 character') from exc
        if 2*cursor > len(data) or (visible is not None and visible != part):
            raise RuntimeError('READBACK_FAILED: incorrect UTF-16 text allocation')
    elif visible is not None and len(visible.encode('utf-16-le')) != 2*count:
        raise RuntimeError('READBACK_FAILED: incorrect frame character count')
    return cursor


def _verify_flow_chain(current, chain, story=None):
    if not chain or len(set(chain)) != len(chain):
        raise RuntimeError('READBACK_FAILED: invalid text flow chain')
    cursor, allocated, overflow = 0, False, False
    if story is None:
        head = current.get(chain[0], {})
        story = head.get('text_flow', {}).get('story_text', head.get('text'))
    data = story.encode('utf-16-le') if story is not None else None
    for i, key in enumerate(chain):
        shape = current.get(key, {})
        flow = shape.get('text_flow', {})
        _check_adjacency(flow, chain, i)
        if story is not None and (flow.get('story_text', story) != story or shape.get('text', story) != story):
            raise RuntimeError('READBACK_FAILED: linked story content differs')
        overflow |= bool(flow.get('overflow') or shape.get('text_overflow'))
        interval = flow.get('frame_interval_utf16')
        if interval is None and 'frame_text' not in flow:
            continue
        cursor = _frame_end(flow, data, cursor)
        allocated = True
    if allocated and data is not None and not overflow and 2*cursor != len(data):
        raise RuntimeError('READBACK_FAILED: unallocated UTF-16 text at chain tail')


def _check_affected_chains(patch):
    # Unchanged links may still reflow in response to a content or geometry edit.
    relinked = {key for op, row in patch.pairs() if op['op'] in TEXT_FLOW_OP_NAMES
                for key in row['flow_participant_ids']}
    checked = set()
    for key, fields in patch.permissions.items():
        if 'text_flow' not in fields or key in checked or key in relinked:
            continue
        chain = patch.previous.get(key, {}).get('text_flow', {}).get('chain_shape_ids', [])
        if len(chain) > 1 and all(s in patch.current for s in chain):
            _verify_flow_chain(patch.current, chain)
            checked.update(chain)


def _verify_link(current, source, receipt):
    from core.text_flow import rich_text_difference

    wanted = source.get('text_runs')
    targets = [*source['text_flow']['chain_shape_ids'], receipt['target_shape_id']]
    _verify_flow_chain(current, targets, source.get('text'))
    for key in targets:
        if wanted is not None and rich_text_difference(wanted, current[key].get('text_runs', [])) is not None:
            raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final linked story differs')


def _verify_unlink(patch, source, receipt):
    from core.text_flow import rich_text_difference, slice_runs

    current = patch.current
    final_id = patch.final_id
    interval = receipt['detached_interval_utf16']
    start, count = interval['start'], interval['count']
    detached = receipt['shape_id']
    remaining = [final_id(s) for s in source['text_flow']['chain_shape_ids'] if final_id(s) != detached]
    if receipt['remaining_chain_shape_ids'] != remaining:
        raise RuntimeError('READBACK_FAILED: remaining frame order differs')
    original = source['text_runs']
    length = sum(row['Length'] for row in original)
    data = source.get('text', ''.join(row['Text'] for row in original)).encode('utf-16-le')
    prior = source['text_flow'].get('frame_interval_utf16')
    if prior:
        expected_count = length - prior['start'] if source['text_flow'].get('is_last') else prior['count']
        if (start, count) != (prior['start'], expected_count):
            raise RuntimeError('READBACK_FAILED: detached interval differs from original frame allocation')
    if not 0 <= start <= start + count <= length or 2*length != len(data):
        raise RuntimeError('READBACK_FAILED: invalid detached UTF-16 allocation')
    try:
        _verify_flow_chain(current, [detached], data[2*start:2*(start+count)].decode('utf-16-le'))
        _verify_flow_chain(current, remaining, (data[:2*start]+data[2*(start+count):]).decode('utf-16-le'))
    except UnicodeDecodeError as exc:
        raise RuntimeError('READBACK_FAILED: invalid detached UTF-16 boundary') from exc
    wanted = slice_runs(original, start, start + count)
    detail = rich_text_difference(wanted, current[detached]['text_runs'])
    if detail is not None:
        raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final detached style differs: ' + str(detail))
    wanted = slice_runs(original, 0, start)
    wanted.extend({**row, 'Start': row['Start'] + start} for row in slice_runs(original, start + count, length))
    wanted = slice_runs(wanted, 0, length - count)
    for key in remaining:
        detail = rich_text_difference(wanted, current[key]['text_runs'])
        if detail is not None:
            raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final remaining style differs: ' + str(detail))


def verify_flow(patch):
    # Flow operations verify opaque control paints inside the command group
    # with native CompareWith. Check complete final style records here, after
    # EndGroup, where resource/paint materialization cannot disturb native undo.
    _check_affected_chains(patch)
    for op, receipt in patch.pairs():
        if op['op'] not in TEXT_FLOW_OP_NAMES:
            continue
        source = patch.previous[receipt['shape_id']]
        if op['op'] == 'text.link_frames':
            _verify_link(patch.current, source, receipt)
        else:
            _verify_unlink(patch, source, receipt)
