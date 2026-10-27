"""Use Windows' installed font engine for glyph coverage, not guessed widths."""
from __future__ import annotations
from contextlib import contextmanager


@contextmanager
def preserve_text_format(story, changed=()):
    """Keep unrequested size/bold/italic runs across native font changes.

    Corel 2019 can clear Bold when assigning a new family. Record the existing
    character runs before the setter and restore only unspecified properties.
    """
    names=[name for name in ('Size','Bold','Italic') if name not in changed]
    def read(span):
        result={}
        for name in names:
            try:
                value=getattr(span,name)
            except Exception:
                continue
            if isinstance(value,(int,float,bool)):
                result[name]=value
        return result
    characters=getattr(story,'Characters',None)
    content=str(getattr(story,'Text',''))
    runs=[]
    if callable(characters) and content:
        for index in range(1,len(content)+1):
            values=read(characters(index,1))
            # A multi-script TextRange.Bold setter can affect only its first
            # script run on v21. Restore individual characters, not a merged
            # range whose aggregate flag can hide differing later characters.
            runs.append([index,1,values])
    else:
        runs.append([None,None,read(story)])
    try:
        yield
    finally:
        for start,count,values in runs:
            span=characters(start,count) if start is not None else story
            for name,value in values.items():
                if getattr(span,name)!=value:
                    setattr(span,name,value)
                actual=getattr(span,name)
                if abs(float(actual)-float(value))>0.001:
                    raise RuntimeError(f'TEXT_FORMAT_PRESERVATION_FAILED: {name}: {value} -> {actual}')

import ctypes
import sys
from ctypes import wintypes
from functools import lru_cache


@lru_cache(maxsize=512)
def glyph_coverage(font: str, text: str):
    if sys.platform != "win32":
        return {"font": font, "status": "not_verified_off_windows"}
    text = "".join(character for character in text if character not in "\r\n\t")
    if any(ord(character) > 0xFFFF for character in text):
        raise ValueError("GLYPH_CHECK_UNSUPPORTED: supplementary Unicode needs a shaping-aware font check")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
    gdi.CreateFontW.restype = wintypes.HFONT
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi.SelectObject.restype = wintypes.HGDIOBJ
    gdi.GetTextFaceW.argtypes = [wintypes.HDC, ctypes.c_int, wintypes.LPWSTR]
    gdi.GetTextFaceW.restype = ctypes.c_int
    gdi.GetGlyphIndicesW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.WORD), wintypes.DWORD]
    gdi.GetGlyphIndicesW.restype = wintypes.DWORD
    gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi.DeleteDC.argtypes = [wintypes.HDC]
    dc = gdi.CreateCompatibleDC(None)
    handle = gdi.CreateFontW(-16, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, font)
    if not dc or not handle:
        raise RuntimeError("Windows font measurement resource creation failed")
    previous = gdi.SelectObject(dc, handle)
    try:
        face = ctypes.create_unicode_buffer(256)
        if not gdi.GetTextFaceW(dc, 256, face):
            raise RuntimeError("Windows could not resolve the requested font")
        indices = (wintypes.WORD * max(1, len(text)))()
        if text and gdi.GetGlyphIndicesW(dc, text, len(text), indices, 1) == 0xFFFFFFFF:
            raise RuntimeError("Windows glyph coverage call failed")
        missing = sorted({character for character, index in zip(text, indices) if index == 0xFFFF})
        return {"requested_font": font, "resolved_font": face.value, "checked_characters": len(text),
                "missing_glyphs": missing, "requires_native_preview": bool(missing),
                "warning": "Requested font lacks these glyphs; Corel may render them with font fallback. Inspect the exported preview." if missing else None,
                "measurement": "Corel object bounds after creation; Windows GDI coverage before creation"}
    finally:
        gdi.SelectObject(dc, previous)
        gdi.DeleteObject(handle)
        gdi.DeleteDC(dc)


def font_plan(font: str, text: str, fallback: str | None = None):
    """Choose only explicit fallback ranges, using installed glyph coverage."""
    report = dict(glyph_coverage(font, text))
    missing = report.get("missing_glyphs", [])
    report["fallback_ranges"] = []
    if fallback and missing:
        coverage = glyph_coverage(fallback, "".join(missing))
        if coverage.get("missing_glyphs"):
            raise ValueError(f"FONT_FALLBACK_MISSING_GLYPHS: {fallback}: {coverage['missing_glyphs']}")
        report["fallback_coverage"] = coverage
        report["fallback_ranges"] = [
            {"start": index + 1, "count": 1, "font": fallback, "text": character}
            for index, character in enumerate(text) if character in missing]
        report["warning"] = "Explicit fallback ranges will be applied and read back; inspect the native preview."
    return report


def apply_font_plan(text, report):
    for item in report.get("fallback_ranges", []):
        span = text.Story.Characters(item["start"], item["count"])
        # v21 can reset the style of neighbouring characters in the same word.
        # Preserve the complete story's format while changing this font range.
        with preserve_text_format(text.Story):
            span.Font = item["font"]
        actual = str(span.Font)
        expected = {item["font"].casefold(), report["fallback_coverage"]["resolved_font"].casefold()}
        if actual.casefold() not in expected:
            raise RuntimeError(f"FONT_FALLBACK_READBACK_FAILED: {actual!r} for {item['text']!r}")
