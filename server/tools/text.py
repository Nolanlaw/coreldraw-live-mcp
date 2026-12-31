"""Public text tools and native text editor compatibility exports."""

import sys
import types

import core.text_edits as _text_edits
import tools.text_lookup as _text_lookup
import tools.text_content as _text_content
import tools.text_frames as _text_frames

from core.connection import get_connection
from core.models import ToolResult
from core.text_edits import (
    _get_text_content, _set_text_content, _set_text_font, _set_text_size, _set_text_bold,
)
from tools.text_lookup import (
    _find_text_shape, _CDR_TEXT_SHAPE, _CDR_PARAGRAPH_TEXT, _CDR_MILLIMETER, _ALIGNMENT_MAP,
)
from tools.text_content import (
    _apply_default_text_style, set_text_content, set_text_style, fit_text_to_frame, check_text_overflow,
)
from tools.text_frames import (
    convert_text_to_curves, create_text_frame, create_artistic_text, set_text_alignment,
    set_text_font_and_size,
)

_PARTS = (
    _text_edits, _text_lookup, _text_content, _text_frames,
)


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
