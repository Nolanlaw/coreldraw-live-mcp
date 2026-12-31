import pytest
from PIL import Image

from core.image_reconstruction import analyze_image, _run_single_ocr


@pytest.mark.parametrize("width,size,regions", [
    (1e308, (1, 2), False),
    (5e-324, (2, 1), False),
    (5e-324, (1, 2), True),
    (1e200, (1, 1), True),
    (1e-200, (1, 1), True),
    (1e154, (1, 2), True),
])
def test_reject_unrepresentable_dimensions_and_area(tmp_path, width, size, regions):
    source = tmp_path / "tiny.png"
    Image.new("RGB", size).save(source)
    with pytest.raises(ValueError, match="finite|positive|representable"):
        analyze_image(source, page_width_mm=width, include_regions=regions)


def test_scaling_ocr_coordinates_cannot_return_infinity():
    def engine(_):
        return [([(0, 0), (1e308, 0), (1e308, 2), (0, 2)], "A", .95)], None

    with pytest.raises(ValueError, match="finite"):
        _run_single_ocr(engine, False, None, 10.0)
