"""Replay the requested writes and compare their cumulative effect to final readback."""
from copy import deepcopy
from dataclasses import dataclass, field
import math

from core.geometry import _curve_box, _curve_matches, _requested_curve, _transform_curve
from core.special_fills import SPECIAL_FILL_OPS, verify_special_fill
from core.style_paint import color_matches, verify_gradient
from core.style_values import BLENDS
from .targets import _TRANSFORMS, _resolve_id


def _verify_final_fill(before, shape, op):
    kind = op['op']
    if kind in SPECIAL_FILL_OPS:
        verify_special_fill(shape.get('fill_details', {}), op)
        return
    if kind not in {'fill.set_rgb', 'fill.set_cmyk', 'fill.remove', 'fill.set_gradient'}:
        return
    if not any(key in s for s in (before, shape) for key in ('fill', 'fill_details')):
        return  # Minimal snapshots without a paint interface.
    fill = shape.get('fill')
    details = shape.get('fill_details') or {}
    if kind == 'fill.remove':
        if ('fill' not in shape or details or (fill is not None and
                (not isinstance(fill, dict) or str(fill.get('type', '')).lower() not in {'0', 'none', 'no_fill'}))):
            raise RuntimeError('READBACK_FAILED: requested fill removal differs')
    elif kind == 'fill.set_gradient':
        if ('fill' in shape and (not fill or str(fill.get('type')).lower() not in {'2', 'gradient', 'fountain'})):
            raise RuntimeError('READBACK_FAILED: requested gradient fill type differs')
        gradient = details.get('gradient', details.get('fountain', details))
        if not gradient and fill:
            gradient = fill.get('gradient', fill)
        verify_gradient(gradient, op)
    else:
        model = kind.removeprefix('fill.set_')
        channels = op.get('value', op.get(model))
        if (not isinstance(fill, dict) or details or str(fill.get('type', 1)).lower() not in {'1', 'uniform', model}
                or not color_matches(fill.get('color', fill.get(model, fill)), model, channels)):
            raise RuntimeError(f'READBACK_FAILED: requested {model} fill differs')


def _verify_final_outline(shape, op):
    outline = shape.get('outline') or {}
    if op['width_mm'] == 0:
        if str(outline.get('type')).lower() not in ('0', 'none', 'no_outline'):
            raise RuntimeError('READBACK_FAILED: outline removal differs')
        return
    if (str(outline.get('type', 1)) == '0'
            or not abs(outline.get('width_mm', float('inf')) - op['width_mm']) <= .001
            or ('rgb' in op and not color_matches(outline.get('color', outline), 'rgb', op['rgb']))):
        raise RuntimeError('READBACK_FAILED: outline width or color differs')
    for key in ('line_caps', 'line_join', 'start_arrow', 'end_arrow', 'dash_pattern'):
        if key in op and key in outline and op[key] != outline[key]:
            raise RuntimeError(f'READBACK_FAILED: outline {key} differs')


def _verify_final_transparency(shape, op):
    data = shape.get('transparency', shape.get('native_styles', {}).get('transparency'))
    if op['op'] == 'transparency.remove':
        if data and str(data.get('type', '')).lower() not in ('0', 'none'):
            raise RuntimeError('READBACK_FAILED: transparency removal differs')
        return
    data = data or {}
    percent = data.get('percent', data.get('uniform', data.get('Uniform')))
    if percent is None and 'startTransparency' in data:
        percent = 100 * float(data['startTransparency'])
    mode = data.get('blend_mode', data.get('mergeMode', data.get('MergeMode', data.get('mode', 'normal'))))
    wanted = op.get('blend_mode', 'normal')
    if (percent is None or not abs(float(percent) - op['percent']) <= .001
            or str(data.get('type', 'uniform')).lower() not in ('1', 'uniform')
            or str(mode) not in (wanted, str(BLENDS[wanted]))):
        raise RuntimeError('READBACK_FAILED: uniform transparency or blend mode differs')


def _final_curve_readback(before, actual, receipt):
    """Use the last set_paths proof only for a compact final snapshot."""
    if not receipt or not isinstance(actual, dict) or 'subpaths' in actual or not actual.get('sha256'):
        return actual
    # An unchanged digest can be an idempotent write, but only a matching
    # post-edit signature ties the detailed receipt to that final state.
    if 'curve_after_sha256' in receipt:
        if receipt['curve_after_sha256'] != actual['sha256']:
            return None
    elif isinstance(before, dict) and before.get('sha256') == actual['sha256']:
        return None
    return receipt.get('curve_after')


@dataclass
class _ShapeIntent:
    box: dict
    requested: dict = field(default_factory=dict)
    writes: dict = field(default_factory=dict)
    transforms: list = field(default_factory=list)
    curve: tuple | None = None
    changed_topology: bool = False
    rotation: float | None = None
    flips: int | None = None


def _record_write(state, op, receipt):
    kind = op['op']
    last = state.writes
    if kind.startswith('fill.'):
        last['fill'] = op
    elif kind.startswith('transparency.'):
        last['transparency'] = op
    elif kind == 'outline.set':
        last['outline'] = op
    elif kind == 'text.set_content':
        last['text'] = op
    elif kind == 'bitmap.convert_mode' and op.get('mode') == 'black_white':
        last.pop('fill', None)
        last.pop('outline', None)
    elif kind == 'curve.set_paths':
        last['set_paths'] = receipt
        state.curve = ('curve', _requested_curve(op['paths']))
        state.box = _curve_box(state.curve[1])
        state.requested.clear()
    elif kind.startswith('curve.'):
        # A local topology edit has its own proof. Never replay a transform on obsolete nodes.
        state.changed_topology = True
        state.curve = None
        state.requested.clear()
    elif kind in {'shape.create_rectangle', 'shape.create_ellipse', 'bitmap.import'}:
        state.box.update(op['bounds'])
        state.requested.update(op['bounds'])


def _original_curve(old):
    for field in ('curve', 'display_curve'):
        curve = old.get(field)
        if isinstance(curve, dict):
            curve = curve.get('subpaths')
        if isinstance(curve, list) and curve and all(isinstance(p, dict) and 'nodes' in p for p in curve):
            return field, deepcopy(curve)
    return None


def _bounds_update(op, box, states, previous, current, canvas):
    kind = op['op']
    if kind == 'shape.move':
        return {key: op[key] for key in ('x', 'y')}
    if kind == 'shape.resize':
        return {key: op[key] for key in ('width', 'height')}
    if kind == 'shape.set_bounds':
        return op['bounds']
    if kind != 'shape.align':
        return {}
    ref = {'x': 0, 'y': 0, **canvas}
    if op.get('reference') == 'shape':
        ref_id = _resolve_id(previous | current, op['reference_id'])
        if ref_id in states:
            ref = states[ref_id].box
        else:
            ref = previous.get(ref_id, current.get(ref_id, {})).get('bounds', {})
    update = {}
    for axis, pos, size in (('horizontal', 'x', 'width'), ('vertical', 'y', 'height')):
        if op.get(axis):
            fraction = {'left': 0, 'top': 0, 'center': .5, 'right': 1, 'bottom': 1}[op[axis]]
            update[pos] = ref[pos] + fraction * (ref[size] - box[size])
    return update


def _apply_bounds(state, update):
    box = state.box
    if state.curve is not None:
        new = box | update
        sx = new['width'] / box['width'] if box['width'] else 1
        sy = new['height'] / box['height'] if box['height'] else 1
        _transform_curve(state.curve[1], lambda x, y: (new['x'] + (x - box['x']) * sx,
                                                       new['y'] + (y - box['y']) * sy))
    box.update(update)
    state.requested.update(update)


def _record_flip(state, op, receipt):
    axis = op['axis']
    recorded = receipt.get('flip', receipt.get('flip_axis', receipt.get('axis', axis)))
    if isinstance(recorded, dict):
        recorded = recorded.get('axis')
    if recorded not in (axis, True) or receipt.get('flipped') is False:
        raise RuntimeError('READBACK_FAILED: recorded flip differs from requested axis')
    state.flips = (state.flips or 0) ^ {'horizontal': 1, 'vertical': 2, 'both': 3}[axis]


def _curve_transform(box, op, delta, reference_point):
    x, y, w, h = (box[k] for k in ('x', 'y', 'width', 'height'))
    cx, cy = x + w / 2, y + h / 2
    if op['op'] == 'shape.flip':
        axis = op['axis']
        ax = -1 if axis in ('horizontal', 'both') else 1
        ay = -1 if axis in ('vertical', 'both') else 1
        return lambda px, py: (cx + ax * (px - cx), cy + ay * (py - cy))
    if op['op'] == 'shape.rotate':
        c, s = math.cos(math.radians(delta)), math.sin(math.radians(delta))
        return lambda px, py: (cx + c * (px - cx) + s * (py - cy), cy - s * (px - cx) + c * (py - cy))
    u, v = {1: (1, 0), 2: (.5, 0), 3: (0, 0), 4: (0, .5), 5: (0, 1), 6: (.5, 1),
            7: (1, 1), 8: (1, .5)}.get(reference_point, (.5, .5))
    cx, cy = x + w * u, y + h * v
    sx, sy = (math.tan(math.radians(op.get(k, 0))) for k in ('angle_x', 'angle_y'))
    return lambda px, py: (px + sx * (py - cy), py - sy * (px - cx))


def _apply_transform(state, old, op, receipt, update, reference_point):
    state.transforms.append(op)
    if update:
        _apply_bounds(state, update)
        return
    delta = None
    if op['op'] == 'shape.rotate':
        angle = state.rotation if state.rotation is not None else old.get('rotation_degrees', 0)
        delta = op['angle_degrees'] - angle
        state.rotation = op['angle_degrees'] % 360
    elif op['op'] == 'shape.flip':
        _record_flip(state, op, receipt)
        if state.curve is None:
            state.requested.update(state.box)
            return
    if state.curve is not None:
        transform = _curve_transform(state.box, op, delta, reference_point)
        _transform_curve(state.curve[1], transform)
        state.box = _curve_box(state.curve[1])
    state.requested.clear()


def _check_geometry(sid, old, shape, state):
    if any(not abs(shape.get('bounds', {}).get(k, float('inf')) - v) <= .001
           for k, v in state.requested.items()):
        raise RuntimeError(f'READBACK_FAILED: requested geometry differs for {sid}')
    if state.rotation is not None:
        angle = shape.get('rotation_degrees')
        if angle is None or not abs((angle - state.rotation + 180) % 360 - 180) <= .01:
            raise RuntimeError(f'READBACK_FAILED: requested rotation differs for {sid}')
    transforms = state.transforms
    if len(transforms) == 1 and transforms[0]['op'] == 'shape.skew' and state.curve is None:
        skew = transforms[0]
        if (any(skew.get(k) for k in ('angle_x', 'angle_y'))
                and all(old.get(k) == shape.get(k) for k in
                        ('bounds', 'curve', 'display_curve', 'native_shape', 'mesh_placement'))):
            raise RuntimeError(f'READBACK_FAILED: skew did not change geometry for {sid}')
    if state.flips is not None:
        _check_flips(sid, old, shape, state)
    if state.curve is not None:
        field, expected = state.curve
        actual = _final_curve_readback(old.get(field), shape.get(field), state.writes.get('set_paths'))
        if not _curve_matches(expected, actual, reflection=bool(state.flips)):
            raise RuntimeError(f'READBACK_FAILED: final {field} geometry differs or lacks detailed subpaths for {sid}')


def _check_flips(sid, old, shape, state):
    for bit, flag in ((1, 'flipped_horizontal'), (2, 'flipped_vertical')):
        if (flag in old or flag in shape) and shape.get(flag) != (bool(old.get(flag)) ^ bool(state.flips & bit)):
            raise RuntimeError(f'READBACK_FAILED: flip state differs for {sid}')
    if state.flips and state.curve is None and old.get('curve') and old['curve'] == shape.get('curve'):
        raise RuntimeError(f'READBACK_FAILED: flip left the native curve unchanged for {sid}')


def _check_writes(old, shape, intent):
    if 'text' in intent and shape.get('text') != intent['text']['value']:
        raise RuntimeError('READBACK_FAILED: text change did not take effect')
    if 'fill' in intent:
        _verify_final_fill(old, shape, intent['fill'])
    if 'outline' in intent:
        _verify_final_outline(shape, intent['outline'])
    if 'transparency' in intent:
        _verify_final_transparency(shape, intent['transparency'])


def _verify_final_intent(previous, current, canvas, operations, results, reference_point):
    """Replay absolute writes in operation order and accumulate relative transforms."""
    states = {}
    for op, receipt in zip(operations, results):
        sid = receipt.get('shape_id')
        if not sid:
            continue
        old = previous.get(sid, {})
        if sid not in states:
            initial = previous.get(sid, current.get(sid, {}))
            states[sid] = _ShapeIntent(dict(initial.get('bounds', {})))
        state = states[sid]
        _record_write(state, op, receipt)
        if op['op'] not in _TRANSFORMS:
            continue
        if not state.changed_topology and state.curve is None:
            state.curve = _original_curve(old)
        if state.curve is not None and not {'x', 'y', 'width', 'height'} <= state.box.keys():
            state.box.update(_curve_box(state.curve[1]))
        update = _bounds_update(op, state.box, states, previous, current, canvas)
        _apply_transform(state, old, op, receipt, update, reference_point)

    for sid in states.keys() & current.keys():
        old, shape = previous.get(sid, {}), current[sid]
        _check_geometry(sid, old, shape, states[sid])
        _check_writes(old, shape, states[sid].writes)
    return {sid: state.writes for sid, state in states.items()}
