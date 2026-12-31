"""UTF-16 slicing and rich text comparison."""
from __future__ import annotations


def _utf16_slice(text, start, end):
    if text.isascii():
        return text[start:end]
    return text.encode('utf-16-le')[start * 2:end * 2].decode('utf-16-le')


def _same_format(a, b):
    return len(a) == len(b) and all(
        k in {'Start', 'Length', 'Text'} or (k in b and b[k] == v) for k, v in a.items()
    )


def slice_runs(runs, start, end):
    """Keep native attributes and coalesce adjacent runs with identical format."""
    result = []
    pieces = []
    for row in runs:
        pos = row['Start']
        lo, hi = max(start, pos), min(end, pos + row['Length'])
        if hi <= lo:
            continue
        text = _utf16_slice(row['Text'], lo - pos, hi - pos)
        if (result and result[-1]['Start'] + result[-1]['Length'] == lo - start
                and _same_format(result[-1], row)):
            pieces.append(text)
            result[-1]['Length'] += hi - lo
        else:
            if pieces:
                result[-1]['Text'] = ''.join(pieces)
            pieces = [text]
            result.append({**row, 'Start': lo - start, 'Length': hi - lo, 'Text': text})
    if pieces:
        result[-1]['Text'] = ''.join(pieces)
    return result


def _validated_extent(rows):
    """Return an extent, None for unordered coverage, or -1 for invalid metadata."""
    pos = 0
    ordered = True
    for row in rows:
        try:
            start, length, text = row['Start'], row['Length'], row['Text']
        except (KeyError, TypeError):
            return -1
        if type(start) is not int or type(length) is not int or start < 0 or length <= 0:
            return -1
        if not isinstance(text, str):
            return -1
        if text.isascii():
            units = len(text)
        else:
            try:
                units = len(text.encode('utf-16-le')) // 2
            except UnicodeEncodeError:
                return -1
        if units != length:
            # Corel omits synthetic bullet/drop-cap slots from Story.Text.
            marker = row.get('inline_marker')
            if text or length != 1 or not isinstance(marker, dict) or marker.get('kind') not in ('bullet', 'drop_cap'):
                return -1
        if start != pos:
            ordered = False
        pos += length
    return pos if ordered else None


def _contiguous_extent(rows):
    extent = _validated_extent(rows)
    return None if extent == -1 else extent


def _paired_intervals(left, right, extent):
    """Advance at least one pointer at each cut of two complete partitions."""
    i = j = start = 0
    while start < extent:
        a, b = left[i], right[j]
        a_end, b_end = a['Start'] + a['Length'], b['Start'] + b['Length']
        end = min(a_end, b_end)
        yield start, end, a, b
        if a_end == end:
            i += 1
        if b_end == end:
            j += 1
        start = end


def _irregular_intervals(left, right):
    # An out-of-order native readback may still cover the whole story.
    # Keep both endpoints of the first gap/overlap, even for identical lists.
    events = {0: []}
    active = ({}, {})
    for side, rows in enumerate((left, right)):
        for i, row in enumerate(rows):
            start = row['Start']
            end = start + row['Length']
            events.setdefault(start, []).append((side, i, row))
            events.setdefault(end, []).append((side, i, None))
    cuts = sorted(events)
    for start, end in zip(cuts, cuts[1:]):
        for side, i, row in events[start]:
            if row is None:
                active[side].pop(i, None)
            elif row['Length'] > 0:
                active[side][i] = row
        if len(active[0]) != 1 or len(active[1]) != 1:
            yield start, end, None, None
            return
        yield start, end, next(iter(active[0].values())), next(iter(active[1].values()))


def _interval_row(row, start, end, encoded):
    # A single long CJK run can span thousands of shorter runs on the other
    # side. Encode it only once, still rejecting a cut through a surrogate pair.
    text = row['Text']
    lo = start - row['Start']
    length = end - start
    if text.isascii():
        part = text[lo:lo + length]
    else:
        key = id(row)
        raw = encoded.get(key)
        if raw is None:
            raw = encoded[key] = text.encode('utf-16-le')
        part = raw[2 * lo:2 * (lo + length)].decode('utf-16-le')
    return {**row, 'Start': 0, 'Length': length, 'Text': part}


def _canonical_control(row, start, end, verified):
    """Copy only the style branches whose dormant CR attributes can change."""
    text = row['Text']
    if not text or text.strip('\r\n'):
        return row
    styles = row.get('native_styles', {})
    if 'character' not in styles:
        return row
    character = styles['character'].copy()
    for script in ('latin', 'farEast', 'RTL'):
        if 'charset' in character.get(script, {}):
            character[script] = character[script].copy()
            character[script].pop('charset')
    # Native CompareWith already verified both complete control paints.
    if all(i in verified for i in range(start, end)):
        character.pop('fill', None)
        character.pop('outline', None)
    else:
        fill = character.get('fill', {})
        # Uniform control ink has no observable secondary color in v21.
        if str(fill.get('type')) == '1' and 'secondaryColor' in fill:
            character['fill'] = fill.copy()
            character['fill'].pop('secondaryColor')
    row['native_styles'] = {**styles, 'character': character}
    return row


def rich_text_difference(expected, actual, *, verified_control_paints=()):
    """Compare complete native UTF-16 ranges independently of their grouping."""
    left_extent = _validated_extent(expected)
    right_extent = _validated_extent(actual)
    if -1 in (left_extent, right_extent):
        return {'path': '/Length', 'reason': 'invalid UTF-16 run length or start'}
    regular = left_extent is not None and right_extent is not None
    if regular and expected == actual:
        return None
    if not regular:
        # Compare story order even when native enumeration was out of order.
        expected = sorted(expected, key=lambda row: row['Start'])
        actual = sorted(actual, key=lambda row: row['Start'])
    if ''.join(r['Text'] for r in expected) != ''.join(r['Text'] for r in actual):
        return {'path': '/Text', 'reason': 'story text differs'}
    if not regular:
        left_extent = max((r['Start'] + r['Length'] for r in expected), default=0)
        right_extent = max((r['Start'] + r['Length'] for r in actual), default=0)
    if left_extent != right_extent:
        return {'path': '/Length', 'reason': 'story extent differs'}
    intervals = (_paired_intervals(expected, actual, left_extent) if regular
                 else _irregular_intervals(expected, actual))
    if isinstance(verified_control_paints, (tuple, list)) and verified_control_paints:
        verified_control_paints = frozenset(verified_control_paints)
    encoded = {}
    for start, end, a, b in intervals:
        if a is None or b is None:
            return {'start': start, 'end': end, 'reason': 'incomplete range coverage'}
        if a == b:
            continue
        before = _interval_row(a, start, end, encoded)
        after = _interval_row(b, start, end, encoded)
        if before == after:
            continue
        before = _canonical_control(before, start, end, verified_control_paints)
        after = _canonical_control(after, start, end, verified_control_paints)
        if before != after:
            from core.verify.delta import differences
            return {'start': start, 'end': end, 'changes': differences(before, after)[:3]}
    return None


def same_rich_text(expected,actual):
    return rich_text_difference(expected,actual) is None
