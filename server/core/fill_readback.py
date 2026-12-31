"""Native parameter indexing and reads."""
from __future__ import annotations

import math
from core.style_values import resolved_native_style
from typing import Any


def _read_hatch(shape: Any, fill: Any, factor: float) -> dict[str, Any]:
    hatch = fill.Hatch
    patterns = []
    patterns_owner = hatch.Patterns
    count = int(patterns_owner.Count)
    for i in range(1, count + 1):
        p = patterns_owner.Item(i)
        angle = round(float(p.Angle), 5)
        spacing = round(float(p.Spacing) * factor, 5)
        shift = round(float(p.Shift) * factor, 5)
        origin_x = round(float(p.OriginX) * factor, 5)
        origin_y = round(float(p.OriginY) * factor, 5)
        width = round(float(p.Outline.Width) * factor, 5)
        color = p.Outline.Color
        rgb = (int(color.RGBRed), int(color.RGBGreen), int(color.RGBBlue))
        dash_pattern: list[int] = []
        outline=p.Outline
        style=outline.Style
        for j in range(1,int(style.DashCount)+1):
            dash_pattern.extend((int(style.DashLength(j)),int(style.GapLength(j))))
        patterns.append({
            'angle_degrees': angle,
            'spacing_mm': spacing,
            'shift_mm': shift,
            'origin_x_mm': origin_x,
            'origin_y_mm': origin_y,
            'width_mm': width,
            'rgb': rgb,
            'dash_pattern': dash_pattern,
        })

    has_bg = bool(hatch.HasBackground)
    bg_rgb = None
    if has_bg:
        bg_rgb = (int(hatch.BackColor.RGBRed), int(hatch.BackColor.RGBGreen), int(hatch.BackColor.RGBBlue))

    fill_style = resolved_native_style(shape.Style.GetProperty('fill'))

    return {
        'patterns': patterns,
        'background_rgb': bg_rgb,
        'fill_scale_x': round(float(hatch.FillScaleX), 5),
        'fill_scale_y': round(float(hatch.FillScaleY), 5),
        'line_scale': round(float(hatch.GetLineScale()), 5),
        'rotation_degrees': round(float(hatch.RotationAngle), 5),
        'skew_degrees': round(float(hatch.SkewAngle), 5),
        'transform_with_shape': bool(hatch.TransformWithShape),
        'scale_lines_with_shape': bool(hatch.ScaleLinesWithShape),
        'use_world_coordinates': bool(hatch.UseWorldCoordinates),
        'fill_style': fill_style,
    }


def _parameter_type(request):
    values = request if isinstance(request, dict) else request.model_dump()
    return next(i for i, key in enumerate(('number', 'rgb', 'hsb', 'cmyk')) if values.get(key) is not None)


def _parameter_index(rows, request):
    values = request if isinstance(request, dict) else request.model_dump()
    kind, index = _parameter_type(values), values.get('index')
    matches = [i for i, row in enumerate(rows, 1)
               if row['name'] == values['name'] and row['type'] == kind and (index is None or index == i)]
    if len(matches) != 1:
        raise ValueError(f"Texture parameter {values['name']!r} missing, ambiguous or wrong native type")
    return matches[0]


def _texture_parameters(texture):
    properties_owner = texture.Properties  # HOLD ALIVE!
    count = int(properties_owner.Count)
    parameters = []
    for i in range(1, count + 1):
        prop = properties_owner.Item(i)
        p_name = str(prop.Name)
        p_type = int(prop.Type)
        p_val = prop.Value
        row: dict[str, Any] = {'name': p_name, 'type': p_type}
        if p_type == 0:
            if isinstance(p_val,bool) or not isinstance(p_val,(int,float)):
                raise RuntimeError('READBACK_FAILED: native texture numeric value is not numeric')
            if not math.isfinite(p_val):raise RuntimeError('READBACK_FAILED: native texture numeric value is not finite')
            row['number'] = p_val
        elif p_type == 1:
            row['rgb'] = (int(p_val.RGBRed), int(p_val.RGBGreen), int(p_val.RGBBlue))
            row['serialized'] = str(p_val.ToString())
        elif p_type == 2:
            row['hsb'] = (int(p_val.HSBHue), int(p_val.HSBSaturation), int(p_val.HSBBrightness))
            row['serialized'] = str(p_val.ToString())
        elif p_type == 3:
            row['cmyk'] = (int(p_val.CMYKCyan), int(p_val.CMYKMagenta), int(p_val.CMYKYellow), int(p_val.CMYKBlack))
            row['serialized'] = str(p_val.ToString())
        else:raise RuntimeError('READBACK_FAILED: unsupported native texture property type '+str(p_type))
        parameters.append(row)
    return parameters


def _read_texture(shape: Any, fill: Any, geo: Any, factor: float) -> dict[str, Any]:
    texture=fill.Texture
    orig_x,orig_y=geo.public_point(float(texture.OriginX),float(texture.OriginY))
    parameters=_texture_parameters(texture)
    fill_style=resolved_native_style(shape.Style.GetProperty('fill'))
    offset_type=int(texture.TileOffsetType)
    if offset_type not in {0,1}:raise RuntimeError('READBACK_FAILED: unknown native texture tile offset type')

    return {
        'library_name': str(texture.LibraryName),
        'texture_name': str(texture.TextureName),
        'style_name': str(texture.StyleName),
        'parameters': parameters,
        'tile_width_mm': round(float(texture.TileWidth) * factor, 5),
        'tile_height_mm': round(float(texture.TileHeight) * factor, 5),
        'origin_x_mm': round(orig_x, 5),
        'origin_y_mm': round(orig_y, 5),
        'rotation_degrees': round(float(texture.RotationAngle), 5),
        'skew_degrees': round(float(texture.SkewAngle), 5),
        'mirror_x': bool(texture.MirrorFillX),
        'mirror_y': bool(texture.MirrorFillY),
        'transform_with_shape': bool(texture.TransformWithShape),
        'resolution_dpi': int(texture.Resolution),
        'tile_offset_percent': int(texture.TileOffset),
        'tile_offset_type': 'columns' if offset_type == 1 else 'rows',
        'rgb_parameter_quantization':'integer_percentage_channels',
        'fill_style': fill_style,
    }


def _read_postscript(shape: Any, fill: Any) -> dict[str, Any]:
    ps = fill.PostScript
    fill_style = resolved_native_style(shape.Style.GetProperty('fill'))
    num_params=int(fill_style['numParams'])
    if num_params<0:raise RuntimeError('READBACK_FAILED: invalid native PostScript parameter count')
    user_function=str(fill_style['userFunction'])

    parameters: list[int] = []
    for i in range(1, num_params + 1):
        parameters.append(int(ps.Properties(i)))

    return {
        'preset_index': int(ps.Index),
        'preset_name': str(ps.Name),
        'parameters': parameters,
        'num_params': num_params,
        'user_function': user_function,
        'fill_style': fill_style,
    }


def read_special_fill(shape: Any, geo: Any) -> dict[str, Any] | None:
    try:
        fill = shape.Fill
        fill_type = int(fill.Type)
    except AttributeError:
        if hasattr(shape, '_oleobj_'):
            raise
        return None

    factor = float(getattr(geo, 'factor', 1.0))

    if fill_type == 10:  # cdrHatchFill
        return {'hatch': _read_hatch(shape, fill, factor)}
    elif fill_type == 8:  # cdrTextureFill
        return {'texture': _read_texture(shape, fill, geo, factor)}
    elif fill_type == 3:  # cdrPostScriptFill
        return {'postscript': _read_postscript(shape, fill)}
    return None
