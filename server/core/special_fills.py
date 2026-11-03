"""Native v21 special fills: Hatch, Texture, and PostScript.

This module provides typed Pydantic models, operation definitions, native
application, parameter readback, and strict verification for CorelDRAW v21
special fill types.
"""
from __future__ import annotations

import math
from typing import Annotated, Any, Literal
from pydantic import Field, StrictInt, model_validator

from core.appearance import resolved_native_style
from core.contract_base import Model, Target

RGB = tuple[
    Annotated[int, Field(ge=0, le=255)],
    Annotated[int, Field(ge=0, le=255)],
    Annotated[int, Field(ge=0, le=255)],
]

SPECIAL_FILL_OPS = {
    'fill.set_hatch',
    'fill.set_texture',
    'fill.set_postscript',
}


def quantize_texture_rgb_channel(c: int) -> int:
    """Canonical 8-bit RGB channel quantization for texture parameters.

    CorelDRAW texture parameters store integer percentages:
    p = (100 * c + 127) // 255
    q = (255 * p + 50) // 100
    """
    p = (100 * c + 127) // 255
    return (255 * p + 50) // 100


def quantize_texture_rgb(rgb: tuple[int, int, int] | list[int]) -> tuple[int, int, int]:
    return (
        quantize_texture_rgb_channel(rgb[0]),
        quantize_texture_rgb_channel(rgb[1]),
        quantize_texture_rgb_channel(rgb[2]),
    )


class HatchLine(Model):
    angle_degrees: float
    spacing_mm: float = Field(gt=0)
    shift_mm: float = 0.0
    origin_x_mm: float = Field(default=0.0,description='Native hatch pattern offset in mm, not a page position')
    origin_y_mm: float = Field(default=0.0,description='Native hatch pattern offset in mm; positive Y follows native hatch coordinates')
    width_mm: float = Field(default=0.1, gt=0)
    rgb: RGB = (0, 0, 0)
    dash_pattern: list[StrictInt] = Field(default_factory=list,max_length=64)

    @model_validator(mode='after')
    def validate_dash_pattern(self):
        if len(self.dash_pattern) % 2 != 0:
            raise ValueError("dash_pattern must contain an even number of values (dash/gap pairs)")
        for val in self.dash_pattern:
            if val <= 0:
                raise ValueError("dash_pattern values must be positive integers")
        return self


class HatchFill(Target):
    op: Literal['fill.set_hatch'] = 'fill.set_hatch'
    patterns: list[HatchLine] = Field(min_length=1, max_length=64)
    background_rgb: RGB | None = None
    fill_scale_x: float = Field(default=1.0, gt=0)
    fill_scale_y: float = Field(default=1.0, gt=0)
    line_scale: float = Field(default=1.0, gt=0)
    rotation_degrees: float = 0.0
    skew_degrees: float = Field(default=0,gt=-89,lt=89)
    transform_with_shape: bool = True
    scale_lines_with_shape: bool = True
    use_world_coordinates: bool = False


class TextureParameter(Model):
    name: str = Field(min_length=1)
    number: StrictInt | None = None
    rgb: RGB | None = None
    cmyk: tuple[
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
    ] | None = None
    hsb: tuple[
        Annotated[int, Field(ge=0, le=360)],
        Annotated[int, Field(ge=0, le=100)],
        Annotated[int, Field(ge=0, le=100)],
    ] | None = None

    @model_validator(mode='after')
    def exactly_one_value(self):
        if self.number is not None and (not isinstance(self.number, int) or isinstance(self.number, bool)):
            raise ValueError("Texture parameter number must be an integer")
        provided = [k for k in ('number', 'rgb', 'cmyk', 'hsb') if getattr(self, k) is not None]
        if len(provided) != 1:
            raise ValueError(f"TextureParameter requires exactly one value among (number, rgb, cmyk, hsb), got {provided}")
        return self


class TextureFill(Target):
    op: Literal['fill.set_texture'] = 'fill.set_texture'
    library_name: str = Field(min_length=1)
    texture_name: str = Field(min_length=1)
    parameters: list[TextureParameter] = Field(default_factory=list)
    tile_width_mm: float = Field(default=5.0, gt=0)
    tile_height_mm: float = Field(default=5.0, gt=0)
    origin_x_mm: float = 0.0
    origin_y_mm: float = 0.0
    rotation_degrees: float = 0.0
    skew_degrees: float = Field(default=0.0, gt=-89, lt=89)
    mirror_x: bool = False
    mirror_y: bool = False
    transform_with_shape: bool = True
    resolution_dpi: int = Field(default=300, gt=0)
    tile_offset_percent: int = Field(default=0, ge=0, le=100)
    tile_offset_type: Literal['rows', 'columns'] = 'rows'

    @model_validator(mode='after')
    def check_parameters(self):
        names = [p.name for p in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate parameter names are rejected")
        return self


class PostScriptFill(Target):
    op: Literal['fill.set_postscript'] = 'fill.set_postscript'
    preset_index: int = Field(ge=1)
    parameters: list[StrictInt] | None = None

    @model_validator(mode='after')
    def check_parameters(self):
        if self.parameters is not None:
            for p in self.parameters:
                if not isinstance(p, int) or isinstance(p, bool) or not (-2147483648 <= p <= 2147483647):
                    raise ValueError("PostScript parameters must be signed 32-bit integers")
        return self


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


def apply_special_fill(shape: Any, op: dict[str, Any], app: Any, geo: Any) -> dict[str, Any]:
    op=preflight_special_fill(shape, op)
    op_name = op['op']
    factor = float(getattr(geo, 'factor', 1.0))

    if op_name == 'fill.set_hatch':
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

    elif op_name == 'fill.set_texture':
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
        positions={p['name']:i for i,p in enumerate(original_parameters,1)}
        for param in op.get('parameters', []):
            p_name = param['name'] if isinstance(param, dict) else param.name
            if p_name not in positions:
                raise ValueError(f"Texture parameter '{p_name}' not found in texture properties")
            prop=properties_owner.Item(positions[p_name])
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
        requested={p['name'] for p in op['parameters']}
        after_parameters=actual['texture']['parameters']
        if ([(p['name'],p['type']) for p in original_parameters]!=[(p['name'],p['type']) for p in after_parameters]
            or [p for p in original_parameters if p['name'] not in requested]!=[p for p in after_parameters if p['name'] not in requested]):
            raise RuntimeError('PRESERVATION_FAILED: texture setter changed an unrequested parameter')
    return actual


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

    actual_params = {p['name']: p for p in actual.get('parameters', [])}
    for p_op in op.get('parameters', []):
        p_name = p_op['name'] if isinstance(p_op, dict) else p_op.name
        if p_name not in actual_params:
            raise RuntimeError(f"READBACK_FAILED: texture parameter '{p_name}' missing from readback")
        act_p = actual_params[p_name]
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
