"""Bound native paragraph formatting with complete document intent verification."""
from copy import deepcopy
from typing import Literal
from decimal import Decimal,ROUND_HALF_UP
from pydantic import Field,model_validator
from core.contract_base import Model,Target


class ParagraphSpacing(Model):
    line:float=Field(gt=0,description='Native percent of character height')
    before:float=Field(ge=0,description='Native baseline interval percent of character height; inspect ParaSpacingBefore and preserve it when changing only line spacing. A normal source commonly has100;0 can overlap paragraphs')
    after:float=Field(ge=0,description='Native percent of character height; preserve inspected ParaSpacingAfter when changing only line spacing')


class ParagraphHyphenation(Model):
    enabled:bool|None=None
    hot_zone_mm:float|None=Field(default=None,ge=0)
    min_chars_before:int|None=Field(default=None,ge=1)
    min_chars_after:int|None=Field(default=None,ge=1)
    min_word_length:int|None=Field(default=None,ge=2)
    all_cap_words:bool|None=None
    capitalized_words:bool|None=None

    @model_validator(mode='after')
    def nonempty(self):
        if not self.model_dump(exclude_none=True):raise ValueError('Specify at least one hyphenation property')
        return self


class ParagraphTab(Model):
    position_mm:float=Field(gt=0)
    alignment:Literal['left','right','center','decimal']='left'
    leadered:bool=False


class DropCapOptions(Model):
    lines:int|None=Field(default=None,ge=1)
    distance_mm:float|None=Field(default=None,ge=0)
    hanging_indent:bool|None=None

    @model_validator(mode='after')
    def nonempty(self):
        if not self.model_dump(exclude_none=True):raise ValueError('Specify an existing drop-cap parameter')
        return self


class ParagraphFormat(Target):
    op:Literal['text.set_paragraph']
    paragraph_index:int=Field(default=1,ge=1,description='One-based native paragraph index')
    paragraph_count:int=Field(default=1,ge=1)
    first_line_indent_mm:float|None=None
    left_indent_mm:float|None=Field(default=None,ge=0)
    right_indent_mm:float|None=Field(default=None,ge=0)
    spacing_percent:ParagraphSpacing|None=None
    hyphenation:ParagraphHyphenation|None=None
    tabs:list[ParagraphTab]|None=Field(default=None,max_length=256,description='Replace all selected paragraph tab stops; [] clears them')
    drop_cap:DropCapOptions|None=Field(default=None,description='Change parameters of an already active native drop cap')
    remove_effect:Literal[True]|None=Field(default=None,description='Remove existing native bullets/drop caps while preserving editable letters and other formatting; use as a standalone paragraph change')

    @model_validator(mode='after')
    def formatting_intent(self):
        names=('first_line_indent_mm','left_indent_mm','right_indent_mm','spacing_percent','hyphenation','tabs','drop_cap')
        if self.remove_effect and any(getattr(self,k) is not None for k in names):
            raise ValueError('Remove a paragraph effect separately from other paragraph formatting')
        if self.remove_effect is None and all(getattr(self,k) is None for k in names):
            raise ValueError('Specify at least one paragraph formatting property')
        if self.tabs is not None:
            positions=[t.position_mm for t in self.tabs]
            if positions!=sorted(set(positions)):raise ValueError('Tab stops must have distinct ascending positions')
        return self


INDENTS={'first_line_indent_mm':('FirstLineIndent','firstLineIndent'),
         'left_indent_mm':('LeftIndent','restOfLinesIndent'),
         'right_indent_mm':('RightIndent','rightMargin')}
HYPHENS={'enabled':('AutoHyphenate','autoHyphenate'),
         'hot_zone_mm':('HyphenHotZone','hyphenateHotZone'),
         'min_chars_before':('HyphenMinCharsBefore','hyphenateMinCharsBefore'),
         'min_chars_after':('HyphenMinCharsAfter','hyphenateMinCharsAfter'),
         'min_word_length':('HyphenMinWordLength','hyphenateMinWordLength'),
         'all_cap_words':('HyphenateAllCapWords','breakAllCapWords'),
         'capitalized_words':('HyphenateCapitals','breakCapitalizedWords')}
ALIGNMENTS={'left':0,'right':1,'center':2,'decimal':3}
DROP_CAPS={'lines':('DropCapLinesDropped','linesToDrop'),
           'distance_mm':('DropCapDistanceFromText','spacingFromText'),
           'hanging_indent':('DropCapHangingIndent','hangingIndent')}


def _scaled(value):return str(int((Decimal(str(value))*10000).quantize(Decimal('1'),rounding=ROUND_HALF_UP)))


def paragraph_intervals(text,markers=()):
    parts=text.split('\r');offset=0;result=[]
    positions={m['start_utf16']:m for m in markers};used=set()
    if len(positions)!=len(markers):raise ValueError('Duplicate native paragraph markers')
    for index,part in enumerate(parts):
        count=len(part.encode('utf-16-le'))//2+(index<len(parts)-1)
        if offset in positions:
            marker=positions[offset]
            if marker.get('count_utf16')!=1 or marker.get('kind') not in {'bullet','drop_cap'}:
                raise ValueError('Unsupported native paragraph marker')
            used.add(offset);count+=1
        result.append((offset,offset+count));offset+=count
    if used!=set(positions):raise ValueError('Native marker is not at a paragraph boundary')
    return result


def native_body_prefix(runs,count):
    """Project allocated native UTF-16 slots to body text, excluding markers."""
    cursor=0;parts=[]
    for row in runs:
        if cursor==count:break
        start=int(row['Start']);length=int(row['Length'])
        if start!=cursor or length<=0 or count<cursor:raise ValueError('Incomplete native text allocation')
        take=min(length,count-cursor)
        if 'inline_marker' in row:
            if length!=1 or row['Text']:raise ValueError('Invalid synthetic text allocation')
        else:
            raw=row['Text'].encode('utf-16-le')
            if len(raw)!=length*2:raise ValueError('Native body text length differs')
            parts.append(raw[:take*2].decode('utf-16-le'))
        cursor+=take
    if cursor!=count:raise ValueError('Native allocation exceeds the protected story')
    return ''.join(parts)


def paragraph_updates(op):
    direct={};style={}
    for argument,(native,leaf) in INDENTS.items():
        if argument in op:direct[native]=op[argument];style[leaf]=_scaled(op[argument])
    if 'spacing_percent' in op:
        value=op['spacing_percent'];direct['LineSpacingType']=0;style['spacingMethod']='0'
        for key,native,leaf in (('line','LineSpacing','interLineSpacing'),('before','ParaSpacingBefore','beforeParaSpacing'),('after','ParaSpacingAfter','afterParaSpacing')):
            direct[native]=value[key];style[leaf]=_scaled(value[key])
    for argument,value in op.get('hyphenation',{}).items():
        native,leaf=HYPHENS[argument]
        direct[native]=(-1 if value else 0) if argument=='enabled' else value
        style[leaf]=_scaled(value) if argument=='hot_zone_mm' else str(int(value))
    if 'tabs' in op:
        style['tabs']='|'.join(f"{int(tab['leadered'])},{ALIGNMENTS[tab['alignment']]},{_scaled(tab['position_mm'])}" for tab in op['tabs'])
    for argument,value in op.get('drop_cap',{}).items():
        native,leaf=DROP_CAPS[argument];direct[native]=value
        style[leaf]=_scaled(value) if argument=='distance_mm' else str(int(value))
    return direct,style


def prepare_paragraph_change(doc,before,op,shape):
    if int(shape.Type)!=6 or int(shape.Text.Type)!=1:
        raise ValueError('Paragraph formatting requires an ordinary paragraph text frame')
    if bool(shape.Locked) or not bool(shape.Layer.Editable):raise ValueError('Unlock the paragraph frame before formatting')
    sid=str(shape.StaticID);number=int(doc.ActivePage.Index)
    row=next(s for s in before['pages'][number-1]['shapes'] if s['shape_id']==sid)
    if row.get('effects') or row.get('clone') or row.get('style_links'):
        raise ValueError('This paragraph adapter requires text without effects, clones or named-style references')
    if row.get('text_flow',{}).get('chain_length')!=1:
        raise ValueError('This paragraph adapter currently requires one unlinked frame')
    story=shape.Text.Story
    if str(story.Text)!=row['text']:raise ValueError('Paragraph source changed since the complete readback')
    markers=row.get('paragraph_markers',[]);intervals=paragraph_intervals(row['text'],markers)
    if int(story.Length)!=intervals[-1][1]:
        raise ValueError('Paragraph native length differs from the complete marker-aware readback')
    start=op['paragraph_index']-1;stop=start+op['paragraph_count']
    if stop>int(story.Paragraphs.Count) or stop>len(intervals):raise ValueError('Paragraph range exceeds the native story')
    for index in range(start,stop):
        span=story.Paragraphs.Item(index+1)
        lo,hi=intervals[index]
        marker=next((m for m in markers if m['start_utf16']==lo),None)
        expected_effect={'bullet':1,'drop_cap':2}[marker['kind']] if marker else 0
        if int(span.Effect)!=expected_effect:raise ValueError('Paragraph effect differs from the complete marker-aware readback')
        if op.get('remove_effect') and not marker:raise ValueError('Effect removal requires an existing bullet or drop cap on every selected paragraph')
        if 'drop_cap' in op and expected_effect!=2:raise ValueError('Drop-cap parameters require an existing drop cap on every selected paragraph')
        if hi<=lo or (int(span.Start),int(span.Length))!=(lo,hi-lo):
            raise ValueError('Paragraph native indices do not match the complete text snapshot')
    return {'operation':deepcopy(op),'shape_id':sid,'intervals':intervals[start:stop]}


def apply_paragraph_change(doc,op,plan,shape):
    if plan.get('operation')!=op or str(shape.StaticID)!=plan['shape_id']:
        raise ValueError('A matching complete paragraph preflight is required')
    from core.coordinates import PageGeometry
    factor=PageGeometry.read(doc,doc.ActivePage).factor
    for index in range(op['paragraph_index'],op['paragraph_index']+op['paragraph_count']):
        span=shape.Text.Story.Paragraphs.Item(index)
        if op.get('remove_effect'):span.ApplyNoEffect()
        for argument,(native,_) in INDENTS.items():
            if argument in op:setattr(span,native,op[argument]/factor)
        if 'spacing_percent' in op:
            value=op['spacing_percent'];span.SetLineSpacing(0,value['line'],value['before'],value['after'])
        for argument,value in op.get('hyphenation',{}).items():
            setattr(span,HYPHENS[argument][0],value/factor if argument=='hot_zone_mm' else value)
        if 'tabs' in op:
            tabs=span.Tabs;tabs.Clear()
            for tab in op['tabs']:tabs.Add(tab['position_mm']/factor,ALIGNMENTS[tab['alignment']],tab['leadered'])
        for argument,value in op.get('drop_cap',{}).items():
            setattr(span,DROP_CAPS[argument][0],value/factor if argument=='distance_mm' else value)
    return {'paragraph_shape_id':plan['shape_id'],'paragraph_intervals_utf16':plan['intervals']}


def expected_paragraph_shape(before,after,op):
    if op.get('remove_effect'):
        from core.paragraph_effect_removal import expected_effect_removal
        return expected_effect_removal(before,after,op)
    from core.text_flow import rich_text_difference
    intervals=paragraph_intervals(before['text'],before.get('paragraph_markers',[]));start=op['paragraph_index']-1;stop=start+op['paragraph_count']
    if stop>len(intervals):raise RuntimeError('PARAGRAPH_INTENT_FAILED: range exceeds protected text')
    selected=intervals[start:stop];direct,style=paragraph_updates(op);wanted=deepcopy(before)
    for row in wanted['text_runs']:
        lo=int(row['Start']);hi=lo+int(row['Length'])
        if any(lo>=a and hi<=b for a,b in selected):
            row.update(direct);row['native_styles']['paragraph'].update(style)
        elif any(lo<b and hi>a for a,b in selected):
            raise RuntimeError('PARAGRAPH_INTENT_FAILED: source run crosses a paragraph boundary')
    difference=rich_text_difference(wanted['text_runs'],after['text_runs'])
    if difference:raise RuntimeError('PARAGRAPH_INTENT_FAILED: requested paragraph or protected glyph differs: '+str(difference))
    wanted['text_runs']=deepcopy(after['text_runs'])  # Same fully verified runs, possibly split differently by native layout.
    if selected[0][0]==0:
        root=wanted['native_styles'].setdefault('paragraph',{})
        actual=after['native_styles'].get('paragraph',{})
        # The native object cache can retain or omit a requested local leaf.
        # Its actual value is independently checked on every real glyph above.
        for leaf,value in style.items():
            if leaf in actual:root[leaf]=value
            else:root.pop(leaf,None)
    flow=after.get('text_flow',{});prior=before.get('text_flow',{})
    if flow!=prior:
        expected=deepcopy(prior)
        for field in ('overflow','frame_text','frame_interval_utf16','is_empty'):expected[field]=deepcopy(flow[field])
        interval=flow['frame_interval_utf16'];visible=flow['frame_text']
        if interval is None:
            allocated=not visible and flow['is_empty'] and flow['overflow']
        else:
            allocated=interval['start']==0 and interval['count']>=0 and native_body_prefix(before['text_runs'],interval['count'])==visible
        if flow!=expected or not allocated:
            raise RuntimeError('PARAGRAPH_INTENT_FAILED: unrequested frame or flow changes')
        wanted['text_flow']=deepcopy(flow)
    if after.get('text_overflow')!=flow.get('overflow'):
        raise RuntimeError('PARAGRAPH_INTENT_FAILED: inconsistent native overflow readback')
    wanted['text_overflow']=after['text_overflow']
    return wanted


def verify_paragraph_change(doc,before,after,op,plan):
    from core.verification import differences
    wanted=deepcopy(before);sid=plan['shape_id'];count=0
    for key in ('pages','master_page'):
        old_pages=before['pages'] if key=='pages' else [before['master_page']] if before.get('master_page') else []
        new_pages=after['pages'] if key=='pages' else [after['master_page']] if after.get('master_page') else []
        if len(old_pages)!=len(new_pages):raise RuntimeError('PARAGRAPH_INTENT_FAILED: page membership changed')
        for index,(old_page,new_page) in enumerate(zip(old_pages,new_pages)):
            target=wanted['pages'][index] if key=='pages' else wanted['master_page']
            new_rows={s['shape_id']:s for s in new_page['shapes']}
            for offset,row in enumerate(old_page['shapes']):
                if row['shape_id']==sid:
                    target['shapes'][offset]=expected_paragraph_shape(row,new_rows[sid],op);count+=1
    changed=differences(wanted,after,limit=5)
    if not count or changed:raise RuntimeError('PARAGRAPH_INTENT_FAILED: protected document changed: '+str(changed))
    return {'paragraph_format_verified':True,'references_verified':count,'other_content_unchanged':True}
