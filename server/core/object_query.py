"""Bounded object discovery over the existing complete native batch snapshot."""
from __future__ import annotations

from pydantic import Field, field_validator
from core.contract_base import Model, Bounds
from core.spatial_index import (MIN_INDEX_SHAPES, SpatialSnapshotIndex, _intersects,
                                get_or_build_spatial_index)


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


def uses_index(query):
    return (query.region_mm is not None or query.layer_name is not None or query.native_types is not None
            or query.name_equals is not None or query.text_contains is not None or query.top_level_only)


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


def _project(shape, page_number, query):
    row = {key: shape[key] for key in ('shape_id', 'name', 'type', 'native_type', 'layer', 'locked')}
    # The enclosing page owns the coordinate frame. Do not leak mutable
    # references into an indexed snapshot through a returned query row.
    row.update(page=page_number, bounds=shape['bounds'].copy(), parent_path=shape['parent_path'][:])
    if shape['native_type'] == 6:
        text = shape.get('text', '')
        row.update(text_excerpt=_excerpt(text, query.text_contains, case_sensitive=query.case_sensitive),
                   text_length=len(text), text_truncated=len(text) > 240)
    return row


def _compile_predicate(query, indexed):
    normalize = (lambda text: text) if query.case_sensitive else str.casefold
    exact = normalize(query.name_equals) if query.name_equals is not None else None
    contains = normalize(query.name_contains) if query.name_contains is not None else None
    text = normalize(query.text_contains) if query.text_contains is not None else None
    layer = normalize(query.layer_name) if query.layer_name is not None else None
    kinds = set(query.native_types) if query.native_types else None
    region = None if indexed else query.region_mm

    def matches(shape):
        if kinds is not None and shape["native_type"] not in kinds:
            return False
        if query.top_level_only and shape["parent_path"]:
            return False
        if query.locked is not None and shape["locked"] is not query.locked:
            return False
        if exact is not None and normalize(shape["name"]) != exact:
            return False
        if contains is not None and contains not in normalize(shape["name"]):
            return False
        if text is not None and (shape["native_type"] != 6 or text not in normalize(shape.get("text", ""))):
            return False
        if layer is not None and normalize(shape["layer"]) != layer:
            return False
        return region is None or _intersects(shape["bounds"], region)

    return matches


def _exact_posting(query):
    if query.locked is not None or query.name_contains is not None or query.text_contains is not None:
        return False
    if query.case_sensitive and (query.name_equals is not None or query.layer_name is not None):
        return False
    return sum((query.region_mm is not None, query.name_equals is not None, query.layer_name is not None,
                query.native_types is not None, query.top_level_only)) <= 1


def _candidates(pages, query, index):
    selected = set(query.page_indices) if query.page_indices is not None else None
    for number, page in enumerate(pages, 1):
        if selected is not None and number not in selected:
            continue
        shapes = page["shapes"]
        ordinals = index.pages[number-1].candidates(shapes, query) if index else range(len(shapes))
        yield number, shapes, ordinals


def _paginate(pages, query, index):
    """Page and posting order are native order, even across offset boundaries."""
    exact = index is not None and _exact_posting(query)
    matches = _compile_predicate(query, index is not None)
    result = []
    total = 0
    for number, shapes, ordinals in _candidates(pages, query, index):
        if exact:
            start = max(0, query.offset - total)
            end = start + query.limit - len(result)
            result.extend(_project(shapes[i], number, query) for i in ordinals[start:end])
            total += len(ordinals)
            continue
        for i in ordinals:
            if matches(shapes[i]):
                total += 1
                if total > query.offset and len(result) < query.limit:
                    result.append(_project(shapes[i], number, query))
    return result, total


def query_snapshot(document: dict, query: ObjectQuery | dict | None = None, *,
                   spatial_index: SpatialSnapshotIndex | None = None) -> dict:
    query=ObjectQuery.model_validate(query or {})
    pages=document['pages']
    if query.page_indices is not None and any(n < 1 or n > len(pages) for n in query.page_indices):
        raise ValueError(f'Query page_indices must be within the document page range 1..{len(pages)}')
    if spatial_index is not None and not spatial_index.matches(document):
        spatial_index = None
    if spatial_index is None and uses_index(query) and sum(len(p['shapes']) for p in pages) >= MIN_INDEX_SHAPES:
        spatial_index = get_or_build_spatial_index(document)
    result, total = _paginate(pages, query, spatial_index)
    next_offset=query.offset+len(result)
    return {'objects':result,'total_matches':total,'returned':len(result),'offset':query.offset,
            'next_offset':next_offset if next_offset<total else None,
            'scope':query.model_dump(exclude_none=True),'page_count':len(pages)}
