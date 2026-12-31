# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""PDF option model."""
from __future__ import annotations

from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Model


class PDFOptions(Model):
    bleed_mm: float = Field(default=0,ge=0)
    crop_marks: bool = False
    multi_page: bool = False
    pdfx_version: Literal['','PDFX1a','PDFX3','PDFX4'] = ''
    color_profile: Literal['','composite','separation'] = ''
    color_mode: Literal['native','rgb','cmyk','grayscale'] = 'native'
    text_as_curves: bool = False
    embed_fonts: bool = True
    complex_fills_as_bitmaps: bool | None = Field(default=None,description='Render complex fills for PDF appearance compatibility; native CDR fills stay editable. Omitted preserves the current PDF setting')

    @model_validator(mode="after")
    def compatible_pdfx_options(self):
        if self.pdfx_version == "PDFX1a" and (self.color_mode == "rgb" or not self.embed_fonts):
            raise ValueError("PDFX1a requires embedded fonts and does not support RGB output")
        return self
