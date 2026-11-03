"""Use the fontTools parser for Unicode planes unavailable to GDI's WORD API."""
from io import BytesIO
import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from core.fonts import _font_data_missing
from core.fonts import validate_native_text


def font_data(codepoint=0x1D6FC):
    builder = FontBuilder(1000, isTTF=True)
    names = [".notdef", "A", "mathalpha"]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({0x41: "A", codepoint: "mathalpha", 0x1F642: ".notdef"})
    glyphs = {}
    for name in names:
        pen = TTGlyphPen(None)
        pen.moveTo((50, 0)); pen.lineTo((550, 0)); pen.lineTo((550, 700)); pen.lineTo((50, 700)); pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 50) for name in names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Owned Unicode Fixture", "styleName": "Regular", "uniqueFontIdentifier": "owned-test",
        "fullName": "Owned Unicode Fixture Regular", "psName": "OwnedUnicodeFixture-Regular"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    builder.setupMaxp()
    output = BytesIO()
    builder.save(output)
    return output.getvalue()


def test_full_repertoire_cmap_preserves_python_character_identity():
    assert _font_data_missing(font_data(), "A𝛼地🙂") == ["地", "🙂"]


def test_missing_font_tables_do_not_turn_into_clean_coverage():
    with pytest.raises(RuntimeError, match="GLYPH_CHECK_FAILED"):
        _font_data_missing(b"not a font", "𝛼")


def test_collection_uses_the_exact_selected_native_character_map():
    from fontTools.ttLib import TTFont, TTCollection
    with TTFont(BytesIO(font_data())) as first, TTFont(BytesIO(font_data(0x1D6FD))) as second:
        selected=second.getTableData('cmap')
        collection=TTCollection()
        collection.fonts=[first,second]
        output=BytesIO()
        collection.save(output)
        assert _font_data_missing(output.getvalue(), "𝛼𝛽", cmap_data=selected) == ["𝛼"]
        with pytest.raises(RuntimeError,match="GLYPH_CHECK_FAILED"):
            _font_data_missing(output.getvalue(), "𝛼", cmap_data=b"absent")


@pytest.mark.parametrize('text',['𝛼','𠮷'])
def test_v21_creation_is_rejected_before_the_host_can_corrupt_surrogate_pairs(text):
    with pytest.raises(ValueError,match='HOST_TEXT_UNSUPPORTED'):
        validate_native_text(text,21)


def test_bmp_content_remains_supported_and_malformed_input_is_rejected():
    validate_native_text('地层 K₁ αβγ',21)
    with pytest.raises(ValueError,match='INVALID_UNICODE'):
        validate_native_text('\udefc',21)
