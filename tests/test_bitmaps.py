"""Tests and verification for CorelDRAW v21 bitmap operations.

Covers:
- B02: BMP/TIFF/PNG/JPEG formats, resolution/DPI handling, color spaces
- B03: Vector rasterization (retaining source), resampling, non-destructive crop
- B08: Mode conversion with independent verification via native metadata and exported format
- Central Capability: Complete native pixel-content readback and fingerprinting
"""
import copy
import hashlib
import io
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

# Ensure server modules are on sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "server") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "server"))

from core.bitmaps import (
    BitmapColorMode,
    ConvertBitmapMode,
    CropBitmap,
    RasterizeVector,
    ResampleBitmap,
    apply_bitmap_operation,
    apply_convert_mode,
    apply_crop_bitmap,
    apply_curve_crop,
    apply_rasterize_vector,
    apply_resample_bitmap,
    compute_bitmap_digest,
    inspect_bitmap,
    inspect_exported_bitmap,
    verify_bitmap_mode,
    CDR_FILTERS,
    MODE_ENUM_TO_NAME,
    MODE_NAME_TO_ENUM,
)


# ---------------------------------------------------------------------------
# Mock CorelDRAW COM Objects for Isolated Unit Testing
# ---------------------------------------------------------------------------
class MockCurve:
    def __init__(self, left=0.0, top=100.0, right=100.0, bottom=0.0, parent_bitmap=None):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom
        self.nodes = [
            [left, bottom],
            [right, bottom],
            [right, top],
            [left, top],
        ]
        self._parent_bitmap = parent_bitmap

    def CreateSubPath(self,x,y):
        self.nodes=[[x,y]]
        return self

    def AppendLineSegment(self,x,y):
        self.nodes.append([x,y])
        self.left=min(p[0] for p in self.nodes);self.right=max(p[0] for p in self.nodes)
        self.bottom=min(p[1] for p in self.nodes);self.top=max(p[1] for p in self.nodes)

    def CopyAssign(self, source):
        if isinstance(source, MockCurve):
            self.left = source.left
            self.top = source.top
            self.right = source.right
            self.bottom = source.bottom
            self.nodes = copy.deepcopy(source.nodes)
        elif isinstance(source, dict):
            if "nodes" in source:
                self.nodes = copy.deepcopy(source["nodes"])
            if "rect" in source:
                r = source["rect"]
                self.left = float(r.get("x", self.left))
                self.bottom = float(r.get("y", self.bottom))
                self.right = self.left + float(r.get("width", 0))
                self.top = self.bottom + float(r.get("height", 0))
        elif hasattr(source, "x") and hasattr(source, "y") and hasattr(source, "width") and hasattr(source, "height"):
            self.left = float(source.x)
            self.bottom = float(source.y)
            self.right = float(source.x) + float(source.width)
            self.top = float(source.y) + float(source.height)
        elif isinstance(source, (list, tuple)):
            self.nodes = list(source)
        if self._parent_bitmap is not None:
            self._parent_bitmap._crop_envelope_modified = True
            self._parent_bitmap._cropped = True


class MockImageTile:
    def __init__(
        self,
        left=0,
        top=0,
        width=10,
        height=10,
        bytes_per_pixel=3,
        pixel_data=None,
        bytes_per_line=None,
        bottom=0,
    ):
        self.Left = left
        self.Top = top
        self.Bottom = bottom
        self.Right = left + width - 1
        self.Width = width
        self.Height = height
        self.BytesPerPixel = bytes_per_pixel
        meaningful_row = width * bytes_per_pixel
        self.BytesPerLine = bytes_per_line if bytes_per_line is not None else meaningful_row
        self.BytesPerTile = self.BytesPerLine * height

        if pixel_data is None:
            buf = bytearray()
            pad = self.BytesPerLine - meaningful_row
            for r in range(height):
                buf.extend(bytes([(r * meaningful_row + i) % 256 for i in range(meaningful_row)]))
                if pad > 0:
                    buf.extend(b"\x00" * pad)
            self.PixelData = memoryview(buf)
        elif isinstance(pixel_data, (bytes, bytearray, memoryview)):
            raw = bytes(pixel_data)
            if len(raw) == self.BytesPerTile:
                self.PixelData = memoryview(bytearray(raw))
            elif len(raw) == meaningful_row * height:
                pad = self.BytesPerLine - meaningful_row
                buf = bytearray()
                for r in range(height):
                    buf.extend(raw[r * meaningful_row : (r + 1) * meaningful_row])
                    if pad > 0:
                        buf.extend(b"\xaa" * pad)
                self.PixelData = memoryview(buf)
            else:
                self.PixelData = memoryview(bytearray(raw))
        else:
            self.PixelData = memoryview(bytearray(pixel_data))

    def __deepcopy__(self, memo):
        dup = MockImageTile(
            left=self.Left,
            top=self.Top,
            width=self.Width,
            height=self.Height,
            bytes_per_pixel=self.BytesPerPixel,
            bytes_per_line=self.BytesPerLine,
            bottom=self.Bottom,
        )
        if hasattr(self, "PixelData") and self.PixelData is not None:
            dup.PixelData = memoryview(bytearray(self.PixelData.tobytes()))
        if hasattr(self,'ReadOnly'):dup.ReadOnly=self.ReadOnly
        return dup


class MockImageTiles:
    def __init__(self, tiles=None):
        self._tiles = list(tiles or [])

    @property
    def Count(self):
        return len(self._tiles)

    def Item(self, index):
        return self._tiles[index - 1]

    def __iter__(self):
        return iter(self._tiles)


class MockImage:
    def __init__(self, width=10, height=10, tiles=None, image_type=4):
        self.Width = width
        self.Height = height
        self.Type = image_type
        self.ReadOnly = True
        if tiles is None:
            tiles = [MockImageTile(0, height - 1, width, height, 3, bottom=0)]
        self.Tiles = MockImageTiles(tiles)


class MockExportFilter:
    def __init__(self, target_path=None):
        self.target_path = target_path
        self.finished = False

    def Finish(self):
        self.finished = True


class MockVGBitmap:
    def __init__(
        self,
        mode=BitmapColorMode.RGB,
        width=100,
        height=80,
        res_x=300.0,
        res_y=300.0,
        transparent=False,
        raw_pixels=None,
        alpha_pixels=None,
        tiles=None,
    ):
        self.Mode = int(mode)
        self.SizeWidth = width
        self.SizeHeight = height
        self.ResolutionX = res_x
        self.ResolutionY = res_y
        self.Transparent = transparent
        self._cropped = False
        self._crop_envelope_modified = False
        self.CropEnvelope = MockCurve(0, height, width, 0, parent_bitmap=self)
        self.BoundingBoxPath = MockCurve(0, height, width, 0, parent_bitmap=self)
        self.Embedded = True
        self.ExternallyLinked = False
        self.LinkFileName = ""
        self.IsEPS = False
        self.OPILinked = False
        self.Watermarked = False

        bpp = 3
        if self.Mode in (BitmapColorMode.GRAYSCALE, BitmapColorMode.BLACK_WHITE, BitmapColorMode.PALETTED):
            bpp = 1
        elif self.Mode == BitmapColorMode.CMYK:
            bpp = 4

        if tiles is not None:
            self.Image = MockImage(width, height, tiles, self.Mode)
        else:
            tile = MockImageTile(0, height - 1, width, height, bpp, raw_pixels, bottom=0)
            self.Image = MockImage(width, height, [tile], self.Mode)

        if alpha_pixels is not None or (transparent and alpha_pixels is None and raw_pixels is None):
            alpha_tile = MockImageTile(0, height - 1, width, height, 1, alpha_pixels, bottom=0)
            self.ImageAlpha = MockImage(width, height, [alpha_tile], image_type=2)
        else:
            self.ImageAlpha = None

        self._saved_files = []

    @property
    def Cropped(self) -> bool:
        return self._cropped

    @property
    def CropEnvelopeModified(self) -> bool:
        return self._crop_envelope_modified

    def ConvertTo(self, mode):
        target_mode = int(mode)
        if target_mode == self.Mode:
            return
        self.Mode = target_mode
        bpp = 3
        if self.Mode in (BitmapColorMode.GRAYSCALE, BitmapColorMode.BLACK_WHITE, BitmapColorMode.PALETTED):
            bpp = 1
        elif self.Mode == BitmapColorMode.CMYK:
            bpp = 4
        self.Image = MockImage(self.SizeWidth, self.SizeHeight, [MockImageTile(0, self.SizeHeight - 1, self.SizeWidth, self.SizeHeight, bpp, bottom=0)], self.Mode)

    def ConvertToBW(self, render_type=0, intensity=100, threshold=128, halftone=0, halftone_angle=45, halftone_size=0, *args, **kwargs):
        self.Mode = int(BitmapColorMode.BLACK_WHITE)
        self.Image = MockImage(self.SizeWidth, self.SizeHeight, [MockImageTile(0, self.SizeHeight - 1, self.SizeWidth, self.SizeHeight, 1, bottom=0)], self.Mode)

    def ConvertToPaletted(self, palette_type=0, dither_type=0, dither_intensity=100, smoothing=0,
                          num_colors=256, color_sensitive=False, target_color=16777215,
                          importance=500, lightness=300, tolerance_a=300, tolerance_b=100, palette=None, *args, **kwargs):
        self.Mode = int(BitmapColorMode.PALETTED)
        self.Image = MockImage(self.SizeWidth, self.SizeHeight, [MockImageTile(0, self.SizeHeight - 1, self.SizeWidth, self.SizeHeight, 1, bottom=0)], self.Mode)

    def Resample(self, width=0, height=0, anti_alias=True, resolution_x=0.0, resolution_y=0.0, *args, **kwargs):
        if "Width" in kwargs:
            width = kwargs["Width"]
        if "Height" in kwargs:
            height = kwargs["Height"]
        if "AntiAlias" in kwargs:
            anti_alias = kwargs["AntiAlias"]
        if "ResolutionX" in kwargs:
            resolution_x = kwargs["ResolutionX"]
        if "ResolutionY" in kwargs:
            resolution_y = kwargs["ResolutionY"]
        if width > 0:
            self.SizeWidth = int(width)
        if height > 0:
            self.SizeHeight = int(height)
        if resolution_x > 0.0:
            self.ResolutionX = float(resolution_x)
        if resolution_y > 0.0:
            self.ResolutionY = float(resolution_y)
        bpp = 3
        if self.Mode in (BitmapColorMode.GRAYSCALE, BitmapColorMode.BLACK_WHITE, BitmapColorMode.PALETTED):
            bpp = 1
        elif self.Mode == BitmapColorMode.CMYK:
            bpp = 4
        self.Image = MockImage(self.SizeWidth, self.SizeHeight, [MockImageTile(0, self.SizeHeight - 1, self.SizeWidth, self.SizeHeight, bpp, bottom=0)], self.Mode)

    def Crop(self):
        self._cropped = True
        self._crop_envelope_modified = False
        if self.SizeWidth > 20 and self.SizeHeight > 20:
            self.SizeWidth -= 20
            self.SizeHeight -= 20
            bpp = 3 if self.Mode == BitmapColorMode.RGB else 1
            self.Image = MockImage(self.SizeWidth, self.SizeHeight, [MockImageTile(0, self.SizeHeight - 1, self.SizeWidth, self.SizeHeight, bpp, bottom=0)], self.Mode)

    def ResetCropEnvelope(self):
        self._cropped = False
        self._crop_envelope_modified = False
        self.CropEnvelope = MockCurve(0, self.SizeHeight, self.SizeWidth, 0, parent_bitmap=self)
    def SaveAs(self, file_name, file_filter=769, compression=0):
        target_path = Path(file_name)
        # Write real minimal image bytes for PIL / format inspection
        from PIL import Image
        pil_mode = "RGB"
        if self.Mode == BitmapColorMode.GRAYSCALE:
            pil_mode = "L"
        elif self.Mode == BitmapColorMode.BLACK_WHITE:
            pil_mode = "1"
        elif self.Mode == BitmapColorMode.PALETTED:
            pil_mode = "P"
        elif self.Mode == BitmapColorMode.CMYK:
            pil_mode = "CMYK"

        img = Image.new(pil_mode, (self.SizeWidth, self.SizeHeight), color=1 if pil_mode == "1" else 128)
        if target_path.suffix.lower() == ".bmp":
            # BMP in PIL supports 1, L, P, RGB
            save_mode = pil_mode if pil_mode in ("1", "L", "P", "RGB") else "RGB"
            if save_mode != pil_mode:
                img = img.convert(save_mode)
            img.save(target_path, format="BMP", dpi=(self.ResolutionX, self.ResolutionY))
        elif target_path.suffix.lower() in (".tif", ".tiff"):
            img.save(target_path, format="TIFF", dpi=(self.ResolutionX, self.ResolutionY))
        else:
            # Default PNG
            save_mode = "RGB" if pil_mode == "CMYK" else pil_mode
            if save_mode != pil_mode:
                img = img.convert(save_mode)
            img.save(target_path, format="PNG", dpi=(self.ResolutionX, self.ResolutionY))

        filt = MockExportFilter(target_path)
        self._saved_files.append((str(target_path), file_filter, compression))
        return filt


class MockShape:
    def __init__(self, shape_id="101", shape_type=5, name="test_shape", bitmap=None):
        self.StaticID = int(shape_id)
        self.Type = shape_type  # 5 is cdrBitmapShape in v21
        self.Name = name
        if bitmap is not None:
            self.Bitmap = bitmap
        elif shape_type == 5:
            self.Bitmap = MockVGBitmap()
        else:
            self.Bitmap = None
        self.LeftX = 10.0
        self.TopY = 50.0
        self.SizeWidth = 40.0
        self.SizeHeight = 30.0
        self._duplicated = False

    def Duplicate(self):
        dup = copy.deepcopy(self)
        dup.StaticID = self.StaticID + 1000
        dup.Name = f"{self.Name}_copy"
        dup._duplicated = True
        return dup

    def ConvertToBitmapEx(
        self,
        mode=4,
        dithered=False,
        transparent=False,
        resolution=72,
        anti_aliasing=1,
        use_color_profile=True,
        always_overprint_black=False,
        overprint_black_limit=95,
        *args,
        **kwargs,
    ):
        if "Mode" in kwargs:
            mode = kwargs["Mode"]
        if "Resolution" in kwargs:
            resolution = kwargs["Resolution"]
        if "Transparent" in kwargs:
            transparent = kwargs["Transparent"]
        # Changes shape type to bitmap shape
        self.Type = 5  # cdrBitmapShape
        self.Bitmap = MockVGBitmap(mode=mode, res_x=resolution, res_y=resolution, transparent=transparent)
        return self


class MockGeometry:
    def __init__(self, factor=1.0):
        self.factor = factor

    def point(self,x,y):return x,y

    def read_bounds(self, shape):
        return {
            "x": float(shape.LeftX) * self.factor,
            "y": float(shape.TopY) * self.factor,
            "width": float(shape.SizeWidth) * self.factor,
            "height": float(shape.SizeHeight) * self.factor,
        }


class MockDocument:
    def __init__(self):
        self.shapes = {}
        self.Application=self

    def CreateCurve(self,doc):return MockCurve()

    def add_shape(self, shape):
        self.shapes[str(shape.StaticID)] = shape
        return shape

    def resolve(self, shape_id):
        if str(shape_id) in self.shapes:
            return self.shapes[str(shape_id)]
        raise KeyError(f"Shape ID not found: {shape_id}")


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------

def test_rasterize_vector_contract_defaults_and_validation():
    """B03: Contract defaults retain_source=True, bounded resolution and modes."""
    op = RasterizeVector(shape_id="1")
    assert op.retain_source is True
    assert op.mode == "rgb"
    assert op.resolution == 300
    assert op.transparent is True
    assert op.anti_aliasing == "normal"

    # Reject invalid resolution boundaries
    with pytest.raises(ValueError):
        RasterizeVector(shape_id="1", resolution=0)
    with pytest.raises(ValueError):
        RasterizeVector(shape_id="1", resolution=2401)

    # Reject invalid color modes
    with pytest.raises(ValueError):
        RasterizeVector(shape_id="1", mode="unsupported_mode")

    # Explicit retain_source=False allowed
    op_inplace = RasterizeVector(shape_id="1", retain_source=False)
    assert op_inplace.retain_source is False


def test_resample_contract_rejects_noop_and_invalid_dimensions():
    """B03: Resampling must specify positive dimensions or resolution; rejects all-zero no-op."""
    with pytest.raises(ValueError, match="either pixel dimensions"):
        ResampleBitmap(shape_id="1", width_px=0, height_px=0, resolution_x=0.0, resolution_y=0.0)

    with pytest.raises(ValueError):
        ResampleBitmap(shape_id="1", width_px=-10)

    op = ResampleBitmap(shape_id="1", width_px=800, height_px=600)
    assert op.width_px == 800
    assert op.height_px == 600

    op_res = ResampleBitmap(shape_id="1", resolution_x=600.0, resolution_y=600.0)
    assert op_res.resolution_x == 600.0


def test_convert_mode_contract_and_parameters():
    """B08: Contract validates supported modes, BW parameters, and Paletted parameters."""
    for mode_name in ("black_white", "grayscale", "paletted", "rgb", "cmyk"):
        op = ConvertBitmapMode(shape_id="1", mode=mode_name)
        assert op.mode == mode_name

    with pytest.raises(ValueError):
        ConvertBitmapMode(shape_id="1", mode="nonexistent_mode")

    # B08 BW parameters validation
    with pytest.raises(ValueError):
        ConvertBitmapMode(shape_id="1", mode="black_white", threshold=256)
    with pytest.raises(ValueError):
        ConvertBitmapMode(shape_id="1", mode="black_white", intensity=101)

    # B08 Paletted parameters validation
    with pytest.raises(ValueError):
        ConvertBitmapMode(shape_id="1", mode="paletted", num_colors=1)


def test_crop_contract_destructive_and_reset():
    """B03: Crop contract allows non-destructive envelope modification, destructive crop, or reset."""
    op_nd = CropBitmap(shape_id="1", destructive=False, rect={'x':1,'y':1,'width':10,'height':10})
    assert op_nd.destructive is False
    assert op_nd.reset is False

    op_dest = CropBitmap(shape_id="1", destructive=True)
    assert op_dest.destructive is True

    op_reset = CropBitmap(shape_id="1", reset=True)
    assert op_reset.reset is True


def test_b02_supported_formats_and_filter_mapping():
    """B02: Verified v21 TLB filter constants for BMP, TIFF, PNG, JPEG."""
    assert CDR_FILTERS[".bmp"] == 769  # cdrBMP
    assert CDR_FILTERS[".tif"] == 772  # cdrTIFF
    assert CDR_FILTERS[".tiff"] == 772
    assert CDR_FILTERS[".png"] == 802  # cdrPNG
    assert CDR_FILTERS[".jpg"] == 774  # cdrJPEG
    assert CDR_FILTERS[".jpeg"] == 774


def test_b02_inspect_exported_bitmap_formats(tmp_path=None):
    """B02: Independent format inspection parses BMP, TIFF, and PNG files."""
    import tempfile
    if tmp_path is None:
        with tempfile.TemporaryDirectory() as td:
            test_b02_inspect_exported_bitmap_formats(Path(td))
        return

    from PIL import Image

    bmp_path = tmp_path / "test.bmp"
    Image.new("RGB", (64, 48), color=(255, 0, 0)).save(bmp_path, format="BMP", dpi=(300, 300))
    info_bmp = inspect_exported_bitmap(bmp_path)
    assert info_bmp["format"] == "BMP"
    assert info_bmp["width"] == 64
    assert info_bmp["height"] == 48
    assert info_bmp["mode"] == "RGB"

    png_path = tmp_path / "test.png"
    Image.new("L", (100, 100), color=128).save(png_path, format="PNG")
    info_png = inspect_exported_bitmap(png_path)
    assert info_png["format"] == "PNG"
    assert info_png["mode"] == "L"


def test_b03_vector_rasterization_retains_source_by_default():
    """B03: Source vector must be retained by default; returns deterministic new object mapping."""
    doc = MockDocument()
    vector_shape = MockShape("10", shape_type=2, name="vector_rect")  # type 2 = curve / vector
    doc.add_shape(vector_shape)

    op = RasterizeVector(shape_id="10", mode="rgb", resolution=300, retain_source=True)
    receipt = apply_rasterize_vector(op, doc)

    # Deterministic mapping
    assert receipt["source_shape_id"] == "10"
    assert receipt["created_shape_id"] != "10"
    assert receipt["created_ids"] == [receipt["created_shape_id"]]
    assert receipt["retained_source"] is True

    # Verify source shape still exists in doc with unchanged type
    orig = doc.resolve("10")
    assert orig.Type == 2
    assert orig.Name == "vector_rect"

    # Verify new shape is a bitmap shape
    new_shape = doc.resolve(receipt["created_shape_id"])
    assert new_shape.Type == 5  # cdrBitmapShape
    assert new_shape.Bitmap.ResolutionX == 300.0


def test_b03_vector_rasterization_inplace_when_requested():
    """B03: When retain_source=False, converts in-place without creating a secondary object."""
    doc = MockDocument()
    vector_shape = MockShape("20", shape_type=2, name="vector_star")
    doc.add_shape(vector_shape)

    op = RasterizeVector(shape_id="20", mode="grayscale", resolution=150, retain_source=False)
    receipt = apply_rasterize_vector(op, doc)

    assert receipt["source_shape_id"] == "20"
    assert receipt["created_shape_id"] == "20"
    assert receipt["retained_source"] is False

    converted = doc.resolve("20")
    assert converted.Type == 5
    assert converted.Bitmap.Mode == BitmapColorMode.GRAYSCALE


def test_b03_bitmap_resample_native_dispatch():
    """B03: Resampling dispatches Resample on shape.Bitmap and updates pixel dimensions/DPI."""
    bitmap = MockVGBitmap(width=100, height=100, res_x=72.0, res_y=72.0)
    shape = MockShape("30", bitmap=bitmap)

    op = ResampleBitmap(shape_id="30", width_px=200, height_px=200, resolution_x=144.0, resolution_y=144.0)
    receipt = apply_resample_bitmap(op, shape)

    assert receipt["shape_id"] == "30"
    assert receipt["width_px"] == 200
    assert receipt["height_px"] == 200
    assert receipt["resolution_x"] == 144.0
    assert shape.Bitmap.SizeWidth == 200
    assert shape.Bitmap.SizeHeight == 200
    assert shape.Bitmap.ResolutionX == 144.0


def test_b03_bitmap_resample_rejects_noop():
    """B03: Reject resample if dimensions and resolutions match current shape (no-op)."""
    bitmap = MockVGBitmap(width=100, height=80, res_x=300.0, res_y=300.0)
    shape = MockShape("31", bitmap=bitmap)

    # Exact match no-op
    op = ResampleBitmap(shape_id="31", width_px=100, height_px=80, resolution_x=300.0, resolution_y=300.0)
    with pytest.raises(ValueError, match="NO_OP_RESAMPLE"):
        apply_resample_bitmap(op, shape)


def test_b03_non_destructive_crop_and_reset():
    """B03: Non-destructive crop modifies envelope; reset restores envelope; destructive trims pixels."""
    bitmap = MockVGBitmap(width=200, height=200)
    shape = MockShape("40", bitmap=bitmap)

    # 1. Non-destructive crop: modifies envelope only via CopyAssign
    op_nd = CropBitmap(shape_id="40", destructive=False, rect={"x": 10, "y": 10, "width": 150, "height": 150})
    receipt_nd = apply_crop_bitmap(op_nd, shape,MockDocument(),MockGeometry())
    assert receipt_nd["cropped"] is True
    assert receipt_nd["crop_envelope_modified"] is True
    assert shape.Bitmap.Cropped is True
    assert shape.Bitmap.SizeWidth == 200  # Underlying raster untrimmed!

    # 2. Reset crop envelope: restores original rectangular envelope
    op_reset = CropBitmap(shape_id="40", reset=True)
    receipt_reset = apply_crop_bitmap(op_reset, shape)
    assert receipt_reset["cropped"] is False
    assert shape.Bitmap.Cropped is False

    # 3. Destructive crop: permanently commits clipping path to raster
    op_dest = CropBitmap(shape_id="40", destructive=True)
    receipt_dest = apply_crop_bitmap(op_dest, shape)
    assert receipt_dest["destructive"] is True
    assert shape.Bitmap.SizeWidth < 200  # Pixels permanently trimmed!


def test_b08_mode_conversion_native_dispatch():
    """B08: Mode conversion calls ConvertTo/ConvertToBW/ConvertToPaletted."""
    bitmap = MockVGBitmap(mode=BitmapColorMode.RGB)
    shape = MockShape("50", bitmap=bitmap)

    # Convert RGB to Grayscale
    op_gray = ConvertBitmapMode(shape_id="50", mode="grayscale")
    receipt_gray = apply_convert_mode(op_gray, shape)
    assert receipt_gray["mode"] == "grayscale"
    assert shape.Bitmap.Mode == BitmapColorMode.GRAYSCALE

    # Convert to Black and White
    op_bw = ConvertBitmapMode(shape_id="50", mode="black_white", threshold=140)
    receipt_bw = apply_convert_mode(op_bw, shape)
    assert receipt_bw["mode"] == "black_white"
    assert shape.Bitmap.Mode == BitmapColorMode.BLACK_WHITE


def test_b08_mode_conversion_rejects_noop():
    """B08: Converting to current mode is rejected as a no-op."""
    bitmap = MockVGBitmap(mode=BitmapColorMode.RGB)
    shape = MockShape("51", bitmap=bitmap)

    op_noop = ConvertBitmapMode(shape_id="51", mode="rgb")
    with pytest.raises(ValueError, match="NO_OP_MODE_CONVERSION"):
        apply_convert_mode(op_noop, shape)


def test_b08_mode_conversion_independently_verified_via_exported_format(tmp_path=None):
    """B08: Mode conversion must be independently verifiable via native metadata AND actual exported bitmap format."""
    import tempfile
    if tmp_path is None:
        with tempfile.TemporaryDirectory() as td:
            test_b08_mode_conversion_independently_verified_via_exported_format(Path(td))
        return

    bitmap = MockVGBitmap(mode=BitmapColorMode.RGB, width=50, height=50)
    shape = MockShape("52", bitmap=bitmap)

    # Convert to Grayscale and verify via exported file format
    op = ConvertBitmapMode(shape_id="52", mode="grayscale")
    apply_convert_mode(op, shape)

    # Verify: Native metadata AND exported format match
    verification = verify_bitmap_mode(shape, expected_mode="grayscale", export_dir=tmp_path)
    assert verification["verified"] is True
    assert verification["native_mode"] == "grayscale"
    assert verification["exported_mode"] in ("L", "GRAYSCALE")

    # Negative check: simulate fake metadata assignment where exported format is untouched
    fake_bitmap = MockVGBitmap(mode=BitmapColorMode.RGB, width=50, height=50)
    fake_shape = MockShape("53", bitmap=fake_bitmap)
    # Fraudulent metadata assignment only
    fake_shape.Bitmap.Mode = int(BitmapColorMode.GRAYSCALE)
    # But SaveAs still produces RGB!
    orig_save_as = fake_shape.Bitmap.SaveAs

    def fake_save_as(file_name, file_filter=769, compression=0):
        from PIL import Image
        img = Image.new("RGB", (50, 50), color=(100, 150, 200))
        img.save(file_name, format="BMP")
        return MockExportFilter(file_name)

    fake_shape.Bitmap.SaveAs = fake_save_as

    # verify_bitmap_mode must detect format mismatch and reject!
    with pytest.raises(RuntimeError, match="MODE_VERIFICATION_FAILED"):
        verify_bitmap_mode(fake_shape, expected_mode="grayscale", export_dir=tmp_path)


def test_central_inspect_bitmap_returns_required_fields():
    """Central Capability: inspect_bitmap returns mode, pixel dimensions, DPI/alpha, and content digest."""
    bitmap = MockVGBitmap(mode=BitmapColorMode.RGB, width=120, height=90, res_x=150.0, res_y=150.0)
    shape = MockShape("60", bitmap=bitmap)
    geo = MockGeometry(factor=1.0)

    info = inspect_bitmap(shape, geo=geo)
    assert info["shape_id"] == "60"
    assert info["mode"] == "rgb"
    assert info["pixel_width"] == 120
    assert info["pixel_height"] == 90
    assert info["dpi_x"] == 150.0
    assert info["dpi_y"] == 150.0
    assert "content_digest" in info
    assert len(info["content_digest"]) == 64  # SHA-256
    assert info["geo"]["width"] == 40.0


def test_central_content_digest_via_tiles_readback():
    """Central Capability: Direct tile readback computes deterministic SHA-256 without file I/O."""
    pixels_a = bytes([i % 256 for i in range(100 * 100 * 3)])
    bitmap_a = MockVGBitmap(width=100, height=100, raw_pixels=pixels_a)
    shape_a = MockShape("70", bitmap=bitmap_a)

    digest_1 = compute_bitmap_digest(shape_a, method="tiles")
    digest_2 = compute_bitmap_digest(shape_a, method="tiles")
    assert digest_1 == digest_2

    # Altering 1 single pixel in tile MUST change digest!
    pixels_b = bytearray(pixels_a)
    pixels_b[42] = (pixels_b[42] + 1) % 256
    bitmap_b = MockVGBitmap(width=100, height=100, raw_pixels=pixels_b)
    shape_b = MockShape("71", bitmap=bitmap_b)

    digest_b = compute_bitmap_digest(shape_b, method="tiles")
    assert digest_1 != digest_b


def test_central_non_target_bitmap_preservation_protection():
    """Central Capability: Content digest protects non-target bitmaps against accidental pixel mutations."""
    # Create non-target bitmap
    non_target_pixels = bytes([42] * 300)
    non_target_bitmap = MockVGBitmap(width=10, height=10, raw_pixels=non_target_pixels)
    non_target_shape = MockShape("80", bitmap=non_target_bitmap)

    digest_before = compute_bitmap_digest(non_target_shape)

    # Target bitmap operation takes place on separate shape
    target_bitmap = MockVGBitmap(width=50, height=50)
    target_shape = MockShape("81", bitmap=target_bitmap)
    apply_convert_mode(ConvertBitmapMode(shape_id="81", mode="grayscale"), target_shape)

    # Check non-target bitmap after target operation
    digest_after = compute_bitmap_digest(non_target_shape)
    assert digest_before == digest_after  # Successfully preserved!

    # Now simulate unintended accidental pollution of non-target pixels
    mutated_pixels = bytearray(non_target_pixels)
    mutated_pixels[0] = 99
    non_target_shape.Bitmap.Image.Tiles.Item(1).PixelData = bytes(mutated_pixels)

    digest_corrupted = compute_bitmap_digest(non_target_shape)
    assert digest_before != digest_corrupted  # Corruption detected immediately!


def test_unified_apply_bitmap_operation_dispatch():
    """Unified dispatcher correctly routes all supported bitmap operations."""
    doc = MockDocument()
    shape = MockShape("90", bitmap=MockVGBitmap(mode=BitmapColorMode.RGB, width=100, height=100))
    doc.add_shape(shape)

    # 1. Mode convert
    res_mode = apply_bitmap_operation({"op": "bitmap.convert_mode", "shape_id": "90", "mode": "grayscale"}, doc)
    assert res_mode["mode"] == "grayscale"

    # 2. Resample
    res_resample = apply_bitmap_operation({"op": "bitmap.resample", "shape_id": "90", "width_px": 150, "height_px": 150}, doc)
    assert res_resample["width_px"] == 150

    # 3. Crop
    res_crop = apply_bitmap_operation({"op": "bitmap.crop", "shape_id": "90", "destructive": False, "rect":{'x':1,'y':1,'width':10,'height':10}}, doc,geo=MockGeometry())
    assert res_crop["cropped"] is True

    # 4. Unknown operation raises ValueError
    with pytest.raises(ValueError, match="Unsupported bitmap operation"):
        apply_bitmap_operation({"op": "bitmap.unsupported_op", "shape_id": "90"}, doc)

# ---------------------------------------------------------------------------
# New Regressions: Readonly setters, padding, tile layouts, alpha-only
# ---------------------------------------------------------------------------
def test_readonly_setters_raise_attribute_error():
    """CorelDRAW v21 TLB parity: Cropped and CropEnvelopeModified are read-only; assignment raises AttributeError."""
    bitmap = MockVGBitmap()
    with pytest.raises(AttributeError):
        bitmap.Cropped = True
    with pytest.raises(AttributeError):
        bitmap.CropEnvelopeModified = True


def test_canonical_digest_ignores_row_padding():
    """Native sample RGB 99x80 has BytesPerLine=432 for 297 meaningful bytes; padding must not affect digest."""
    width = 99
    height = 80
    meaningful_row_bytes = width * 3  # 297 bytes
    total_pixels = bytes([(r * meaningful_row_bytes + c) % 256 for r in range(height) for c in range(meaningful_row_bytes)])

    tile_unpadded = MockImageTile(0, height - 1, width, height, bytes_per_pixel=3, pixel_data=total_pixels, bytes_per_line=297, bottom=0)
    bm_unpadded = MockVGBitmap(width=width, height=height, tiles=[tile_unpadded])
    shape_unpadded = MockShape("101", bitmap=bm_unpadded)

    tile_padded = MockImageTile(0, height - 1, width, height, bytes_per_pixel=3, pixel_data=total_pixels, bytes_per_line=432, bottom=0)
    bm_padded = MockVGBitmap(width=width, height=height, tiles=[tile_padded])
    shape_padded = MockShape("102", bitmap=bm_padded)

    digest_unpadded = compute_bitmap_digest(shape_unpadded, method="tiles")
    digest_padded = compute_bitmap_digest(shape_padded, method="tiles")
    assert digest_unpadded == digest_padded, "Canonical digest must strip row stride padding and yield identical hashes"


def test_canonical_digest_tile_layout_invariance():
    """Digest must be invariant to whether pixels are in 1 single tile or partitioned into multiple tiles."""
    total_w = 100
    total_h = 100
    bpp = 3
    row_stride = total_w * bpp
    full_canvas = bytes([(r * row_stride + c) % 256 for r in range(total_h) for c in range(row_stride)])

    single_tile = MockImageTile(0, 99, 100, 100, bpp, pixel_data=full_canvas, bottom=0)
    bm_single = MockVGBitmap(width=100, height=100, tiles=[single_tile])
    shape_single = MockShape("201", bitmap=bm_single)

    def slice_subtile(x0, y0, w, h):
        sub = bytearray()
        for r in range(h):
            y = y0 + r
            start = y * row_stride + x0 * bpp
            sub.extend(full_canvas[start : start + w * bpp])
        return bytes(sub)

    tile_bl = MockImageTile(0, 49, 50, 50, bpp, pixel_data=slice_subtile(0, 0, 50, 50), bytes_per_line=180, bottom=0)
    tile_br = MockImageTile(50, 49, 50, 50, bpp, pixel_data=slice_subtile(50, 0, 50, 50), bytes_per_line=180, bottom=0)
    tile_tl = MockImageTile(0, 99, 50, 50, bpp, pixel_data=slice_subtile(0, 50, 50, 50), bytes_per_line=190, bottom=50)
    tile_tr = MockImageTile(50, 99, 50, 50, bpp, pixel_data=slice_subtile(50, 50, 50, 50), bytes_per_line=190, bottom=50)

    bm_multi = MockVGBitmap(width=100, height=100, tiles=[tile_bl, tile_br, tile_tl, tile_tr])
    shape_multi = MockShape("202", bitmap=bm_multi)

    digest_single = compute_bitmap_digest(shape_single, method="tiles")
    digest_multi = compute_bitmap_digest(shape_multi, method="tiles")
    assert digest_single == digest_multi, "Canonical digest must be invariant across varying tile partition layouts"


def test_canonical_digest_detects_alpha_only_change():
    """Digest must detect modifications to the alpha mask even when RGB image is 100% unchanged."""
    width = 50
    height = 50
    rgb_bytes = bytes([120] * (width * height * 3))
    alpha_bytes_1 = bytes([255] * (width * height))
    alpha_bytes_2 = bytearray(alpha_bytes_1)
    alpha_bytes_2[25] = 0

    bm_alpha_1 = MockVGBitmap(width=width, height=height, raw_pixels=rgb_bytes, alpha_pixels=alpha_bytes_1)
    shape_1 = MockShape("301", bitmap=bm_alpha_1)

    bm_alpha_2 = MockVGBitmap(width=width, height=height, raw_pixels=rgb_bytes, alpha_pixels=alpha_bytes_2)
    shape_2 = MockShape("302", bitmap=bm_alpha_2)

    digest_1 = compute_bitmap_digest(shape_1, method="tiles")
    digest_2 = compute_bitmap_digest(shape_2, method="tiles")
    assert digest_1 != digest_2, "Alpha-only pixel change must be detected by canonical digest"


def test_incomplete_native_pixels_never_hash_as_zero_filled_image():
    shape=MockShape('901',bitmap=MockVGBitmap(width=5,height=3))
    shape.Bitmap.Image.Tiles._tiles[0].PixelData=memoryview(b'\x00')
    with pytest.raises(RuntimeError,match='PIXEL_READBACK_FAILED'):
        compute_bitmap_digest(shape)
    shape.Bitmap.Image.Tiles._tiles=[]
    with pytest.raises(RuntimeError,match='PIXEL_READBACK_FAILED'):
        compute_bitmap_digest(shape)
    shape.Bitmap.Image=None
    with pytest.raises(RuntimeError,match='PIXEL_READBACK_FAILED'):
        compute_bitmap_digest(shape)


def test_unused_palette_entry_change_is_detected_without_mutating_source():
    from types import SimpleNamespace
    class IndexedImage(MockImage):
        def __init__(self,palette):
            self.palette=palette
            super().__init__(2,2,[MockImageTile(width=2,height=2,bytes_per_pixel=1,pixel_data=b'\x00'*4)],3)
            self.ReadOnly=False
            self.Tiles.Item(1).ReadOnly=False
        def GetCopy(self):return copy.deepcopy(self)
        def Pixel(self,x,y):
            tile=self.Tiles.Item(1);index=tile.PixelData[y*tile.BytesPerLine+x]
            return SimpleNamespace(ToString=lambda:self.palette[index])
    palette=['RGB255,USER,'+str(i)+',0,0,100' for i in range(256)]
    shape=MockShape('902',bitmap=MockVGBitmap(mode=3,width=2,height=2,raw_pixels=b'\x00'*4))
    shape.Bitmap.Image=IndexedImage(palette)
    digest=compute_bitmap_digest(shape)
    assert bytes(shape.Bitmap.Image.Tiles.Item(1).PixelData)==b'\x00'*4
    shape.Bitmap.Image.palette[250]='RGB255,USER,250,0,255,100'
    assert compute_bitmap_digest(shape)!=digest


def test_packed_monochrome_ignores_unused_bits_and_handles_unaligned_tiles():
    from core.bitmaps import _extract_canonical_image_bytes
    from types import SimpleNamespace
    def tile(left,width,data):
        return SimpleNamespace(Left=left,Bottom=0,Width=width,Height=1,BytesPerPixel=0,BytesPerLine=len(data),PixelData=data)
    def image(tiles):return MockImage(width=10,height=1,tiles=tiles,image_type=0)
    expected=_extract_canonical_image_bytes(image([tile(0,10,b'\xaa\x80')]))
    assert expected==_extract_canonical_image_bytes(image([tile(0,10,b'\xaa\xbf')]))
    assert expected==_extract_canonical_image_bytes(image([tile(0,3,b'\xa0'),tile(3,7,b'\x54')]))
    with pytest.raises(RuntimeError,match='PIXEL_READBACK_FAILED'):
        _extract_canonical_image_bytes(image([tile(0,3,b'\xa0')]))


def test_crop_contract_requires_coordinates():
    """Non-destructive crop requires coordinates (rect/crop_envelope/curve_coords/paths); rejects bare crop."""
    with pytest.raises(ValueError, match="Non-destructive crop requires explicit crop coordinates"):
        CropBitmap(shape_id="1", destructive=False, reset=False)

    op_rect = CropBitmap(shape_id="1", rect={"x": 10, "y": 10, "width": 80, "height": 80})
    assert op_rect.rect is not None

    with pytest.raises(ValueError):CropBitmap(shape_id='1',crop_envelope={'source':'curve'})

    op_reset = CropBitmap(shape_id="1", reset=True)
    assert op_reset.reset is True
    op_dest = CropBitmap(shape_id="1", destructive=True)
    assert op_dest.destructive is True


def test_crop_envelope_copy_assign_dispatch():
    """Crop dispatches to CropEnvelope.CopyAssign and reads back read-only flags without assignment errors."""
    bitmap = MockVGBitmap(width=200, height=200)
    shape = MockShape("401", bitmap=bitmap)

    op_rect = CropBitmap(shape_id="401", rect={"x": 20, "y": 20, "width": 100, "height": 100})
    receipt = apply_crop_bitmap(op_rect, shape,MockDocument(),MockGeometry())
    assert receipt["cropped"] is True
    assert receipt["crop_envelope_modified"] is True
    assert shape.Bitmap.Cropped is True
    assert shape.Bitmap.CropEnvelopeModified is True
    assert shape.Bitmap.CropEnvelope.left == 20.0
    assert shape.Bitmap.CropEnvelope.right == 120.0

    custom_curve = MockCurve(left=30.0, top=150.0, right=130.0, bottom=50.0)
    receipt_curve = apply_curve_crop(shape, custom_curve)
    assert receipt_curve["cropped"] is True
    assert shape.Bitmap.CropEnvelope.left == 30.0

    receipt_reset = apply_crop_bitmap(CropBitmap(shape_id="401", reset=True), shape)
    assert receipt_reset["reset"] is True
    assert shape.Bitmap.Cropped is False
    assert shape.Bitmap.CropEnvelopeModified is False


# ---------------------------------------------------------------------------
# Standalone execution entry for sandboxed runner
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import tempfile
    tests = [
        test_rasterize_vector_contract_defaults_and_validation,
        test_resample_contract_rejects_noop_and_invalid_dimensions,
        test_convert_mode_contract_and_parameters,
        test_crop_contract_destructive_and_reset,
        test_b02_supported_formats_and_filter_mapping,
        test_b03_vector_rasterization_retains_source_by_default,
        test_b03_vector_rasterization_inplace_when_requested,
        test_b03_bitmap_resample_native_dispatch,
        test_b03_bitmap_resample_rejects_noop,
        test_b03_non_destructive_crop_and_reset,
        test_b08_mode_conversion_native_dispatch,
        test_b08_mode_conversion_rejects_noop,
        test_central_inspect_bitmap_returns_required_fields,
        test_central_content_digest_via_tiles_readback,
        test_central_non_target_bitmap_preservation_protection,
        test_unified_apply_bitmap_operation_dispatch,
        test_readonly_setters_raise_attribute_error,
        test_canonical_digest_ignores_row_padding,
        test_canonical_digest_tile_layout_invariance,
        test_canonical_digest_detects_alpha_only_change,
        test_crop_contract_requires_coordinates,
        test_crop_envelope_copy_assign_dispatch,
    ]

    print(f"Running {len(tests)} standalone unit tests...")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        test_b02_inspect_exported_bitmap_formats(tmp_path)
        print("  [PASS] test_b02_inspect_exported_bitmap_formats")
        test_b08_mode_conversion_independently_verified_via_exported_format(tmp_path)
        print("  [PASS] test_b08_mode_conversion_independently_verified_via_exported_format")
        for t in tests:
            t()
            print(f"  [PASS] {t.__name__}")
    print(f"ALL {len(tests) + 2} TESTS PASSED.")
