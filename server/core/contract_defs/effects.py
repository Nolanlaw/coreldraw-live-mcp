# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Effect creation, edit and lifecycle models."""
from __future__ import annotations

from typing import Annotated, Literal
from pydantic import Field, model_validator
from core.contract_base import Target


class Contour(Target):
    op: Literal['effect.create_contour']
    direction: Literal['inside','outside'] = 'outside'
    offset_mm: float = Field(gt=0)
    steps: int = Field(default=1,ge=1,le=100)
    fill_rgb: list[Annotated[int,Field(ge=0,le=255)]] = Field(default=[200,50,30],min_length=3,max_length=3)


RGB = Annotated[list[Annotated[int,Field(ge=0,le=255)]],Field(min_length=3,max_length=3)]


class BlendEffect(Target):
    op: Literal['effect.create_blend']
    other_shape_id: str = Field(min_length=1)
    steps: int = Field(default=10,ge=1,le=100)


class LensEffect(Target):
    op: Literal['effect.create_lens']
    mode: Literal['magnify','fish_eye','wireframe','color_limit','color_add','invert','brighten','tinted_grayscale','heat_map','transparency','custom_color_map']
    amount: float = Field(default=50,gt=0,le=100)
    color_rgb: RGB = [200,50,30]
    second_color_rgb: RGB = [30,50,200]


class EnvelopeEffect(Target):
    op: Literal['effect.create_envelope']
    template_id: str = Field(min_length=1)
    mode: Literal['horizontal','original','putty','vertical'] = 'putty'
    keep_lines: bool = False


class ExtrudeEffect(Target):
    op: Literal['effect.create_extrude']
    kind: Literal['small_back','small_front','big_back','big_front','back_parallel','front_parallel'] = 'small_back'
    vanishing_point_x: float
    vanishing_point_y: float
    depth: int = Field(default=20,ge=1,le=99)
    shading: Literal['object','solid','color'] = 'object'
    color_rgb: RGB = [40,110,190]
    shading_color_rgb: RGB = [200,50,30]


class ShadowEffect(Target):
    op: Literal['effect.create_shadow']
    kind: Literal['flat','bottom','top','left','right'] = 'flat'
    opacity: int = Field(default=50,ge=0,le=100)
    feather: int = Field(default=15,ge=0,le=100)
    offset_x_mm: float = 0
    offset_y_mm: float = 0
    color_rgb: RGB = [0,0,0]
    feather_type: Literal['inside','middle','outside','average','gaussian'] = 'gaussian'
    feather_edge: Literal['linear','squared','flat','inverse_squared','mesa','gaussian'] = 'linear'
    perspective_angle_degrees: float = -45
    perspective_stretch: float = Field(default=1,gt=0)
    fade: int = Field(default=1,ge=0,le=100)
    blend_mode: Literal['normal','multiply','screen','overlay','difference','darken','lighten'] = 'normal'


class DistortionOrigin(Target):
    origin_x: float
    origin_y: float


class PushPullEffect(DistortionOrigin):
    op: Literal['effect.create_push_pull']
    amplitude: int = Field(ge=0,le=100)


class ZipperEffect(DistortionOrigin):
    op: Literal['effect.create_zipper']
    amplitude: int = Field(ge=0,le=100)
    frequency: int = Field(ge=0,le=100)
    random: bool = False
    smooth: bool = False
    local: bool = False


class TwisterEffect(DistortionOrigin):
    op: Literal['effect.create_twister']
    angle_degrees: float


class PerspectiveEffect(Target):
    op: Literal['effect.create_perspective']
    horizontal_x: float | None = None
    horizontal_y: float | None = None
    vertical_x: float | None = None
    vertical_y: float | None = None
    point_tolerance_mm: float = Field(default=0.001,gt=0,le=1,
        description='Maximum accepted native vanishing-point readback error. v21 projective coordinates can be quantized; actual coordinates remain visible in inspection')

    @model_validator(mode='after')
    def complete_points(self):
        for axis in ('horizontal','vertical'):
            if (getattr(self,axis+'_x') is None)!=(getattr(self,axis+'_y') is None):
                raise ValueError('A vanishing point needs both x and y coordinates')
        if self.horizontal_x is None and self.vertical_x is None:
            raise ValueError('Perspective requires at least one vanishing point')
        return self


class EffectSelection(Target):
    effect_index: int = Field(default=1,ge=1)


class EffectParameterChange(EffectSelection):
    @model_validator(mode='after')
    def requested_parameter(self):
        if not self.model_dump(exclude_none=True,exclude={
                'op','shape_id','target','effect_index','point_tolerance_mm'}):
            raise ValueError('Effect edit requires a requested parameter')
        return self


class ShadowChange(EffectParameterChange):
    op: Literal['effect.set_shadow']
    kind: Literal['flat','bottom','top','left','right'] | None = None
    opacity: int | None = Field(default=None,ge=0,le=100)
    feather: int | None = Field(default=None,ge=0,le=100)
    offset_x_mm: float | None = None
    offset_y_mm: float | None = None
    color_rgb: RGB | None = None
    feather_type: Literal['inside','middle','outside','average','gaussian'] | None = None
    feather_edge: Literal['linear','squared','flat','inverse_squared','mesa','gaussian'] | None = None
    perspective_angle_degrees: float | None = None
    perspective_stretch: float | None = Field(default=None,gt=0)
    fade: int | None = Field(default=None,ge=0,le=100)
    blend_mode: Literal['normal','multiply','screen','overlay','difference','darken','lighten'] | None = None


class DistortionChange(EffectParameterChange):
    origin_x: float | None = None
    origin_y: float | None = None

    @model_validator(mode='after')
    def complete_origin(self):
        if (self.origin_x is None)!=(self.origin_y is None):
            raise ValueError('A distortion origin needs both x and y coordinates')
        return self


class PushPullChange(DistortionChange):
    op: Literal['effect.set_push_pull']
    amplitude: int | None = Field(default=None,ge=0,le=100)


class ZipperChange(DistortionChange):
    op: Literal['effect.set_zipper']
    amplitude: int | None = Field(default=None,ge=0,le=100)
    frequency: int | None = Field(default=None,ge=0,le=100)
    random: bool | None = None
    smooth: bool | None = None
    local: bool | None = None


class TwisterChange(DistortionChange):
    op: Literal['effect.set_twister']
    angle_degrees: float | None = None


class PerspectiveChange(EffectParameterChange):
    op: Literal['effect.set_perspective']
    horizontal_x: float | None = None
    horizontal_y: float | None = None
    vertical_x: float | None = None
    vertical_y: float | None = None
    use_horizontal: bool | None = None
    use_vertical: bool | None = None
    point_tolerance_mm: float = Field(default=0.001,gt=0,le=1,
        description='Maximum native readback error for active vanishing points, including points reapplied during a projection-mode reset; actual coordinates remain visible')

    @model_validator(mode='after')
    def complete_perspective_edit(self):
        for axis in ('horizontal','vertical'):
            if (getattr(self,axis+'_x') is None)!=(getattr(self,axis+'_y') is None):
                raise ValueError('A vanishing point needs both x and y coordinates')
            if getattr(self,'use_'+axis) is False and getattr(self,axis+'_x') is not None:
                raise ValueError('A disabled vanishing point cannot have requested coordinates')
        if self.use_horizontal is False and self.use_vertical is False:
            raise ValueError('Perspective requires at least one active vanishing point')
        return self


class ContourChange(EffectSelection):
    op: Literal['effect.set_contour']
    direction: Literal['inside','outside'] | None = None
    offset_mm: float | None = Field(default=None,gt=0)
    steps: int | None = Field(default=None,ge=1,le=100)
    fill_rgb: RGB | None = None

    @model_validator(mode='after')
    def nonempty_change(self):
        if not any(getattr(self,k) is not None for k in ('direction','offset_mm','steps','fill_rgb')):
            raise ValueError('Contour edit requires a requested parameter')
        return self


class BlendChange(EffectSelection):
    op: Literal['effect.set_blend_steps']
    steps: int = Field(ge=1,le=100)


class ExtrudeChange(EffectSelection):
    op: Literal['effect.set_extrude_depth']
    depth: int = Field(ge=1,le=99)


class EnvelopeChange(EffectSelection):
    op: Literal['effect.set_envelope_mode']
    mode: Literal['horizontal','original','putty','vertical']


class LensChange(EffectSelection):
    op: Literal['effect.set_lens_amount']
    amount: float = Field(gt=0,le=100)


class EffectLifecycle(EffectSelection):
    op: Literal['effect.remove','effect.separate','effect.bake']
