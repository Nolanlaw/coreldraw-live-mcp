"""Bounded object discovery over the existing complete native batch snapshot."""
from __future__ import annotations

from pydantic import Field, field_validator
from core.contract_base import Model, Bounds


class ObjectQuery(Model):
    name_equals: str | None = None
    name_contains: str | None = None
    text_contains: str | None = None
    layer_name: str | None = None
    native_types: list[int] | None = Field(default=None, min_length=1, max_length=64)
    page_indices: list[int] | None = Field(default=None, min_length=1)
    region_mm: Bounds | None = None
    locked: bool | None = None
    case_sensitive: bool = False
    top_level_only: bool = False
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)

    @field_validator('page_indices')
    @classmethod
    def _validate_pages(cls, value):
        if value is not None and any(number < 1 for number in value):
            raise ValueError('page_indices must contain positive one-based page numbers')
        return value

def _intersects(bounds, region):
    return (bounds['x'] <= region.x + region.width and bounds['x'] + bounds['width'] >= region.x
            and bounds['y'] <= region.y + region.height and bounds['y'] + bounds['height'] >= region.y)


def _excerpt(text, needle, *, case_sensitive):
    if len(text) <= 240:
        return text
    # Search uses casefold, whose offsets may expand (for example sharp s).
    # Build the tiny offset map only for a long matched text, not every object.
    position=0
    if needle:
        if case_sensitive:
            position=text.find(needle)
        else:
            folded=text.casefold()
            folded_position=folded.find(needle.casefold())
            consumed=0
            for position,char in enumerate(text):
                consumed+=len(char.casefold())
                if consumed>folded_position:break
    start=max(0,min(position-80,len(text)-240))
    return ('…' if start else '')+text[start:start+240]+('…' if start+240<len(text) else '')


def query_snapshot(document: dict, query: ObjectQuery | dict | None = None) -> dict:
    query=ObjectQuery.model_validate(query or {})
    pages=document['pages']
    if query.page_indices is not None and any(n < 1 or n > len(pages) for n in query.page_indices):
        raise ValueError(f'Query page_indices must be within the document page range 1..{len(pages)}')
    normalize=(lambda text:text) if query.case_sensitive else str.casefold
    result=[]
    total=0
    for number,page in enumerate(pages,1):
        if query.page_indices is not None and number not in query.page_indices:continue
        for shape in page['shapes']:
            name=shape['name'];text=shape.get('text','')
            if query.native_types is not None and shape['native_type'] not in query.native_types:continue
            if query.top_level_only and shape['parent_path']:continue
            if query.locked is not None and shape['locked'] is not query.locked:continue
            if query.name_equals is not None and normalize(name)!=normalize(query.name_equals):continue
            if query.name_contains is not None and normalize(query.name_contains) not in normalize(name):continue
            if query.text_contains is not None and (shape['native_type']!=6 or normalize(query.text_contains) not in normalize(text)):continue
            if query.layer_name is not None and normalize(shape['layer'])!=normalize(query.layer_name):continue
            if query.region_mm is not None and not _intersects(shape['bounds'],query.region_mm):continue
            total+=1
            if total<=query.offset or len(result)>=query.limit:continue
            row={key:shape[key] for key in ('shape_id','name','type','native_type','layer','parent_path','bounds','locked')}
            # The page containing the snapshot owns the coordinate frame.
            row['page']=number
            if shape['native_type']==6:
                row.update(text_excerpt=_excerpt(text,query.text_contains,case_sensitive=query.case_sensitive),
                           text_length=len(text),text_truncated=len(text)>240)
            result.append(row)
    next_offset=query.offset+len(result)
    return {'objects':result,'total_matches':total,'returned':len(result),'offset':query.offset,
            'next_offset':next_offset if next_offset<total else None,
            'scope':query.model_dump(exclude_none=True),'page_count':len(pages)}
