"""Hatch, texture and PostScript proofs."""
from __future__ import annotations

import math
from .fill_models import HatchLine, quantize_texture_rgb
from .fill_readback import _parameter_index
from typing import Any


def _verify_hatch(actual: dict[str, Any], op: dict[str, Any]) -> None:
    patterns_exp = op.get('patterns', [])
    patterns_act = actual.get('patterns', [])
    if len(patterns_act) != len(patterns_exp):
        raise RuntimeError(f"READBACK_FAILED: hatch pattern count mismatch: expected {len(patterns_exp)}, got {len(patterns_act)}")

    for idx, (p_act, p_exp) in enumerate(zip(patterns_act, patterns_exp)):
        if isinstance(p_exp, HatchLine):
            p_exp = p_exp.model_dump()
        angle_diff = (p_act['angle_degrees'] - p_exp['angle_degrees'] + 180) % 360 - 180
        if abs(angle_diff) > 1e-4:
            raise RuntimeError(f"READBACK_FAILED: hatch pattern {idx} angle mismatch: expected {p_exp['angle_degrees']}, got {p_act['angle_degrees']}")
        for k in ('spacing_mm', 'shift_mm', 'origin_x_mm', 'origin_y_mm', 'width_mm'):
            exp_val = float(p_exp.get(k, 0.0 if 'origin' in k or k == 'shift_mm' else p_exp[k]))
            if abs(float(p_act[k]) - exp_val) > 1e-5:
                raise RuntimeError(f"READBACK_FAILED: hatch pattern {idx} {k} mismatch: expected {exp_val}, got {p_act[k]}")
        if tuple(p_act['rgb']) != tuple(p_exp['rgb']):
            raise RuntimeError(f"READBACK_FAILED: hatch pattern {idx} rgb mismatch: expected {p_exp['rgb']}, got {p_act['rgb']}")
        exp_dash = p_exp.get('dash_pattern') or []
        act_dash = p_act.get('dash_pattern') or []
        if list(act_dash) != list(exp_dash):
            raise RuntimeError(f"READBACK_FAILED: hatch pattern {idx} dash_pattern mismatch: expected {exp_dash}, got {act_dash}")

    bg_exp = op.get('background_rgb')
    bg_act = actual.get('background_rgb')
    if bg_exp is None:
        if bg_act is not None:
            raise RuntimeError(f"READBACK_FAILED: expected transparent hatch background, got {bg_act}")
    else:
        if bg_act is None or tuple(bg_act) != tuple(bg_exp):
            raise RuntimeError(f"READBACK_FAILED: hatch background_rgb mismatch: expected {bg_exp}, got {bg_act}")

    for k in ('transform_with_shape', 'scale_lines_with_shape', 'use_world_coordinates'):
        exp_flag = op.get(k, True if 'shape' in k else False)
        if bool(actual.get(k)) != bool(exp_flag):
            raise RuntimeError(f"READBACK_FAILED: hatch {k} mismatch: expected {exp_flag}, got {actual.get(k)}")

    for k in ('fill_scale_x', 'fill_scale_y', 'line_scale'):
        exp_scale = float(op.get(k, 1.0))
        if abs(float(actual.get(k, 1.0)) - exp_scale) > 1e-5:
            raise RuntimeError(f"READBACK_FAILED: hatch {k} mismatch: expected {exp_scale}, got {actual.get(k)}")

    rot_diff = (actual.get('rotation_degrees', 0.0) - op.get('rotation_degrees', 0.0) + 180) % 360 - 180
    if abs(rot_diff) > 1e-4:
        raise RuntimeError("READBACK_FAILED: hatch rotation mismatch")
    if abs(actual.get('skew_degrees', 0.0) - op.get('skew_degrees', 0.0)) > 1e-4:
        raise RuntimeError("READBACK_FAILED: hatch skew mismatch")


def _verify_texture(actual: dict[str, Any], op: dict[str, Any]) -> None:
    if actual.get('library_name') != op.get('library_name'):
        raise RuntimeError(f"READBACK_FAILED: texture library_name mismatch: expected {op.get('library_name')}, got {actual.get('library_name')}")
    if actual.get('texture_name') != op.get('texture_name'):
        raise RuntimeError(f"READBACK_FAILED: texture texture_name mismatch: expected {op.get('texture_name')}, got {actual.get('texture_name')}")

    for k in ('tile_width_mm', 'tile_height_mm', 'origin_x_mm', 'origin_y_mm'):
        exp_v = float(op.get(k, 5.0 if 'tile' in k else 0.0))
        if abs(float(actual.get(k, 0.0)) - exp_v) > 2e-5:
            raise RuntimeError(f"READBACK_FAILED: texture {k} mismatch: expected {exp_v}, got {actual.get(k)}")

    for k in ('mirror_x', 'mirror_y', 'transform_with_shape'):
        exp_v = bool(op.get(k, False if 'mirror' in k else True))
        if bool(actual.get(k)) != exp_v:
            raise RuntimeError(f"READBACK_FAILED: texture {k} mismatch: expected {exp_v}, got {actual.get(k)}")

    if int(actual.get('resolution_dpi', 300)) != int(op.get('resolution_dpi', 300)):
        raise RuntimeError(f"READBACK_FAILED: texture resolution_dpi mismatch: expected {op.get('resolution_dpi', 300)}, got {actual.get('resolution_dpi')}")
    if int(actual.get('tile_offset_percent', 0)) != int(op.get('tile_offset_percent', 0)):
        raise RuntimeError(f"READBACK_FAILED: texture tile_offset_percent mismatch: expected {op.get('tile_offset_percent', 0)}, got {actual.get('tile_offset_percent')}")
    if actual.get('tile_offset_type', 'rows') != op.get('tile_offset_type', 'rows'):
        raise RuntimeError(f"READBACK_FAILED: texture tile_offset_type mismatch: expected {op.get('tile_offset_type', 'rows')}, got {actual.get('tile_offset_type')}")

    width_mm = float(op.get('tile_width_mm', 5.0))
    height_mm = float(op.get('tile_height_mm', 5.0))
    axis_error = lambda length: math.degrees(math.asin(min(1.0, math.sqrt(2) * 0.0001 / length))) + 1e-5
    angle_bound = axis_error(width_mm)
    angle_error = (actual.get('rotation_degrees', 0.0) - op.get('rotation_degrees', 0.0) + 180) % 360 - 180
    if abs(angle_error) > angle_bound:
        raise RuntimeError(f"READBACK_FAILED: texture rotation exceeds native coordinate quantization (error: {angle_error}, bound: {angle_bound})")
    skew_bound = angle_bound + axis_error(height_mm)
    if abs(actual.get('skew_degrees', 0.0) - op.get('skew_degrees', 0.0)) > skew_bound:
        raise RuntimeError(f"READBACK_FAILED: texture skew exceeds native coordinate quantization (bound: {skew_bound})")

    actual_params = actual.get('parameters', [])
    for p_op in op.get('parameters', []):
        p_name = p_op['name'] if isinstance(p_op, dict) else p_op.name
        try:
            act_p = actual_params[_parameter_index(actual_params, p_op) - 1]
        except ValueError as exc:
            raise RuntimeError(f"READBACK_FAILED: {exc}") from exc
        p_num = p_op.get('number') if isinstance(p_op, dict) else p_op.number
        p_rgb = p_op.get('rgb') if isinstance(p_op, dict) else p_op.rgb
        p_hsb = p_op.get('hsb') if isinstance(p_op, dict) else p_op.hsb
        p_cmyk = p_op.get('cmyk') if isinstance(p_op, dict) else p_op.cmyk
        if p_num is not None:
            if act_p.get('number') != p_num:
                raise RuntimeError(f"READBACK_FAILED: texture parameter '{p_name}' number mismatch: expected {p_num}, got {act_p.get('number')}")
        elif p_rgb is not None:
            expected_rgb = quantize_texture_rgb(p_rgb)
            if tuple(act_p.get('rgb', ())) != tuple(expected_rgb):
                raise RuntimeError(f"READBACK_FAILED: texture parameter '{p_name}' rgb mismatch: expected {expected_rgb} (quantized from {p_rgb}), got {act_p.get('rgb')}")
        elif p_hsb is not None:
            if tuple(act_p.get('hsb', ())) != tuple(p_hsb):
                raise RuntimeError(f"READBACK_FAILED: texture parameter '{p_name}' hsb mismatch: expected {p_hsb}, got {act_p.get('hsb')}")
        elif p_cmyk is not None:
            if tuple(act_p.get('cmyk', ())) != tuple(p_cmyk):
                raise RuntimeError(f"READBACK_FAILED: texture parameter '{p_name}' cmyk mismatch: expected {p_cmyk}, got {act_p.get('cmyk')}")


def _verify_postscript(actual: dict[str, Any], op: dict[str, Any]) -> None:
    if actual.get('preset_index') != op.get('preset_index'):
        raise RuntimeError(f"READBACK_FAILED: PostScript preset_index mismatch: expected {op.get('preset_index')}, got {actual.get('preset_index')}")

    if op.get('parameters') is not None:
        act_params = actual.get('parameters', [])
        if len(act_params)!=len(op['parameters']):raise RuntimeError('READBACK_FAILED: PostScript parameter count differs')
        for i, exp_val in enumerate(op['parameters']):
            if i >= len(act_params):
                raise RuntimeError(f"READBACK_FAILED: PostScript parameter {i+1} missing from actual readback")
            if act_params[i] != exp_val:
                raise RuntimeError(f"READBACK_FAILED: PostScript parameter {i+1} mismatch: expected {exp_val}, got {act_params[i]}")


def verify_special_fill(details: dict[str, Any], op: dict[str, Any]) -> None:
    op_name = op.get('op')
    names={'fill.set_hatch':'hatch','fill.set_texture':'texture','fill.set_postscript':'postscript'}
    if op_name not in names:raise ValueError(f'Unknown operation: {op_name}')
    key=names[op_name];actual=details.get(key,details)
    required={
        'hatch':{'patterns','background_rgb','fill_scale_x','fill_scale_y','line_scale','rotation_degrees','skew_degrees',
                 'transform_with_shape','scale_lines_with_shape','use_world_coordinates','fill_style'},
        'texture':{'library_name','texture_name','style_name','parameters','tile_width_mm','tile_height_mm',
                   'origin_x_mm','origin_y_mm','rotation_degrees','skew_degrees','mirror_x','mirror_y',
                   'transform_with_shape','resolution_dpi','tile_offset_percent','tile_offset_type','fill_style'},
        'postscript':{'preset_index','preset_name','parameters','num_params','user_function','fill_style'}}[key]
    if not required.issubset(actual) or not isinstance(actual['fill_style'],dict):
        raise RuntimeError('READBACK_FAILED: incomplete special-fill readback')
    if str(actual['fill_style'].get('type'))!={'hatch':'12','texture':'11','postscript':'6'}[key]:
        raise RuntimeError('READBACK_FAILED: native special-fill style type differs')
    if op_name == 'fill.set_hatch':
        actual = details.get('hatch', details)
        _verify_hatch(actual, op)
    elif op_name == 'fill.set_texture':
        actual = details.get('texture', details)
        _verify_texture(actual, op)
    elif op_name == 'fill.set_postscript':
        actual = details.get('postscript', details)
        _verify_postscript(actual, op)
    else:
        raise ValueError(f"Unknown operation: {op_name}")
