"""Typed native page lifecycle with complete document preservation proofs.

Uses the public v21 Page.MoveTo/Delete, Document.InsertPagesEx and
ShapeRange.CopyToLayer APIs. No clipboard, UI commands or opaque macros.
"""
from copy import deepcopy
from math import isclose
import re
from typing import Literal

from pydantic import Field, model_validator
from core.contract_base import Model


class DuplicatePage(Model):
    op: Literal['page.duplicate'] = 'page.duplicate'
    page_index: int = Field(ge=1)
    insert_after: int | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, min_length=1)


class DeletePage(Model):
    op: Literal['page.delete'] = 'page.delete'
    page_index: int = Field(ge=1)
    replacement_page_index: int | None = Field(default=None, ge=1,
        description='Original ordinal of the surviving page to bind when deleting the bound page')


class MovePage(Model):
    op: Literal['page.move'] = 'page.move'
    page_index: int = Field(ge=1)
    destination_index: int = Field(ge=1)


class ReorderPages(Model):
    op: Literal['page.reorder'] = 'page.reorder'
    order: list[int] = Field(min_length=1)

    @model_validator(mode='after')
    def permutation(self):
        if sorted(self.order) != list(range(1, len(self.order)+1)):
            raise ValueError('order must contain each original page ordinal exactly once')
        return self


PAGE_MODELS = (DuplicatePage, DeletePage, MovePage, ReorderPages)
PAGE_OP_NAMES = frozenset(m.model_fields['op'].default for m in PAGE_MODELS)


def prepare_page_change(doc, before, op, bound_index):
    count = len(before['pages'])
    for key in ('page_index', 'destination_index', 'replacement_page_index'):
        if key in op and not 1 <= op[key] <= count:
            raise ValueError('Page ordinal is outside the document')
    kind = op['op']
    order = list(range(1, count+1))
    if kind == 'page.reorder':
        if len(op['order']) != count:
            raise ValueError('order must cover the complete current document')
        order = list(op['order'])
    elif kind == 'page.move':
        order.remove(op['page_index'])
        order.insert(op['destination_index']-1, op['page_index'])
    elif kind == 'page.delete':
        if count == 1:
            raise ValueError('Cannot delete the final page')
        if op.get('replacement_page_index') == op['page_index']:
            raise ValueError('The replacement page must survive deletion')
        order.remove(op['page_index'])
    elif kind == 'page.duplicate':
        after = op.get('insert_after', op['page_index'])
        if after > count:
            raise ValueError('insert_after is outside the document')
        order.insert(after, 'copy')
    else:
        raise ValueError('Unknown page operation')
    if order == list(range(1, count+1)):
        raise ValueError('The requested page order is already current')
    bound_original = bound_index
    if kind == 'page.delete' and bound_index == op['page_index']:
        bound_original = op.get('replacement_page_index', min(bound_index+1, count))
        if bound_original == bound_index:
            bound_original -= 1
    # Native ruler origin follows the active page. Read it on each prospective
    # survivor before the write, then restore the actual bound page.
    original_page = doc.ActivePage
    try:
        survivor = doc.Pages.Item(bound_original)
        survivor.Activate()
        origin = [float(doc.DrawingOriginX), float(doc.DrawingOriginY)]
    finally:
        original_page.Activate()
    return {'operation': op, 'order': order, 'bound_page_index': order.index(bound_original)+1,
            'origin': origin, 'source_index': op.get('page_index'),
            'source_name': str(doc.Pages.Item(op['page_index']).Name) if 'page_index' in op else None}


def _copy_layers(destination, source_layers):
    by_name = {str(layer.Name): layer for layer in destination.Layers}
    created = {}
    for layer in reversed(source_layers):
        label = str(layer.Name)
        target = by_name.get(label)
        if target is None:
            target = destination.CreateLayer(label)
        created[label] = target
    for layer in list(destination.Layers):
        if str(layer.Name) not in created and not bool(layer.IsSpecialLayer):
            if int(layer.Shapes.Count):raise RuntimeError('PAGE_COPY_FAILED: unexpected destination contents')
            layer.Delete()
    return created


def _copy_range(doc, roots, created, locks):
    shape_range = doc.Application.CreateShapeRange()
    for shape in roots:shape_range.Add(shape)
    if int(shape_range.Count)!=len(roots):
        raise RuntimeError('PAGE_COPY_FAILED: source range omitted an object')
    copied = list(shape_range.CopyToLayer(next(iter(created.values()))))
    if len(copied) != len(roots):
        raise RuntimeError('PAGE_COPY_FAILED: native root count differs')
    for old, new in zip(roots, copied):
        if str(old.Name) != str(new.Name) or int(old.Type) != int(new.Type):
            raise RuntimeError('PAGE_COPY_FAILED: native root correspondence differs')
    for old, new in reversed(list(zip(roots, copied))):
        new.MoveToLayer(created[str(old.Layer.Name)])
        new.OrderToFront()
    for shape,locked in zip(copied,locks):
        if locked:shape.Locked=True


def _copy_roots(doc, source_layers, created):
    roots = []
    for layer in source_layers:
        roots.extend(list(layer.Shapes))
    # Copy all roots together so native internal references (text chains,
    # connectors, groups, clones) are remapped by Corel, across layer boundaries.
    if not roots:
        return
    layer_flags=[(layer,bool(layer.Visible),bool(layer.Editable)) for layer in source_layers]
    locks=[bool(shape.Locked) for shape in roots]
    try:
        # Corel v21 omits shapes on hidden/non-editable layers and locked
        # objects from a ShapeRange. Materialize them only within this
        # command group, then restore the source flags before verification.
        for layer,visible,editable in layer_flags:
            if int(layer.Shapes.Count):
                if not visible:layer.Visible=True
                if not editable:layer.Editable=True
        for shape,locked in zip(roots,locks):
            if locked:shape.Locked=False
        _copy_range(doc, roots, created, locks)
    finally:
        for shape,locked in zip(roots,locks):
            if locked and not bool(shape.Locked):shape.Locked=True
        for layer,visible,editable in reversed(layer_flags):
            if bool(layer.Editable)!=editable:layer.Editable=editable
            if bool(layer.Visible)!=visible:layer.Visible=visible


def _copy_page(doc, source, insert_after, name):
    # Background is document-wide in v21. Assigning its current mode can
    # reset its color, so capture the color before any background setter.
    background=int(source.Background)
    background_color=str(source.Color.ToString())
    print_background=bool(source.PrintExportBackground)
    saved_color=doc.Application.CreateColor(background_color) if background==1 else None
    # Inserting before page1 uses BeforePage=True and the first existing page.
    destination = doc.InsertPagesEx(1, insert_after == 0, insert_after or 1,
                                   source.SizeWidth, source.SizeHeight)
    destination.Name = name
    if int(destination.Background)!=background:destination.Background=background
    if background==1 and str(destination.Color.ToString())!=background_color:
        destination.Color=saved_color
    if bool(destination.PrintExportBackground)!=print_background:
        destination.PrintExportBackground=print_background
    source_layers = [layer for layer in source.Layers if not bool(layer.Master)]
    created = _copy_layers(destination, source_layers)
    _copy_roots(doc, source_layers, created)
    # Restore the source top-to-bottom layer order and every local layer flag.
    previous=None
    for layer in source_layers:
        target = created[str(layer.Name)]
        if previous is not None and not bool(layer.IsSpecialLayer):
            target.MoveBelow(previous)
        target.Visible = layer.Visible
        target.Editable = layer.Editable
        target.Printable = layer.Printable
        previous=target
    return destination


def apply_page_change(doc, op, plan):
    if plan is None or plan['operation'] != op:
        raise ValueError('Page changes require complete preflight')
    kind = op['op']
    original = list(doc.Pages)
    if kind == 'page.duplicate':
        source = original[op['page_index']-1]
        copied = _copy_page(doc, source, op.get('insert_after', op['page_index']),
                            op.get('name', plan['source_name']+' (copy)'))
        copy_index = int(copied.Index)
    elif kind == 'page.delete':
        original[op['page_index']-1].Delete()
    elif kind == 'page.move':
        original[op['page_index']-1].MoveTo(op['destination_index'])
    else:
        for destination, old_index in enumerate(plan['order'], 1):
            original[old_index-1].MoveTo(destination)
    return {'page_order': plan['order'], 'bound_page_index': plan['bound_page_index'],
            **({'created_page_index': copy_index} if kind == 'page.duplicate' else {})}


def _positioned(page, ordinal):
    value = deepcopy(page)
    for shape in value['shapes']:
        shape['page'] = ordinal
    return value


def _renumbered_default_name(old_name, old_index, new_name, new_index):
    """Corel automatically renumbers its localized default page labels."""
    match=re.fullmatch(r'(页\s+|Page\s+)([1-9][0-9]*)',old_name,flags=re.IGNORECASE)
    return bool(match and int(match.group(2))==old_index
        and new_name==match.group(1)+str(new_index))


def verify_page_change(before, after, op, plan):
    from core.symbol_readback import canonical_definition_shapes
    from core.verify.delta import differences
    wanted = deepcopy(before)
    pages = []
    for ordinal, old_index in enumerate(plan['order'], 1):
        if old_index == 'copy':
            source = _positioned(before['pages'][op['page_index']-1], ordinal)
            actual = after['pages'][ordinal-1]
            expected_meta = {k:v for k,v in source.items() if k not in {'name', 'shapes'}}
            if expected_meta != {k:v for k,v in actual.items() if k not in {'name', 'shapes'}}:
                raise RuntimeError('PRESERVATION_FAILED: copied page layers, size or background differ: '+
                    str(differences(expected_meta,{k:v for k,v in actual.items() if k not in {'name','shapes'}})[:8]))
            if actual.get('name') != op.get('name', plan['source_name']+' (copy)'):
                raise RuntimeError('PRESERVATION_FAILED: copied page name differs')
            old_master = set(source.get('master_shape_ids', []))
            old_ids = {s['shape_id'] for p in before['pages'] for s in p['shapes']}
            local_ids = {s['shape_id'] for s in actual['shapes']} - old_master
            if old_ids & local_ids:
                raise RuntimeError('PRESERVATION_FAILED: copied local objects reuse source identities')
            if canonical_definition_shapes(source['shapes']) != canonical_definition_shapes(actual['shapes']):
                raise RuntimeError('PRESERVATION_FAILED: copied editable content, references or stacking differ')
            pages.append(deepcopy(actual))
        else:
            page=_positioned(before['pages'][old_index-1], ordinal)
            actual_name=after['pages'][ordinal-1].get('name')
            if _renumbered_default_name(page.get('name',''),old_index,actual_name,ordinal):
                page['name']=actual_name
            pages.append(page)
    wanted['pages'] = pages
    wanted['origin'] = plan['origin']
    dx,dy=(before['origin'][i]-plan['origin'][i] for i in (0,1))
    for page, actual in zip(pages, after['pages']):
        for key, displacement in (('native_page_left', dx), ('native_page_top', dy)):
            expected = page['canvas'][key] + displacement
            observed = actual['canvas'][key]
            # Preserve Corel's native unit precision. Only absorb arithmetic
            # noise in the known ruler-origin translation, not actual movement.
            page['canvas'][key] = observed if isclose(expected, observed, rel_tol=0, abs_tol=1e-10) else expected
    if 'master_page' in wanted:
        # The shared master is read in first-page coordinates. Each projection
        # above has already been checked against its original complete page.
        master = wanted['master_page']
        master['canvas'] = deepcopy(pages[0]['canvas'])
        projected = {s['shape_id']:s for s in pages[0]['shapes']}
        master['shapes'] = [{**deepcopy(projected[s['shape_id']]), 'page':0}
                            if s['shape_id'] in projected else s for s in master['shapes']]
    delta = differences(wanted, after)
    if delta:
        raise RuntimeError('PRESERVATION_FAILED: page lifecycle changed protected content: '+str(delta[:8]))
    return {'page_lifecycle_verified': True, 'all_surviving_pages_verified': True,
            'editable_copy_verified': op['op'] == 'page.duplicate',
            'bound_page_index': plan['bound_page_index']}
