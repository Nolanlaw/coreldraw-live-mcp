"""Tests for image vectorization and OCR analysis backend."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import sys
from unittest.mock import MagicMock

from PIL import Image, ImageDraw
import pytest
np=pytest.importorskip('numpy')
pytest.importorskip('rasterio')

# Ensure server and isolated deps are accessible
SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
for p in (SERVER_DIR,):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from core.contract_base import Subpath
from core.image_reconstruction import analyze_image, _signed_area, _polygon_iou


def test_ocr_contract_rejects_dropped_rows_nonfinite_quads_and_unknown_scores():
    from types import SimpleNamespace as S
    from core.image_reconstruction import _run_single_ocr
    quad=[[0,0],[10,0],[10,5],[0,5]]
    output=S(boxes=[quad],txts=['A'],scores=[float('inf')])
    row=_run_single_ocr(lambda _:output,True,None,1)[0]
    assert row['confidence'] is None and row['is_low_confidence']
    output.scores=[]
    with pytest.raises(RuntimeError,match='counts differ'):_run_single_ocr(lambda _:output,True,None,1)
    output.scores=[.9];output.boxes=[[[float('nan'),0],*quad[1:]]]
    with pytest.raises(RuntimeError,match='nonfinite'):_run_single_ocr(lambda _:output,True,None,1)


def test_region_limit_stops_extraction_with_one_lookahead(tmp_path,monkeypatch):
    import rasterio.features
    source=_create_synthetic_test_image(tmp_path/'bounded.png')
    original=rasterio.features.shapes;observed=[]
    def counted(*args,**kwargs):
        for feature in original(*args,**kwargs):observed.append(True);yield feature
    monkeypatch.setattr(rasterio.features,'shapes',counted)
    out=analyze_image(source,max_regions=2)
    assert len(observed)==3 and out['returned_regions_count']==2
    assert out['is_truncated'] and not out['region_count_complete']


def _create_synthetic_test_image(target_path: Path) -> Path:
    """Generate synthetic image with donut, island, 1-pixel stroke, and partial alpha."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (32, 32), (240, 240, 240, 255))

    # 1. Donut: red ring with transparent/white hole
    for y in range(4, 16):
        for x in range(4, 16):
            img.putpixel((x, y), (220, 30, 30, 255))
    for y in range(8, 12):
        for x in range(8, 12):
            img.putpixel((x, y), (240, 240, 240, 255))

    # 2. Island: isolated blue block
    for y in range(20, 28):
        for x in range(4, 12):
            img.putpixel((x, y), (30, 60, 210, 255))

    # 3. 1-pixel stroke: green line
    for y in range(4, 28):
        img.putpixel((18, y), (40, 180, 40, 255))

    # 4. Partial alpha pixels: semi-transparent amber
    for y in range(20, 26):
        for x in range(22, 28):
            img.putpixel((x, y), (230, 140, 20, 128))

    # 5. Fully transparent pixel:
    img.putpixel((30, 30), (0, 0, 0, 0))

    img.save(target_path)
    return target_path


def test_synthetic_exact_reconstruction_and_rasterize_roundtrip(tmp_path: Path):
    """Verify pixel-perfect roundtrip rasterization of all features including donut and 1px stroke."""
    import rasterio.features

    img_path = _create_synthetic_test_image(tmp_path / "synthetic_feature_test.png")
    orig_bytes = img_path.read_bytes()
    orig_sha = hashlib.sha256(orig_bytes).hexdigest()

    result = analyze_image(
        source_path=img_path,
        page_width_mm=160.0,
        palette_colors=None,  # exact RGBA palette
        include_regions=True,
        engine="none",
    )

    # Integrity & metadata checks
    assert result["source"]["unchanged"] is True
    assert result["source"]["sha256"] == orig_sha
    assert img_path.read_bytes() == orig_bytes
    assert result["coordinates"]["page_width_mm"] == 160.0
    assert result["coordinates"]["scale_mm_per_pixel"] == 160.0 / 32.0
    assert result["is_truncated"] is False

    # Verify rasterization matches source pixels 100%
    source_np = np.array(Image.open(img_path).convert("RGBA"))
    palette = [tuple(c) for c in result["palette"]]
    regions = result["regions"]
    assert len(regions) > 0

    # Reconstruct label raster from region polygons
    shapes = []
    for r in regions:
        poly_geom = {
            "type": "Polygon",
            "coordinates": [r["polygon_pixels"]["exterior"]] + r["polygon_pixels"]["holes"],
        }
        shapes.append((poly_geom, r["color_index"]))

    recon_labels = rasterio.features.rasterize(shapes, out_shape=(32, 32), dtype=np.int32)
    palette_arr = np.array(palette, dtype=np.uint8)
    recon_rgba = palette_arr[recon_labels]

    # Exact pixel match assertion across all 32x32 = 1024 pixels
    diff_count = np.count_nonzero(source_np != recon_rgba)
    assert diff_count == 0, f"Expected exact pixel reconstruction, got {diff_count} mismatched values"

    # Verify donut has genuine hole in its polygon definition
    donut_regions = [r for r in regions if len(r["polygon_pixels"]["holes"]) > 0]
    assert len(donut_regions) >= 1, "Expected at least one region with holes (the donut)"
    donut = donut_regions[0]
    assert len(donut["subpaths"]) == 2, "Donut should have exterior and interior subpaths"

    # Verify Subpath contract compliance
    for r in regions:
        for sp_dict in r["subpaths"]:
            sp_model = Subpath(**sp_dict)
            assert sp_model.closed is True
            assert len(sp_model.segments) >= 1


def test_unicode_chinese_path_handling(tmp_path: Path):
    """Verify Windows Unicode path handling with Chinese characters."""
    chinese_dir = tmp_path / "地质构造_图幅测试"
    chinese_path = chinese_dir / "地层剖面图_测试样本.png"
    _create_synthetic_test_image(chinese_path)

    result = analyze_image(
        source_path=chinese_path,
        page_width_mm=210.0,
        palette_colors=None,
        include_regions=True,
        engine="none",
    )
    assert result["source"]["unchanged"] is True
    assert result["source"]["oriented_dimensions"]["width"] == 32
    assert result["source"]["oriented_dimensions"]["height"] == 32
    assert len(result["regions"]) > 0


def test_max_regions_truncation(tmp_path: Path):
    """Verify explicit region truncation when region count exceeds max_regions."""
    img_path = _create_synthetic_test_image(tmp_path / "truncation_test.png")
    result = analyze_image(
        source_path=img_path,
        page_width_mm=100.0,
        palette_colors=None,
        include_regions=True,
        max_regions=3,
    )
    assert result["is_truncated"] is True
    assert result["returned_regions_count"] == 3
    assert result["total_regions_found"] > 3
    assert result['region_count_complete'] is False
    assert result['total_regions_found']==4


def test_text_exclusions_masking(tmp_path: Path):
    """Verify approved text exclusion quads prevent vector extraction in masked pixels."""
    img_path = _create_synthetic_test_image(tmp_path / "text_exclusion_test.png")
    # Exclude the island region: (x: 4..12, y: 20..28)
    exclusion_quad = [[4, 20], [12, 20], [12, 28], [4, 28]]

    res_unmasked = analyze_image(img_path, include_regions=True)
    res_masked = analyze_image(img_path, text_exclusions=[exclusion_quad], include_regions=True)

    assert res_masked["returned_regions_count"] < res_unmasked["returned_regions_count"]
    assert any("Excluded 1 approved text exclusion" in lim for lim in res_masked["limitations"])


def test_simplification_limitation_recorded(tmp_path: Path):
    """Verify geometric simplification tolerance is applied and noted in limitations."""
    img_path = _create_synthetic_test_image(tmp_path / "simplification_test.png")
    result = analyze_image(
        source_path=img_path,
        page_width_mm=100.0,
        simplify_mm=2.5,
        include_regions=True,
    )
    assert any("Polygon rings simplified" in lim for lim in result["limitations"])


def test_ocr_missing_confidence_contract(tmp_path: Path, monkeypatch):
    """Verify missing OCR confidence remains null and is never fabricated as 1.0."""
    img_path = _create_synthetic_test_image(tmp_path / "ocr_null_conf_test.png")

    # Mock OCR engine returning a detected quad with None score
    mock_engine = MagicMock()
    # Returns boxes, txts, scores
    MockOutput = MagicMock()
    MockOutput.boxes = [[[10, 10], [50, 10], [50, 20], [10, 20]]]
    MockOutput.txts = ["Fault F1"]
    MockOutput.scores = [None]  # Missing confidence!
    mock_engine.return_value = MockOutput

    monkeypatch.setattr(
        "core.image_reconstruction._build_ocr_engine",
        lambda name, paths: ("rapidocr-v6", mock_engine, True),
    )

    result = analyze_image(
        source_path=img_path,
        page_width_mm=200.0,
        engine="rapidocr-v6",
        include_regions=False,
    )

    ocr = result["ocr"]
    assert ocr is not None
    assert len(ocr["labels"]) == 1
    lbl = ocr["labels"][0]
    assert lbl["text"] == "Fault F1"
    assert lbl["confidence"] is None  # Strictly null, never 1.0!
    assert lbl["is_low_confidence"] is True
    assert len(ocr["review_candidates"]) == 1
    assert any("confidence was missing" in lim for lim in result["limitations"])


def test_ocr_spatial_comparison_and_disagreement(tmp_path: Path, monkeypatch):
    """Verify cross-engine spatial comparison detects text disagreement without asserting truth."""
    img_path = _create_synthetic_test_image(tmp_path / "ocr_compare_test.png")

    # Primary engine detects "Strike-slip fault"
    mock_primary = MagicMock()
    out1 = MagicMock()
    out1.boxes = [[[10, 10], [80, 10], [80, 25], [10, 25]]]
    out1.txts = ["Strike-slip fault"]
    out1.scores = [0.92]
    mock_primary.return_value = out1

    # Compare engine detects "Normal fault" at overlapping quad
    mock_compare = MagicMock()
    out2 = MagicMock()
    out2.boxes = [[[11, 10], [82, 10], [82, 26], [11, 26]]]
    out2.txts = ["Normal fault"]
    out2.scores = [0.88]
    mock_compare.return_value = out2

    def fake_build(name, paths):
        if "v6" in name:
            return "rapidocr-v6", mock_primary, True
        return "rapidocr-v4", mock_compare, True

    monkeypatch.setattr("core.image_reconstruction._build_ocr_engine", fake_build)

    result = analyze_image(
        source_path=img_path,
        page_width_mm=200.0,
        engine="rapidocr-v6",
        compare_engine="rapidocr-v4",
        include_regions=False,
    )

    comp = result["ocr"]["comparison"]
    assert comp is not None
    assert comp["spatial_agreement_count"] == 1
    assert comp["text_agreement_count"] == 0
    assert len(comp["disagreements"]) == 1
    dis = comp["disagreements"][0]
    assert dis["type"] == "text_mismatch"
    assert dis["primary"]["text"] == "Strike-slip fault"
    assert dis["compare"]["text"] == "Normal fault"
    assert "semantic geological interpretation is not supplied by ocr" in comp["note"].lower()


def test_live_bundled_rapidocr_v6_if_present(tmp_path: Path):
    """Verify live bundled RapidOCR v6 engine executes on a synthetic text image."""
    img_path = tmp_path / "live_v6_test.png"
    img = Image.new("RGB", (300, 100), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "TEST 123", fill="black")
    img.save(img_path)

    try:
        res = analyze_image(
            source_path=img_path,
            page_width_mm=150.0,
            engine="rapidocr-v6",
            include_regions=False,
        )
        assert res["ocr"] is not None
        assert res["ocr"]["engine"] == "rapidocr-v6"
        assert res["source"]["unchanged"] is True
    except (ImportError, FileNotFoundError) as e:
        pytest.skip(f"Live RapidOCR v6 dependencies not available: {e}")


def test_palette_colors_quantization(tmp_path: Path):
    """Verify deterministic quantization when requested palette size is smaller than unique colors."""
    img_path = tmp_path / "quant_test.png"
    img = Image.new("RGBA", (40, 40))
    for y in range(40):
        for x in range(40):
            img.putpixel((x, y), (x * 6, y * 6, 80, 255))
    img.save(img_path)

    result = analyze_image(
        source_path=img_path,
        palette_colors=8,
        include_regions=True,
    )
    assert len(result["palette"]) <= 8
    assert any("Image quantized to" in lim for lim in result["limitations"])


def test_exif_orientation_handling(tmp_path: Path):
    """Verify EXIF orientation is respected and reported."""
    img_path = tmp_path / "exif_test.jpg"
    img = Image.new("RGB", (60, 30), "red")
    exif = img.getexif()
    # 6: Rotated 90 degrees CW -> oriented size becomes 30x60
    exif[0x0112] = 6
    img.save(img_path, exif=exif)

    result = analyze_image(img_path, page_width_mm=100.0, include_regions=False)
    assert result["source"]["exif_orientation"] == 6
    assert result["source"]["original_dimensions"] == {"width": 60, "height": 30}
    assert result["source"]["oriented_dimensions"] == {"width": 30, "height": 60}
    assert result["coordinates"]["scale_mm_per_pixel"] == 100.0 / 30.0


def test_invalid_parameters_raise(tmp_path: Path):
    """Verify parameter validation raises appropriate exceptions."""
    img_path = _create_synthetic_test_image(tmp_path / "invalid_param_test.png")
    with pytest.raises(ValueError, match="page_width_mm must be positive"):
        analyze_image(img_path, page_width_mm=0)

    with pytest.raises(ValueError, match="max_regions must be at least 1"):
        analyze_image(img_path, max_regions=0)

    with pytest.raises(ValueError, match="simplify_mm must be non-negative"):
        analyze_image(img_path, simplify_mm=-1.0)

    with pytest.raises(ValueError, match="palette_colors must be in 1..256"):
        analyze_image(img_path, palette_colors=300)

    with pytest.raises(ValueError, match="Unsupported OCR engine"):
        analyze_image(img_path, engine="unsupported-engine")


def test_live_bundled_rapidocr_v4_and_comparison(tmp_path: Path):
    """Verify live RapidOCR v4 and cross-engine comparison run without network."""
    img_path = tmp_path / "live_compare_test.png"
    img = Image.new("RGB", (250, 60), "white")
    draw = ImageDraw.Draw(img)
    draw.text((15, 15), "FAULT F1", fill="black")
    img.save(img_path)

    try:
        res = analyze_image(
            source_path=img_path,
            page_width_mm=100.0,
            engine="rapidocr-v6",
            compare_engine="rapidocr-v4",
            include_regions=False,
        )
        assert res["ocr"] is not None
        comp = res["ocr"]["comparison"]
        assert comp is not None
        assert comp["primary_engine"] == "rapidocr-v6"
        assert comp["compare_engine"] == "rapidocr-v4"
    except (ImportError, FileNotFoundError) as e:
        pytest.skip(f"Live RapidOCR dependencies not available: {e}")
