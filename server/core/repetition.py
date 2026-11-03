"""Native StepAndRepeat, preserving every copied object's editable content."""
from copy import deepcopy
from typing import Literal

from pydantic import Field

from core.contract_base import Target
from core.clones import read_clone_state
from core.symbol_readback import read_symbol_content
from core.selection import selection_scope


class StepRepeat(Target):
    op: Literal['shape.step_repeat'] = 'shape.step_repeat'
    copies: int = Field(ge=1, le=1000)
    offset_x_mm: float = 0
    offset_y_mm: float = 0
    name_prefix: str = Field(min_length=1)


def preflight_repetition(parts, op, existing_names, *, current_count):
    """Reject unsupported graphs before Corel creates any native objects."""
    if current_count + len(parts) * op['copies'] > 100000:
        raise ValueError('Array exceeds the current complete document inspection scope')
    for shape in parts:
        kind = int(shape.Type)
        if kind not in {1, 2, 3, 4, 5, 6, 7, 23} or int(shape.Effects.Count):
            raise ValueError('Inspect and resolve associative effects before repeating this object')
        clone = read_clone_state(shape)
        if clone['is_clone'] or clone['clone_ids']:
            raise ValueError('Repeat independent objects or symbol instances; preserve clone graphs separately')
        if kind == 6 and int(shape.Text.Type) == 1:
            frame = shape.Text.Frame
            if frame.NextLinkedFrame is not None or frame.PreviousLinkedFrame is not None:
                raise ValueError('Detach or repeat the complete linked text story first')
    names = [f"{op['name_prefix']}_{i}" for i in range(1, op['copies'] + 1)]
    if set(names).intersection(existing_names):
        raise ValueError('Array output names must be unique within the page')
    return names


def apply_repetition(doc, source, op, geo, *, source_content=None, defer_content_proofs=False):
    """Use Corel's public native repetition; offsets use page-relative mm."""
    source_id = str(source.StaticID)
    before = source_content if source_content is not None else read_symbol_content(doc, [source], page_proof=True)
    box = geo.read_bounds(source)
    dx, dy = op['offset_x_mm'], op['offset_y_mm']
    with selection_scope(doc, source):
        # In cdrModeOffset v21 uses signed distances and ignores the direction
        # enums. Native positive Y points upwards; public page Y points down.
        generated = source.StepAndRepeat(op['copies'], dx / geo.factor, -dy / geo.factor,
                                         1, 1, 1, 3)
    if int(generated.Count) != op['copies']:
        raise RuntimeError('REPEAT_FAILED: native copy count differs')
    pending = [(generated.Item(i), geo.read_bounds(generated.Item(i)))
               for i in range(1, int(generated.Count) + 1)]
    instances = []
    for index in range(1, op['copies'] + 1):
        expected = {'x': box.x + index * dx, 'y': box.y + index * dy,
                    'width': box.width, 'height': box.height}
        found = next((i for i, (_, bounds) in enumerate(pending)
                      if all(abs(bounds.__dict__[k] - value) <= .00011 for k, value in expected.items())), None)
        if found is None:
            raise RuntimeError('REPEAT_FAILED: native offset or dimensions differ')
        match, _ = pending.pop(found)
        match.Name = f"{op['name_prefix']}_{index}"
        item={'shape_id': str(match.StaticID), 'index': index, 'name': str(match.Name)}
        if not defer_content_proofs:item['content']=read_symbol_content(doc,[match],page_proof=True)
        instances.append(item)
    return instances, {'source_id': source_id, 'source_content': before, 'array_instances': instances}


def verify_repetition(previous, current, op, row):
    """Bind full native readbacks to both snapshots and check every copy."""
    from core.symbol_verification import _bind_proof, _subtree
    source_id = row['source_id']
    if source_id not in previous or source_id not in current:
        raise RuntimeError('REPEAT_FAILED: source identity changed')
    _bind_proof(row['source_content'], previous, _subtree(previous, source_id),
                previous[source_id]['parent_path'])
    if current[source_id] != previous[source_id]:
        raise RuntimeError('REPEAT_FAILED: original object changed')
    created = set()
    if len(row['array_instances']) != op['copies']:
        raise RuntimeError('REPEAT_FAILED: missing copy readback')
    for index, item in enumerate(row['array_instances'], 1):
        sid = item['shape_id']
        if sid in previous or sid not in current or item['index'] != index:
            raise RuntimeError('REPEAT_FAILED: copy identities differ')
        parts = _subtree(current, sid)
        _bind_proof(item['content'], current, parts, current[sid]['parent_path'])
        local = deepcopy(item['content']['local_shapes'])
        local[0]['name'] = row['source_content']['local_shapes'][0]['name']
        if local != row['source_content']['local_shapes']:
            raise RuntimeError('REPEAT_FAILED: copied geometry, text, style or relationships differ')
        if current[sid]['name'] != f"{op['name_prefix']}_{index}":
            raise RuntimeError('REPEAT_FAILED: requested copy name differs')
        for key, offset in (('x', op['offset_x_mm']), ('y', op['offset_y_mm'])):
            if abs(current[sid]['bounds'][key] - previous[source_id]['bounds'][key] - index * offset) > .00011:
                raise RuntimeError('REPEAT_FAILED: requested physical offset differs')
        created.update(s['shape_id'] for s in parts)
    return created
