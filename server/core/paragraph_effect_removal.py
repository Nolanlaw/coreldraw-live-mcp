"""Verify native effect removal without dropping body text, paint or formatting."""
from copy import deepcopy
from core.appearance import PARAGRAPH_FIELDS
from core.paragraph_spans import paragraph_intervals,native_body_prefix
from core.verify.delta import differences
from core.flow_runs import rich_text_difference


EFFECT_FIELDS=tuple(k for k in PARAGRAPH_FIELDS if k=='Effect' or k.startswith(('Bullet','DropCap')))
EFFECT_LEAVES={'dropCapOn','hangingIndent','linesToDrop','spacingFromText'}


def _effect_leaf(name):return name.startswith('bullet') or name in EFFECT_LEAVES


def _without_effect(row):
    row=deepcopy(row)
    for key in EFFECT_FIELDS:row.pop(key,None)
    paragraph=row.get('native_styles',{}).get('paragraph',{})
    for key in list(paragraph):
        if _effect_leaf(key):paragraph.pop(key)
    return row


def _subset(actual,expected):
    if isinstance(actual,dict):
        return isinstance(expected,dict) and all(k in expected and _subset(v,expected[k]) for k,v in actual.items())
    return actual==expected


def _fail(reason):raise RuntimeError('PARAGRAPH_EFFECT_REMOVAL_FAILED: '+reason)


def _remove_markers(before, contains):
    removed=0;rows=[];remaining=[]
    for source in before['text_runs']:
        row=deepcopy(source);start=int(row['Start']);chosen=contains(start)
        marker=row.get('inline_marker')
        if marker and chosen:
            if marker['kind']=='bullet':removed+=1;continue
            row['Text']=marker['text'];row.pop('inline_marker')
        row['Start']=start-removed
        if marker and not chosen:remaining.append({'start_utf16':row['Start'],'count_utf16':1,**marker})
        if chosen:row['Effect']=0
        rows.append(row)
    return rows, remaining


def _selected_intervals(before, intervals, contains):
    native_selected=[]
    shift=0
    for lo,hi in intervals:
        count=sum(1 for marker in before.get('paragraph_markers',[]) if lo<=marker['start_utf16']<hi
                  and marker['kind']=='bullet' and contains(marker['start_utf16']))
        if contains(lo):native_selected.append((lo-shift,hi-shift-count))
        shift+=count
    return native_selected


def _check_effects(after, rows, native_selected):
    def chosen_after(row):
        start=int(row['Start']);stop=start+int(row['Length'])
        owners=[(lo,hi) for lo,hi in native_selected if lo<=start<stop<=hi]
        if any(start<hi and stop>lo for lo,hi in native_selected) and len(owners)!=1:_fail('native range crosses a selected paragraph')
        return bool(owners)
    actual=[]
    for row in after['text_runs']:
        if chosen_after(row):
            paragraph=row['native_styles']['paragraph']
            if row['Effect']!=0 or paragraph.get('bulletOn')!='0' or paragraph.get('dropCapOn')!='0' or 'inline_marker' in row:
                _fail('the native paragraph still has an effect')
            actual.append(_without_effect(row))
        else:actual.append(deepcopy(row))
    expected=[_without_effect(row) if any(lo<=row['Start']<hi for lo,hi in native_selected) else row for row in rows]
    difference=rich_text_difference(expected,actual)
    if difference:_fail('editable glyph or unrelated paragraph format changed: '+str(difference))


def _check_root(before, after):
    # The root caches the first allocated body glyph. Removing the last marker
    # changes its local-override serialization. Every full glyph style above is
    # protected; accept root text leaves only when they match that same glyph.
    old_root=before.get('native_styles',{});new_root=after.get('native_styles',{})
    if any(k not in {'character','paragraph','fill','outline'} and new_root.get(k)!=old_root.get(k) for k in set(old_root)|set(new_root)):
        _fail('unrelated object style changed')
    first=next((row for row in after['text_runs'] if row['Text']),None)
    if first is None:_fail('effect removal lost all editable text')
    character=first['native_styles']['character'];paragraph=first['native_styles']['paragraph']
    for key in ('character','fill','outline','paragraph'):
        value=new_root.get(key,{})
        reference=character if key=='character' else character.get(key,{}) if key in {'fill','outline'} else paragraph
        if key=='paragraph' and 'justify' in value:
            if value['justify']!=old_root.get('paragraph',{}).get('justify'):_fail('root paragraph alignment changed')
            value={k:v for k,v in value.items() if k!='justify'}
        if not _subset(value,reference):_fail('object '+key+' cache differs from its fully verified native glyph')
    return deepcopy(new_root)


def _check_allocation(before, after, wanted):
    flow=after['text_flow'];prior=before['text_flow'];wanted_flow=deepcopy(prior)
    for key in ('overflow','frame_text','frame_interval_utf16','is_empty'):wanted_flow[key]=deepcopy(flow[key])
    interval=flow['frame_interval_utf16']
    allocated=(not flow['frame_text'] and flow['is_empty'] and flow['overflow']) if interval is None else (
        interval['start']==0 and interval['count']>=0 and native_body_prefix(after['text_runs'],interval['count'])==flow['frame_text'])
    if flow!=wanted_flow or not allocated or after.get('text_overflow')!=flow['overflow']:_fail('frame geometry, chain or allocation changed')
    wanted['text_flow']=deepcopy(flow);wanted['text_overflow']=flow['overflow']


def expected_effect_removal(before,after,op):
    intervals=paragraph_intervals(before['text'],before.get('paragraph_markers',[]))
    begin=op['paragraph_index']-1;end=begin+op['paragraph_count']
    if end>len(intervals):_fail('selected paragraph exceeds source')
    selected=intervals[begin:end]
    def contains(start):return any(lo<=start<hi for lo,hi in selected)
    rows, remaining = _remove_markers(before, contains)
    native_selected = _selected_intervals(before, intervals, contains)
    _check_effects(after, rows, native_selected)
    wanted=deepcopy(before);wanted['text']=''.join(row['Text'] for row in rows)
    if remaining:
        wanted['paragraph_markers']=remaining;wanted['display_text']=before['display_text']
    else:
        wanted.pop('paragraph_markers',None);wanted.pop('display_text',None)
    wanted['text_runs']=deepcopy(after['text_runs'])
    wanted['native_styles'] = _check_root(before, after)
    _check_allocation(before, after, wanted)
    changed=differences(wanted,after,limit=5)
    if changed:_fail('unrequested target state changed: '+str(changed))
    return wanted
