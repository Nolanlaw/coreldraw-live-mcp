import io
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from core.bitmaps import BitmapColorMode, inspect_exported_bitmap, verify_bitmap_mode


def _export(raw):
    def save(path, *_):
        Path(path).write_bytes(raw)

    return SimpleNamespace(StaticID=1, Bitmap=SimpleNamespace(Mode=BitmapColorMode.RGB, SaveAs=save))


@pytest.mark.parametrize("fmt", ["BMP", "PNG", "JPEG"])
def test_verification_requires_decoded_pixels(fmt, tmp_path):
    image = Image.frombytes("RGB", (64, 64), bytes(range(256)) * 48)
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    raw = buffer.getvalue()
    assert verify_bitmap_mode(_export(raw), "RGB", tmp_path)["verified"]
    truncated = raw[:56] if fmt == "BMP" else raw[:3 * len(raw) // 4]
    assert inspect_exported_bitmap(truncated)["width"] == 64
    with pytest.raises(RuntimeError, match="MODE_VERIFICATION_FAILED"):
        verify_bitmap_mode(_export(truncated), "RGB", tmp_path)
    assert not list(tmp_path.iterdir())


def test_decode_honors_pixel_budget(monkeypatch, tmp_path):
    raw = io.BytesIO()
    Image.new("RGB", (32, 32)).save(raw, "BMP")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(RuntimeError, match="MODE_VERIFICATION_FAILED"):
        verify_bitmap_mode(_export(raw.getvalue()), "RGB", tmp_path)
    assert Image.MAX_IMAGE_PIXELS == 100
