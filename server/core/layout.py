"""Document-local layer management and the v21 document-wide page background."""
from typing import Annotated, Literal
from pydantic import Field, model_validator
from core.contract_base import Model
from core.layout_readback import layer_record

Scope = Literal['page', 'master']
Channel = Annotated[int, Field(strict=True, ge=0, le=255)]


class LayerRename(Model):
    op: Literal['layer.rename']
    layer: str = Field(min_length=1)
    name: str = Field(min_length=1)
    scope: Scope = 'page'


class LayerDelete(Model):
    op: Literal['layer.delete']
    layer: str = Field(min_length=1)
    scope: Scope = 'page'
    delete_contents: bool = False


class LayerOrder(Model):
    op: Literal['layer.order']
    layer: str = Field(min_length=1)
    scope: Literal['page','master','page_master'] = 'page'
    position: Literal['front', 'back', 'above', 'below']
    reference_layer: str | None = None
    reference_scope: Literal['page','master','page_master'] | None = None

    @model_validator(mode='after')
    def reference(self):
        if self.position in {'above', 'below'}:
            requested=self.reference_scope or self.scope
            allowed={'page','page_master'} if self.scope=='page_master' else {self.scope}
            if requested not in allowed:
                raise ValueError('Layer order reference cannot cross this declared scope')
            if not self.reference_layer or (self.reference_layer == self.layer and requested==self.scope):
                raise ValueError('Relative layer order requires a distinct reference_layer')
        elif self.reference_layer is not None or self.reference_scope is not None:
            raise ValueError('front/back do not take a reference_layer')
        return self


class DocumentBackground(Model):
    op: Literal['document.set_background']
    mode: Literal['none', 'solid']
    color_rgb: tuple[Channel, Channel, Channel] | None = None
    print_export: bool | None = None

    @model_validator(mode='after')
    def color(self):
        if (self.mode == 'solid') != (self.color_rgb is not None):
            raise ValueError('Only a solid background requires color_rgb')
        return self


LAYOUT_OP_NAMES = {'layer.rename', 'layer.delete', 'layer.order', 'document.set_background'}


def layer_collection(doc, page, scope='page', *, allow_master_proxy=False):
    if scope == 'master':
        return doc.MasterPage.Layers
    if scope == 'page_master':
        return [layer for layer in page.AllLayers if bool(layer.Master)]
    if scope != 'page':
        raise ValueError('Unknown layer scope')
    return page.AllLayers if allow_master_proxy else page.Layers


def resolve_layer(doc, page, name, scope='page', *, allow_master_proxy=False):
    matches = [layer for layer in layer_collection(doc, page, scope,
        allow_master_proxy=allow_master_proxy) if str(layer.Name) == name]
    if len(matches) != 1:
        raise ValueError('Layer does not exist or is ambiguous in this scope: ' + name)
    return matches[0]


def read_background(page):
    return {'mode': int(page.Background), 'color': str(page.Color.ToString()),
            'print_export': bool(page.PrintExportBackground)}


def unique_layer_name(doc, page, name, scope, *, excluding=None):
    collections = [page.AllLayers] if scope == 'page' else [doc.MasterPage.Layers,
        *(other.AllLayers for other in doc.Pages)]
    for collection in collections:
        for layer in collection:
            # The old name is already unique in its native scope. Master
            # proxies repeat that one definition, rather than being collisions.
            if str(layer.Name) == name and name != excluding:
                raise ValueError('Layer name already exists: ' + name)


def preflight_layout(doc, page, op):
    if op['op'] == 'document.set_background':
        if int(page.Index) < 1:
            raise ValueError('A real bound page is required')
        return
    scope = op.get('scope') or 'page'
    layer = resolve_layer(doc, page, op['layer'], scope)
    if bool(layer.IsSpecialLayer):
        raise ValueError('Cannot rename, delete or reorder a system layer')
    if op['op'] == 'layer.rename':
        unique_layer_name(doc, page, op['name'], scope, excluding=op['layer'])
    elif op['op'] == 'layer.delete':
        if int(layer.Shapes.Count) and not op['delete_contents']:
            raise ValueError('Layer contains objects; delete_contents=True is required')
        regular = [other for other in layer_collection(doc, page, scope) if not bool(other.IsSpecialLayer)]
        if scope == 'page' and len(regular) <= 1:
            raise ValueError('Retain at least one normal layer on the page')
    elif op['op'] == 'layer.order' and op.get('reference_layer'):
        reference = resolve_layer(doc, page, op['reference_layer'], op.get('reference_scope') or scope)
        if bool(reference.IsSpecialLayer) or (str(reference.Name) == str(layer.Name) and bool(reference.Master)==bool(layer.Master)):
            raise ValueError('Layer order requires a distinct normal reference layer')


def apply_layout(doc, page, op, *, content_ids=()):
    kind = op['op']
    receipt = {'layout_op': kind, 'scope': op.get('scope') or 'page'}
    if kind == 'document.set_background':
        receipt['background_before'] = read_background(page)
        mode = 1 if op['mode'] == 'solid' else 0
        before = receipt['background_before']
        flag = op.get('print_export')
        flag = before['print_export'] if flag is None else flag
        if flag != before['print_export']:
            # v21 does not reliably record PrintExportBackground itself. Native
            # Background changes capture it in their before/after states. Bracket
            # the flag write with real mode changes so both Undo and Redo retain
            # the requested flag, even when the final background is disabled.
            page.Background = 0 if before['mode'] == 1 else 1
            page.PrintExportBackground = flag
            if int(page.Background) == mode:page.Background = 1-mode
        page.Background = mode
        if op['mode'] == 'solid':
            page.Color = doc.Application.CreateRGBColor(*op['color_rgb'])
        receipt['background_after'] = read_background(page)
        return receipt
    layer = resolve_layer(doc, page, op['layer'], receipt['scope'])
    receipt['layer_before'] = layer_record(layer)
    if kind == 'layer.rename':
        layer.Name = op['name']
    elif kind == 'layer.delete':
        if int(layer.Shapes.Count) and not content_ids:
            raise ValueError('Layer content identities must be captured before deleting objects')
        layer.Delete()
        receipt.update(layer_after=None, deleted_ids=list(content_ids))
        return receipt
    elif kind == 'layer.order':
        collection=(page.AllLayers if receipt['scope']=='page_master'
                    else layer_collection(doc,page,receipt['scope']))
        if op.get('reference_layer'):
            reference = resolve_layer(doc, page, op['reference_layer'], op.get('reference_scope') or receipt['scope'])
        else:
            others = [other for other in collection
                if not bool(other.IsSpecialLayer) and (str(other.Name),bool(other.Master))!=(op['layer'],bool(layer.Master))]
            reference = (others[0] if op['position'] == 'front' else others[-1]) if others else None
        if reference is not None:
            above = op['position'] in {'above', 'front'}
            order = [(str(other.Name),bool(other.Master)) for other in collection]
            satisfied = order.index((op['layer'],bool(layer.Master))) == order.index((str(reference.Name),bool(reference.Master))) + (-1 if above else 1)
            if not satisfied:
                (layer.MoveAbove if above else layer.MoveBelow)(reference)
            receipt['unchanged'] = satisfied
        else:
            receipt['unchanged'] = True
        receipt['layer_order_after'] = [str(other.Name) for other in collection]
    receipt['layer_after'] = layer_record(layer)
    return receipt
