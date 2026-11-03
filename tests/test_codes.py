"""Tests for machine-readable code geometry (QR, Code128, EAN13, Code39).

Validates Pydantic contracts, quiet zone bounds, physical dimensions,
error correction, capacity bounds, silent-modification rejection,
and independent offline decoding via PIL and zxing-cpp.
"""
from __future__ import annotations

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.codes import CodeSymbol, code_geometry

try:
    import zxingcpp
    from PIL import Image, ImageDraw
    HAS_DECODER = True
except ImportError:
    HAS_DECODER = False


def render_and_decode_rectangles(res: dict, top_x: float, top_y: float):
    """Helper to render black_rectangles onto a white canvas and decode with zxingcpp."""
    if not HAS_DECODER:
        pytest.skip("zxing-cpp or PIL not installed")
    mod_mm = res["module_width_mm"]
    ppm = 10.0 / mod_mm
    img_w = int(round(res["width_mm"] * ppm))
    img_h = int(round(res["height_mm"] * ppm))
    img = Image.new("RGB", (img_w, img_h), "white")
    draw = ImageDraw.Draw(img)
    for rx, ry, rw, rh in res["black_rectangles"]:
        x0 = int(round((rx - top_x) * ppm))
        y0 = int(round((ry - top_y) * ppm))
        x1 = int(round((rx - top_x + rw) * ppm))
        y1 = int(round((ry - top_y + rh) * ppm))
        draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill="black")
    return zxingcpp.read_barcode(img)


def test_code_symbol_defaults_and_validation():
    """Verify default values and strict model validation."""
    sym = CodeSymbol(
        kind="qrcode",
        name="qr_test",
        data="https://example.com",
        x=10.0,
        y=20.0,
    )
    assert sym.op == "shape.create_code"
    assert sym.module_width_mm == 0.35
    assert sym.bar_height_mm == 15.0
    assert sym.quiet_zone_modules == 10
    assert sym.error_correction == "M"
    assert sym.code39_checksum is False
    assert sym.layer == ""

    # Extra fields forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="bad", data="abc", x=0, y=0, extra_prop=123)

    # Empty name forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="", data="abc", x=0, y=0)

    # Empty data forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="ok", data="", x=0, y=0)

    # Module width <= 0 forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="ok", data="abc", x=0, y=0, module_width_mm=0)

    # Bar height <= 0 forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="ok", data="abc", x=0, y=0, bar_height_mm=-1)

    # NaN coordinates forbidden
    with pytest.raises(ValueError):
        CodeSymbol(kind="qrcode", name="ok", data="abc", x=float("nan"), y=0)


def test_quiet_zone_bounds():
    """QR requires >=4 quiet modules; 1D codes require >=10 quiet modules."""
    # QR: <4 fails, >=4 passes
    with pytest.raises(ValueError, match="quiet_zone_modules must be at least 4"):
        CodeSymbol(kind="qrcode", name="qr", data="test", x=0, y=0, quiet_zone_modules=3)

    q4 = CodeSymbol(kind="qrcode", name="qr", data="test", x=0, y=0, quiet_zone_modules=4)
    assert q4.quiet_zone_modules == 4

    # 1D codes: <10 fails, >=10 passes
    for kind, data in [("code128", "TEST"), ("ean13", "123456789012"), ("code39", "TEST")]:
        with pytest.raises(ValueError, match="quiet_zone_modules must be at least 10"):
            CodeSymbol(kind=kind, name="1d", data=data, x=0, y=0, quiet_zone_modules=9)

        sym10 = CodeSymbol(kind=kind, name="1d", data=data, x=0, y=0, quiet_zone_modules=10)
        assert sym10.quiet_zone_modules == 10


def test_normalized_operations_round_trip_without_changing_payload():
    from core.contracts import validate_batch
    for kind, data in [('qrcode', '中 😀'), ('code128', 'ABC-123'),
                       ('ean13', '590123412345'), ('code39', 'PART-9876')]:
        op={'op':'shape.create_code','kind':kind,'name':'code','data':data,'x':0,'y':0}
        normalized=validate_batch([op])
        assert validate_batch(normalized)==normalized
        assert code_geometry(normalized[0])['encoded_data'].startswith(data)
    with pytest.raises(ValueError,match='numeric digits'):
        CodeSymbol(kind='ean13',name='unicode-digits',data='١٢٣٤٥٦٧٨٩٠١٢',x=0,y=0)


def test_ean13_checksum_and_validation():
    """EAN13 validates digit count, calculates 12-digit check digit, and rejects wrong 13th digit."""
    # 12 digits: calculates correct 13th check digit (for 123456789012, check digit is 8)
    res12 = code_geometry({
        "op": "shape.create_code",
        "kind": "ean13",
        "name": "ean12",
        "data": "123456789012",
        "x": 0.0,
        "y": 0.0,
    })
    assert res12["encoded_data"] == "1234567890128"

    # 13 digits with correct check digit: succeeds
    res13 = code_geometry({
        "op": "shape.create_code",
        "kind": "ean13",
        "name": "ean13",
        "data": "1234567890128",
        "x": 0.0,
        "y": 0.0,
    })
    assert res13["encoded_data"] == "1234567890128"

    # 13 digits with WRONG check digit: must be rejected, not silently corrected
    with pytest.raises(ValueError, match="Invalid EAN-13 checksum"):
        code_geometry({
            "op": "shape.create_code",
            "kind": "ean13",
            "name": "ean_wrong",
            "data": "1234567890125",
            "x": 0.0,
            "y": 0.0,
        })

    # Non-digit rejected
    with pytest.raises(ValueError, match="numeric digits"):
        CodeSymbol(kind="ean13", name="ean_alpha", data="12345678901A", x=0, y=0)

    # Invalid length (<12 or >13) rejected
    with pytest.raises(ValueError, match="12 or 13 digits"):
        CodeSymbol(kind="ean13", name="ean_short", data="12345678901", x=0, y=0)
    with pytest.raises(ValueError, match="12 or 13 digits"):
        CodeSymbol(kind="ean13", name="ean_long", data="12345678901234", x=0, y=0)


def test_code39_validation_and_checksum():
    """Code39 rejects lowercase/invalid chars and supports explicit checksum."""
    # Lowercase must be rejected to prevent silent uppercasing transformation
    with pytest.raises(ValueError, match="invalid characters"):
        CodeSymbol(kind="code39", name="c39_lower", data="code39test", x=0, y=0)

    # Unsupported symbols rejected
    with pytest.raises(ValueError, match="invalid characters"):
        CodeSymbol(kind="code39", name="c39_sym", data="TEST?", x=0, y=0)

    # Checksum default False: encoded_data unchanged
    res_no_ck = code_geometry({
        "kind": "code39",
        "name": "c39_nock",
        "data": "CODE-39",
        "x": 0.0,
        "y": 0.0,
        "code39_checksum": False,
    })
    assert res_no_ck["encoded_data"] == "CODE-39"

    # Checksum True: appends checksum character
    res_ck = code_geometry({
        "kind": "code39",
        "name": "c39_ck",
        "data": "CODE-39",
        "x": 0.0,
        "y": 0.0,
        "code39_checksum": True,
    })
    assert len(res_ck["encoded_data"]) == len("CODE-39") + 1
    assert res_ck["encoded_data"].startswith("CODE-39")

    # code39_checksum on other code kinds rejected
    with pytest.raises(ValueError, match="code39_checksum is only supported"):
        CodeSymbol(kind="code128", name="c128", data="TEST", x=0, y=0, code39_checksum=True)


def test_code128_validation():
    """Code128 rejects non-ASCII and oversized inputs."""
    with pytest.raises(ValueError, match="non-ASCII"):
        CodeSymbol(kind="code128", name="c128_nonascii", data="条形码", x=0, y=0)

    with pytest.raises(ValueError, match="exceeds maximum"):
        CodeSymbol(kind="code128", name="c128_toolong", data="A" * 129, x=0, y=0)

    # Valid ASCII
    res = code_geometry({
        "kind": "code128",
        "name": "c128_valid",
        "data": "CorelDRAW-2019-OK!",
        "x": 5.0,
        "y": 10.0,
    })
    assert res["encoded_data"] == "CorelDRAW-2019-OK!"


def test_qr_unicode_payload_and_capacity():
    """QR encodes UTF-8 multi-byte characters and handles capacity bounds without truncation."""
    unicode_data = "三维建模 & CorelDRAW 2019 设计系统 🎯"
    res = code_geometry({
        "kind": "qrcode",
        "name": "qr_unicode",
        "data": unicode_data,
        "x": 10.0,
        "y": 20.0,
        "error_correction": "M",
    })
    assert res["encoded_data"] == unicode_data

    # Capacity failure: payload exceeding version 40 capacity raises capacity error
    with pytest.raises(ValueError, match="capacity exceeded"):
        code_geometry({
            "kind": "qrcode",
            "name": "qr_overflow",
            "data": "Z" * 4000,
            "x": 0.0,
            "y": 0.0,
            "error_correction": "H",
        })

    # error_correction on non-QR rejected
    with pytest.raises(ValueError, match="error_correction is only supported for kind='qrcode'"):
        CodeSymbol(kind="code128", name="bad_ec", data="TEST", x=0, y=0, error_correction="H")


def test_physical_module_size_and_geometry():
    """Verify physical coordinate scaling and non-overlapping rectangles."""
    top_x, top_y = 15.0, 25.0
    mod_w = 0.5
    res = code_geometry({
        "kind": "qrcode",
        "name": "qr_geom",
        "data": "Geometry Check",
        "x": top_x,
        "y": top_y,
        "module_width_mm": mod_w,
        "quiet_zone_modules": 4,
    })

    cols, rows = res["matrix_size"]
    assert cols == rows  # QR is square
    assert res["width_mm"] == round(cols * mod_w, 6)
    assert res["height_mm"] == round(rows * mod_w, 6)

    # All rectangles must be within bounding box and have positive dimensions
    rects = res["black_rectangles"]
    assert len(rects) > 0
    for rx, ry, rw, rh in rects:
        assert rx >= top_x - 1e-9
        assert rx + rw <= top_x + res["width_mm"] + 1e-9
        assert ry >= top_y - 1e-9
        assert ry + rh <= top_y + res["height_mm"] + 1e-9
        assert rh == mod_w  # QR module height remains square
        assert rw >= mod_w  # Run of black modules
        # Run width must be integer multiple of module_width_mm
        multiples = round(rw / mod_w)
        assert abs(rw - multiples * mod_w) < 1e-5

    # Non-overlapping: within the same row, x-intervals must be disjoint
    by_row: dict[float, list[tuple[float, float]]] = {}
    for rx, ry, rw, rh in rects:
        by_row.setdefault(ry, []).append((rx, rx + rw))

    for ry, intervals in by_row.items():
        intervals.sort()
        for i in range(len(intervals) - 1):
            assert intervals[i][1] <= intervals[i + 1][0] + 1e-9

    # 1D barcode: height_mm matches bar_height_mm
    bar_h = 22.5
    res_1d = code_geometry({
        "kind": "code128",
        "name": "c128_geom",
        "data": "BAR-HEIGHT",
        "x": top_x,
        "y": top_y,
        "module_width_mm": mod_w,
        "bar_height_mm": bar_h,
    })
    assert res_1d["height_mm"] == bar_h
    for rx, ry, rw, rh in res_1d["black_rectangles"]:
        assert rh == bar_h
        assert ry == top_y


def test_independent_decode_zxingcpp():
    """Verify independent decoding of all 4 code types using PIL and zxing-cpp."""
    if not HAS_DECODER:
        pytest.skip("zxing-cpp or PIL not installed")

    top_x, top_y = 10.0, 20.0

    # 1. QR Code (ASCII and Unicode)
    for qr_payload in ["Hello CorelDRAW", "CorelDRAW 设计 2019"]:
        res = code_geometry({
            "kind": "qrcode",
            "name": "qr_dec",
            "data": qr_payload,
            "x": top_x,
            "y": top_y,
        })
        decoded = render_and_decode_rectangles(res, top_x, top_y)
        assert decoded is not None, f"Failed to decode QR code for {qr_payload!r}"
        assert decoded.valid is True
        assert decoded.text == qr_payload
        assert decoded.format.name == "QRCode" or "QR" in str(decoded.format)

    # 2. Code 128
    res_128 = code_geometry({
        "kind": "code128",
        "name": "c128_dec",
        "data": "INV-2026-X99",
        "x": top_x,
        "y": top_y,
    })
    dec_128 = render_and_decode_rectangles(res_128, top_x, top_y)
    assert dec_128 is not None
    assert dec_128.valid is True
    assert dec_128.text == "INV-2026-X99"
    assert "128" in str(dec_128.format)

    # 3. EAN-13
    res_ean = code_geometry({
        "kind": "ean13",
        "name": "ean_dec",
        "data": "590123412345",
        "x": top_x,
        "y": top_y,
    })
    dec_ean = render_and_decode_rectangles(res_ean, top_x, top_y)
    assert dec_ean is not None
    assert dec_ean.valid is True
    assert dec_ean.text == "5901234123457"
    assert "EAN" in str(dec_ean.format)

    # 4. Code 39 without checksum
    res_39 = code_geometry({
        "kind": "code39",
        "name": "c39_dec",
        "data": "PART-9876",
        "x": top_x,
        "y": top_y,
        "code39_checksum": False,
    })
    dec_39 = render_and_decode_rectangles(res_39, top_x, top_y)
    assert dec_39 is not None
    assert dec_39.valid is True
    assert dec_39.text == "PART-9876"
    assert "39" in str(dec_39.format)

    # 5. Code 39 with checksum
    res_39_ck = code_geometry({
        "kind": "code39",
        "name": "c39_ck_dec",
        "data": "PART-9876",
        "x": top_x,
        "y": top_y,
        "code39_checksum": True,
    })
    dec_39_ck = render_and_decode_rectangles(res_39_ck, top_x, top_y)
    assert dec_39_ck is not None
    assert dec_39_ck.valid is True
    # zxingcpp decodes the full code including checksum character
    assert dec_39_ck.text == res_39_ck["encoded_data"]


def test_pattern_sha256_and_encoding_source():
    """pattern_sha256 is deterministic and encoding_source contains package version."""
    op = {
        "kind": "qrcode",
        "name": "qr_hash",
        "data": "Deterministic Test",
        "x": 0.0,
        "y": 0.0,
    }
    res1 = code_geometry(op)
    res2 = code_geometry(op)
    assert res1["pattern_sha256"] == res2["pattern_sha256"]
    assert len(res1["pattern_sha256"]) == 64
    assert res1["encoding_source"]["package"] == "qrcode"
    assert len(res1["encoding_source"]["version"]) > 0

    # 1D barcode source
    res_1d = code_geometry({
        "kind": "code128",
        "name": "c128_hash",
        "data": "Deterministic 1D",
        "x": 0.0,
        "y": 0.0,
    })
    assert len(res_1d["pattern_sha256"]) == 64
    assert res_1d["encoding_source"]["package"] == "python-barcode"
    assert len(res_1d["encoding_source"]["version"]) > 0
