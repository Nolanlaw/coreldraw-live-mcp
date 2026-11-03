"""Use Windows' installed font engine for glyph coverage, not guessed widths."""
from __future__ import annotations
from contextlib import contextmanager


def utf16_boundaries(content: str) -> list[int]:
    """Map each Python character boundary to a native UTF-16 code-unit offset."""
    result = [0]
    for character in content:
        result.append(result[-1] + (2 if ord(character) > 0xFFFF else 1))
    return result


def validate_native_text(content: str, host_major: int | None):
    try:
        content.encode('utf-16-le')
    except UnicodeEncodeError as exc:
        raise ValueError('INVALID_UNICODE: text contains an unpaired UTF-16 surrogate') from exc
    if host_major==21 and any(ord(c)>0xFFFF for c in content):
        raise ValueError('HOST_TEXT_UNSUPPORTED: CorelDRAW 2019 native text creation/insertion corrupts supplementary Unicode; use supported BMP text or a separately requested vector representation')


@contextmanager
def preserve_text_format(story, changed=()):
    """Keep unrequested character properties across native font/size changes.

    Corel 2019 can clear Bold when assigning a new family. Record the existing
    character runs before the setter and restore only unspecified properties.
    """
    names=[name for name in ('Size','Bold','Italic','RangeKerning','CharAngle',
                            'CharSet','LanguageID') if name not in changed]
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
    if not content:names=[name for name in names if name not in ('CharSet','LanguageID')]
    runs=[]
    if callable(characters) and content:
        boundaries=utf16_boundaries(content)
        for start,end in zip(boundaries,boundaries[1:]):
            values=read(characters(start+1,end-start))
            # A multi-script TextRange.Bold setter can affect only its first
            # script run on v21. Restore individual characters, not a merged
            # range whose aggregate flag can hide differing later characters.
            runs.append([start+1,end-start,values])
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


def _font_data_missing(data: bytes, text: str, *, cmap_data: bytes | None = None) -> list[str]:
    """Inspect the selected face's full Unicode cmap with the upstream parser."""
    from io import BytesIO
    from fontTools.ttLib import TTFont, TTCollection
    try:
        resource=TTCollection(BytesIO(data),lazy=True) if data[:4]==b'ttcf' else TTFont(BytesIO(data),lazy=True)
        with resource:
            if data[:4]==b'ttcf':
                # GetFontData(0) can retain absolute TTC table offsets. Parse
                # the complete collection and select by its actual native cmap,
                # rather than guessing a face from translated family names.
                matches=[face for face in resource.fonts if face.getTableData('cmap')==cmap_data]
                if not matches:raise ValueError('Selected native cmap is absent from the collection')
                native_font=matches[0]
            else:
                native_font=resource
            cmap=native_font.getBestCmap()
            if cmap is None:
                raise ValueError('The selected font has no Unicode character map')
            return sorted({c for c in text if cmap.get(ord(c)) in (None,'.notdef')})
    except Exception as exc:
        raise RuntimeError('GLYPH_CHECK_FAILED: selected font Unicode table could not be read') from exc


@lru_cache(maxsize=512)
def glyph_coverage(font: str, text: str):
    if sys.platform != "win32":
        return {"font": font, "status": "not_verified_off_windows"}
    text = "".join(character for character in text if character not in "\r\n\t")
    supplementary=any(ord(character)>0xFFFF for character in text)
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
    gdi.GetFontData.argtypes = [wintypes.HDC,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD]
    gdi.GetFontData.restype = wintypes.DWORD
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
        if supplementary:
            def font_table(tag):
                size=int(gdi.GetFontData(dc,tag,0,None,0))
                if size in (0,0xFFFFFFFF):return None
                data=ctypes.create_string_buffer(size)
                if int(gdi.GetFontData(dc,tag,0,data,size))!=size:
                    raise RuntimeError('GLYPH_CHECK_FAILED: Windows returned incomplete selected-font data')
                return data.raw
            data=font_table(0x66637474)  # documented 'ttcf' complete collection
            cmap_data=font_table(0x70616D63) if data is not None else None
            if data is None:data=font_table(0)
            if data is None:raise RuntimeError('GLYPH_CHECK_FAILED: Windows could not read the selected TrueType face')
            missing=_font_data_missing(data,text,cmap_data=cmap_data)
        else:
            indices = (wintypes.WORD * max(1, len(text)))()
            if text and gdi.GetGlyphIndicesW(dc, text, len(text), indices, 1) == 0xFFFFFFFF:
                raise RuntimeError("Windows glyph coverage call failed")
            missing = sorted({character for character, index in zip(text, indices) if index == 0xFFFF})
        return {"requested_font": font, "resolved_font": face.value, "checked_characters": len(text),
                "missing_glyphs": missing, "requires_native_preview": bool(missing) or supplementary,
                "coverage_method":'Windows selected face / fontTools Unicode cmap' if supplementary else 'Windows GDI glyph indices',
                "warning": ("Requested font lacks these glyphs; Corel may render them with font fallback. Inspect the exported preview." if missing else
                            "Supplementary Unicode cmap coverage is verified; inspect Corel native shaping and the exported preview." if supplementary else None),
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
        boundaries=utf16_boundaries(text)
        report["fallback_ranges"] = [
            {"start": boundaries[index] + 1, "count": boundaries[index+1]-boundaries[index],
             "font": fallback, "text": character}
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
