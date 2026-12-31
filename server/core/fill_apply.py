"""Guard and apply per fill family."""
from __future__ import annotations

from .fill_models import HatchFill, HatchLine, PostScriptFill, TextureFill
from .fill_proofs import verify_special_fill
from .fill_readback import _parameter_index, _texture_parameters, read_special_fill
from core.style_values import resolved_native_style
from typing import Any


def preflight_special_fill(shape: Any, op: dict[str, Any]) -> dict:
    if bool(shape.Locked) or not bool(shape.Layer.Editable):
        raise ValueError('Fill target is locked')
    if int(shape.Type) not in {1, 2, 3, 4}:
        raise ValueError('Special fill requires a native vector target')
    if int(shape.Effects.Count):
        raise ValueError('Inspect and resolve existing effects before changing a special fill')

    op_name = op.get('op')
    if op_name == 'fill.set_hatch':
        return HatchFill.model_validate(op).model_dump(exclude_none=True)
    elif op_name == 'fill.set_texture':
        return TextureFill.model_validate(op).model_dump(exclude_none=True)
    elif op_name == 'fill.set_postscript':
        return PostScriptFill.model_validate(op).model_dump(exclude_none=True)
    else:
        raise ValueError(f"Unknown special fill operation: {op_name}")


def _apply_hatch(shape, op, app, factor):
    patterns = op['patterns']
    p0 = patterns[0]
    if isinstance(p0, HatchLine):
        p0 = p0.model_dump()
    bg_rgb = op.get('background_rgb')
    # The generated v21 signature requires an optional IDispatch. Its
    # typelib's integer-0 default is not a Python COM null pointer.
    bg_color = app.CreateRGBColor(*bg_rgb) if bg_rgb is not None else None

    fill = shape.Fill.ApplyCustomHatchFill(
        p0['angle_degrees'],
        p0['spacing_mm'] / factor,
        p0.get('shift_mm', 0.0) / factor,
        p0.get('origin_x_mm', 0.0) / factor,
        p0.get('origin_y_mm', 0.0) / factor,
        -1.0,
        app.CreateRGBColor(*p0['rgb']),
        None,
        -1.0,
        p0['width_mm'] / factor,
        bg_color,
        op.get('transform_with_shape', True),
        op.get('scale_lines_with_shape', True),
        op.get('use_world_coordinates', False),
        op.get('fill_scale_x', 1.0),
        op.get('line_scale', 1.0),
        op.get('rotation_degrees', 0.0),
        op.get('skew_degrees', 0.0),
    )

    for p in patterns[1:]:
        if isinstance(p, HatchLine):
            p = p.model_dump()
        fill.AddPattern(
            p['angle_degrees'],
            p['spacing_mm'] / factor,
            p.get('shift_mm', 0.0) / factor,
            p.get('origin_x_mm', 0.0) / factor,
            p.get('origin_y_mm', 0.0) / factor,
            -1.0,
            app.CreateRGBColor(*p['rgb']),
            None,
            -1.0,
            p['width_mm'] / factor,
        )

    patterns_owner = fill.Patterns
    for i, p_spec in enumerate(patterns, 1):
        if isinstance(p_spec, HatchLine):
            p_spec = p_spec.model_dump()
        pat = patterns_owner.Item(i)
        pat.Outline.Width = p_spec['width_mm'] / factor
        pat.Shift = p_spec.get('shift_mm', 0.0) / factor
        pat.OriginX = p_spec.get('origin_x_mm', 0.0) / factor
        pat.OriginY = p_spec.get('origin_y_mm', 0.0) / factor
        pat.Spacing = p_spec['spacing_mm'] / factor
        pat.Angle = p_spec['angle_degrees']
        pat.Outline.Color = app.CreateRGBColor(*p_spec['rgb'])
        dashes = p_spec.get('dash_pattern', [])
        if dashes:
            num_pairs = len(dashes) // 2
            pat.Outline.Style = app.CreateOutlineStyle(num_pairs, tuple(dashes))

    if 'fill_scale_x' in op:
        fill.FillScaleX = op['fill_scale_x']
    if 'fill_scale_y' in op:
        fill.FillScaleY = op['fill_scale_y']
    if 'line_scale' in op:
        fill.SetLineScale(op['line_scale'])
    fill.RotationAngle = op.get('rotation_degrees', 0.0)
    fill.SkewAngle = op.get('skew_degrees', 0.0)
    fill.TransformWithShape = op.get('transform_with_shape', True)
    fill.ScaleLinesWithShape = op.get('scale_lines_with_shape', True)
    fill.UseWorldCoordinates = op.get('use_world_coordinates', False)
    if bg_rgb is not None:
        fill.BackColor = app.CreateRGBColor(*bg_rgb)
    else:
        fill.SetNoBackColor()


def _apply_texture(shape, op, app, geo, factor):
    fill = shape.Fill.ApplyTextureFill(op['texture_name'], op['library_name'])
    fill.TileWidth = op.get('tile_width_mm', 5.0) / factor
    fill.TileHeight = op.get('tile_height_mm', 5.0) / factor
    fill.OriginX, fill.OriginY = geo.point(op.get('origin_x_mm', 0.0), op.get('origin_y_mm', 0.0))
    fill.RotationAngle = op.get('rotation_degrees', 0.0)
    fill.SkewAngle = op.get('skew_degrees', 0.0)
    fill.MirrorFillX = op.get('mirror_x', False)
    fill.MirrorFillY = op.get('mirror_y', False)
    fill.TransformWithShape = op.get('transform_with_shape', True)
    fill.Resolution = op.get('resolution_dpi', 300)
    fill.TileOffset = op.get('tile_offset_percent', 0)
    fill.TileOffsetType = 1 if op.get('tile_offset_type') == 'columns' else 0

    properties_owner = fill.Properties  # HOLD ALIVE!
    original_parameters=_texture_parameters(fill)
    requested = set()
    for param in op.get('parameters', []):
        index = _parameter_index(original_parameters, param)
        if index in requested:
            raise ValueError("Repeated native texture parameter index")
        requested.add(index)
        prop = properties_owner.Item(index)
        p_num = param.get('number') if isinstance(param, dict) else param.number
        p_rgb = param.get('rgb') if isinstance(param, dict) else param.rgb
        p_hsb = param.get('hsb') if isinstance(param, dict) else param.hsb
        p_cmyk = param.get('cmyk') if isinstance(param, dict) else param.cmyk
        expected_type=0 if p_num is not None else 1 if p_rgb is not None else 2 if p_hsb is not None else 3
        if int(prop.Type)!=expected_type:raise ValueError('Texture parameter value uses the wrong native color/numeric type')
        if p_num is not None:
            prop.Value = int(p_num)
        elif p_rgb is not None:
            prop.Value = app.CreateRGBColor(*p_rgb)
        elif p_hsb is not None:
            prop.Value = app.CreateHSBColor(*p_hsb)
        elif p_cmyk is not None:
            prop.Value = app.CreateCMYKColor(*p_cmyk)
    return original_parameters, requested


def apply_special_fill(shape: Any, op: dict[str, Any], app: Any, geo: Any) -> dict[str, Any]:
    op=preflight_special_fill(shape, op)
    op_name = op['op']
    factor = float(getattr(geo, 'factor', 1.0))

    if op_name == 'fill.set_hatch':
        _apply_hatch(shape, op, app, factor)
    elif op_name == 'fill.set_texture':
        original_parameters, requested = _apply_texture(shape, op, app, geo, factor)
    elif op_name == 'fill.set_postscript':
        fill = shape.Fill.ApplyPostscriptFill(op['preset_index'])
        if op.get('parameters') is not None:
            style = resolved_native_style(shape.Style.GetProperty('fill'))
            num_params = int(style['numParams'])
            if len(op['parameters']) != num_params:
                raise ValueError(f"Preset requires all {num_params} parameters, got {len(op['parameters'])}")
            for i, val in enumerate(op['parameters'], 1):
                fill.SetProperties(i, int(val))

    actual = read_special_fill(shape, geo)
    if actual is None:
        raise RuntimeError("READBACK_FAILED: could not read back special fill from target shape")
    verify_special_fill(actual, op)
    if op_name=='fill.set_texture':
        after_parameters = actual['texture']['parameters']
        if (len(original_parameters) != len(after_parameters)
                or any((a['name'], a['type']) != (b['name'], b['type']) or (i not in requested and a != b)
                       for i, (a, b) in enumerate(zip(original_parameters, after_parameters), 1))):
            raise RuntimeError('PRESERVATION_FAILED: texture setter changed an unrequested parameter')
    return actual
