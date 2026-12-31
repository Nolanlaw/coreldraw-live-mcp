"""Style constants, overflow, resolution and reference reader."""
from __future__ import annotations

import json


FONT_LINES={'none':0,'single':1,'double':5}  # cdrFontLine in installed v21 TLB
ALIGNMENTS={'left':1,'right':2,'center':3,'justify':4,'force_justify':5}
GRADIENTS={'linear':1,'radial':2,'conical':3,'square':4}
BLENDS={'normal':0,'multiply':9,'screen':28,'overlay':29,'difference':24,'darken':12,'lighten':11}
TEXT_FIELDS={'italic':'Italic','character_spacing':'CharSpacing','word_spacing':'WordSpacing','line_spacing':'LineSpacing',
             'horizontal_shift':'HorizShift','vertical_shift':'VertShift'}

PARAGRAPH_FIELDS=('Alignment','FirstLineIndent','LeftIndent','RightIndent',
    'WordSpacing','MinWordSpacing','MaxWordSpacing','MaxCharSpacing',
    'LineSpacing','LineSpacingType','ParaSpacingBefore','ParaSpacingAfter',
    'AutoHyphenate','HyphenHotZone','HyphenMinCharsAfter','HyphenMinCharsBefore',
    'HyphenMinWordLength','HyphenateAllCapWords','HyphenateCapitals','Effect',
    'BulletFont','BulletSize','BulletSymbol','BulletBaselineShift',
    'BulletHorizontalPosition','BulletHangingIndent','DropCapDistanceFromText',
    'DropCapHangingIndent','DropCapLinesDropped')
PARAGRAPH_DISTANCES=('FirstLineIndent','LeftIndent','RightIndent','HyphenHotZone',
                     'BulletHorizontalPosition','DropCapDistanceFromText')



TEXT_RUN_FIELDS = (
    "Start", "Length", "Text", "Font", "Size", "Bold", "Italic", "Underline",
    "Strikethru", "Position", "HorizShift", "VertShift", "CharSpacing",
)
TEXT_ROUTING_FIELDS = ("CharSet", "LanguageID", "RangeKerning", "CharAngle")


def read_text_overflow(shape):
    """Artistic text has no frame. An unreadable frame has unknown overflow."""
    try:
        kind = shape.Text.Type
    except Exception:
        kind = None
    # In v21, artistic and fitted artistic text raise on Text.Overflow.
    if isinstance(kind, int) and not isinstance(kind, bool) and kind in (0, 2):
        return False
    try:
        value = shape.Text.Overflow
    except Exception:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1, -1):
        return bool(value)
    return None


def resolved_native_style(style):
    """Read inherited and local values, including nested paint and OpenType styles."""
    if hasattr(style, "_oleobj_"):
        from core.connection import get_connection
        from core.native_style_reader import read_native_style

        value = read_native_style(style, get_connection())
        if value is not None:
            return value
    return _resolved_native_style_reference(style)


def _resolved_native_style_reference(style):
    result = {}
    for name in style.GetAllPropertyNames():
        value = json.loads(str(style.GetPropertyAsString(name)))
        if isinstance(value, dict):
            # Serialized nested objects contain only local overrides.
            value = _resolved_native_style_reference(style.GetProperty(name))
        result[name] = value
    return result
