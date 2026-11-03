"""Create editable native bullets/drop caps as part of a new paragraph frame."""
from typing import Annotated,Literal
from pydantic import Field
from core.contract_base import Model
from core.appearance import TEXT_RUN_FIELDS


class BulletParagraph(Model):
    kind:Literal['bullet']
    paragraph_index:int=Field(default=1,ge=1)
    symbol_code:int=Field(default=108,ge=32,le=255,description='Native Wingdings character code;108 is the verified filled circle')
    size_pt:float=Field(default=9,gt=0)
    baseline_shift_pt:float=0
    position_mm:float=Field(default=4,ge=0)
    hanging_indent:bool=True


class DropCapParagraph(Model):
    kind:Literal['drop_cap']
    paragraph_index:int=Field(default=1,ge=1)
    lines:int=Field(default=3,ge=1)
    distance_mm:float=Field(default=1.5,ge=0)
    hanging_indent:bool=True


ParagraphEffect=Annotated[BulletParagraph|DropCapParagraph,Field(discriminator='kind')]
FONT_FIELDS=TEXT_RUN_FIELDS+('CharAngle',)


def validate_effect_paragraphs(text,effects):
    paragraphs=text.split('\r');seen=set()
    for effect in effects:
        index=effect['paragraph_index']-1
        if index>=len(paragraphs) or index in seen:raise ValueError('Paragraph effects require distinct in-range paragraph indices')
        seen.add(index)
        if not paragraphs[index] or (effect['kind']=='drop_cap' and paragraphs[index][0].isspace()):
            raise ValueError('A paragraph effect requires text; a drop cap must begin with a visible character')


def preflight_effect_creation(text,effects):
    from core.fonts import glyph_coverage
    validate_effect_paragraphs(text,effects)
    for effect in effects:
        if effect['kind']!='bullet':continue
        coverage=glyph_coverage('Wingdings',chr(0xF000+effect['symbol_code']))
        if coverage.get('resolved_font','').casefold()!='wingdings' or coverage.get('missing_glyphs'):
            raise ValueError('BULLET_FONT_UNAVAILABLE: install the requested Wingdings glyph before creating this native symbol')


def apply_created_paragraph_effects(shape,effects,factor):
    from core.appearance import read_text_runs
    # This is plain new text. Deferring empty-control paints prevents scratch
    # documents inside the native command group; marker recovery runs only in
    # the complete postflight after the group is closed.
    rows=read_text_runs(shape,defer_control_paints=True)
    if rows is None:raise RuntimeError('PARAGRAPH_EFFECT_CREATION_FAILED: missing pre-effect native font readback')
    baseline=[{key:row[key] for key in FONT_FIELDS if key in row} for row in rows]
    for effect in effects:
        paragraph=shape.Text.Story.Paragraphs.Item(effect['paragraph_index'])
        if effect['kind']=='bullet':
            paragraph.ApplyBulletEffect(chr(effect['symbol_code']),'Wingdings',effect['size_pt'],
                effect['baseline_shift_pt'],effect['position_mm']/factor,effect['hanging_indent'])
        else:paragraph.ApplyDropCapEffect(effect['lines'],effect['distance_mm']/factor,effect['hanging_indent'])
    return {'created_paragraph_effects':{'font_runs_before_effects':baseline}}


def _layout(text,effects):
    selected={e['paragraph_index']:e for e in effects};parts=text.split('\r')
    logical=0;native=0;result=[];markers=[];body=[]
    for index,part in enumerate(parts,1):
        effect=selected.get(index);length=len(part.encode('utf-16-le'))//2+(index<len(parts))
        extra=int(effect is not None and effect['kind']=='bullet')
        result.append({'logical':logical,'start':native,'end':native+length+extra,'text':part,'effect':effect})
        if effect is not None:
            marker={'start_utf16':native,'count_utf16':1,'kind':effect['kind']}
            if effect['kind']=='bullet':marker.update(symbol=chr(effect['symbol_code']),font='Wingdings')
            else:marker['text']=part[0]
            markers.append(marker)
        body.append(part[1:] if effect is not None and effect['kind']=='drop_cap' else part)
        logical+=length;native+=length+extra
    return result,markers,'\r'.join(body)


def verify_created_paragraph_effects(shape,op,receipt):
    from core.text_flow import rich_text_difference
    effects=op['paragraph_effects'];validate_effect_paragraphs(op['text'],effects)
    paragraphs,markers,body=_layout(op['text'],effects)
    def fail(reason):raise RuntimeError('PARAGRAPH_EFFECT_CREATION_FAILED: '+reason)
    if (shape.get('text')!=body or shape.get('display_text')!=op['text']
            or shape.get('paragraph_markers')!=markers):fail('native body, hidden letter or symbol encoding differs')
    restored=[]
    for row in shape['text_runs']:
        start=int(row['Start']);end=start+int(row['Length'])
        owners=[p for p in paragraphs if p['start']<=start<end<=p['end']]
        if len(owners)!=1:fail('native range crosses a paragraph boundary')
        owner=owners[0];effect=owner['effect'];kind=effect['kind'] if effect else None
        if row['Effect']!=({'bullet':1,'drop_cap':2}.get(kind,0)):fail('paragraph has a different native effect')
        requested={}
        if kind=='bullet':requested={'BulletFont':'Wingdings','BulletSymbol':chr(effect['symbol_code']),
            'BulletSize':effect['size_pt'],'BulletBaselineShift':effect['baseline_shift_pt'],
            'BulletHorizontalPosition':effect['position_mm'],'BulletHangingIndent':effect['hanging_indent']}
        elif kind=='drop_cap':requested={'DropCapLinesDropped':effect['lines'],
            'DropCapDistanceFromText':effect['distance_mm'],'DropCapHangingIndent':effect['hanging_indent']}
        for key,value in requested.items():
            actual=row[key]
            if (abs(actual-value)>0.00001 if isinstance(value,(int,float)) else actual!=value):fail('requested '+key+' differs')
        if kind=='bullet' and 'inline_marker' in row:continue
        item={key:row[key] for key in FONT_FIELDS if key in row}
        item['Start']=owner['logical']+start-owner['start']-int(kind=='bullet')
        if kind=='drop_cap' and 'inline_marker' in row:item['Text']=owner['text'][0]
        restored.append(item)
    baseline=receipt.get('created_paragraph_effects',{}).get('font_runs_before_effects')
    if baseline is None:fail('missing native font intent receipt')
    difference=rich_text_difference(baseline,restored)
    if difference:fail('body font or character geometry changed: '+str(difference))
    return {'native_paragraph_effects_verified':True,'editable_text_preserved':True}
