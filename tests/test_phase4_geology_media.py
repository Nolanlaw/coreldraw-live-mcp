"""End-to-end planner parity and bounded work in the split media implementations."""
from functools import partial
from hashlib import sha256
from importlib import import_module
from pathlib import Path
import struct
import tracemalloc
from types import SimpleNamespace as NS
from unittest.mock import Mock
import zipfile

import numpy as np
from PIL import Image
import pytest
from shapely.geometry import Polygon, box

from core import bitmaps, cdr_mesh, cdr_mesh_edit, geology, image_reconstruction as images
from core.geology import ree_series, stratigraphic_column
from tools.geology import build_plan


MESH = Path(__file__).parent / "fixtures" / "mesh"
MIB = 1024**2


@pytest.mark.parametrize("facade,part,names", [
    (ree_series, "geology.ree_registry", "ReferenceModelRegistry REE_ORDER PM_SM89 CHONDRITE_MS95"),
    (ree_series, "geology.ree_normalize", "normalize_sample normalize_samples_batch calculate_geochem_anomalies_batch"),
    (ree_series, "geology.ree_plot", "build_ree_series_plan build_ree_spider_plan"),
    (stratigraphic_column, "geology.column_scale", "get_lithology_color get_profile_width_factor _ruler_steps"),
    (stratigraphic_column, "geology.column_labels", "build_stratigraphic_column_plan"),
    (bitmaps, "bitmap_models", "BitmapColorMode ConvertBitmapMode RasterizeVector preflight_bitmap"),
    (bitmaps, "bitmap_bytes", "_canonical_image_rows _extract_canonical_image_bytes"),
    (bitmaps, "bitmap_readback", "read_image_palette read_duotone inspect_bitmap compute_bitmap_digest"),
    (bitmaps, "bitmap_proofs", "verify_bitmap_mode verify_bitmap_mutation verify_monochrome_paint"),
    (bitmaps, "bitmap_apply", "apply_bitmap_operation apply_convert_mode apply_rasterize_vector"),
    (images, "image_source", "Path ImageOps"),
    (images, "image_regions", "_region_labels _rgba_labels _simplify_partition"),
    (images, "image_ocr", "_build_ocr_engine _polygon_iou _import_rasterio _match_boxes"),
    (images, "image_analysis", "analyze_image"),
    (cdr_mesh_edit, "mesh_section_writer", "encode_mesh_section"),
    (cdr_mesh_edit, "cdr_mesh", "decode_mesh_section read_mesh_sections mesh_node_anchor _member_buffer"),
])
def test_reexports_retain_implementation_identity(facade, part, names):
    leaf = import_module(f"core.{part}")
    for name in names.split():
        assert getattr(facade, name) is getattr(leaf, name), name


@pytest.mark.parametrize("kind,reference", [("ree", "Chondrite_MS95"), ("spider", "PM_SM89")])
def test_series_dispatch_uses_one_normalization_matrix_and_preserves_missing_assays(monkeypatch, kind, reference):
    rows = [{"sample_id": f"S{i}", "analytes": {"La": i + 1, "Ce": "<0.2", "Pr": 2}} for i in range(32)]
    samples = [geology.SampleGeochem(**row) for row in rows]
    config = geology.REESeriesConfig(diagram_type=kind, reference_model=reference)
    direct = geology.build_ree_spider_plan(samples, config)
    normalize = Mock(wraps=ree_series._normalized_matrix)
    monkeypatch.setattr(ree_series, "_normalized_matrix", normalize)
    plan = build_plan({"kind": kind, "config": {"reference_model": reference}, "samples": rows})
    assert plan == direct
    normalize.assert_called_once()
    assert len(normalize.call_args.args[0]) == len(samples)
    for row, sample in zip(plan.metadata["samples"], samples, strict=True):
        assert row["normalized"] == geology.normalize_sample(sample, reference)
        assert row["normalized"]["Ce"] is None


def test_column_dispatch_preserves_depth_order_and_calls_profile_hook(monkeypatch):
    units = [
        dict(unit_id="B", formation="Lower", lithology="sandstone", top_depth=2, bottom_depth=4),
        dict(unit_id="A", formation="Upper", lithology="shale", top_depth=0, bottom_depth=2),
    ]
    expected = geology.build_stratigraphic_column_plan([geology.StratigraphicUnit(**u) for u in units])
    profile = Mock(wraps=stratigraphic_column.get_profile_width_factor)
    monkeypatch.setattr(stratigraphic_column, "get_profile_width_factor", profile)
    assert build_plan({"kind": "stratigraphic_column", "units": units}) == expected
    assert [call.args[0].unit_id for call in profile.call_args_list] == ["A", "B"]


def test_rose_and_stereonet_dispatch_preserve_geometry_and_batch_order():
    from core.geology import rose_diagram, stereo_plot, stereonet

    bearings = [0, 90, -10, 350, 720]
    assert build_plan({"kind": "rose", "azimuths": bearings}) == rose_diagram.build_rose_diagram_plan(bearings)
    planes = [dict(feature_id=str(i), feature_type="plane", strike=i * 27, dip=i * 10) for i in range(10)]
    direct = geology.build_stereonet_plan([geology.StructuralFeature(**p) for p in planes])
    assert stereonet._draw_features is stereo_plot._draw_features
    assert build_plan({"kind": "stereonet", "features": planes}) == direct
    curves = stereonet.generate_great_circles_batch([p["strike"] for p in planes], [p["dip"] for p in planes], 45)
    for plane, curve in zip(planes, curves, strict=True):
        scalar = stereonet.generate_great_circle_points(plane["strike"], plane["dip"], 45, num_points=61)
        np.testing.assert_allclose(curve, scalar, rtol=0, atol=1e-12)


def _peak_bytes(action):
    tracemalloc.start()
    try:
        result = action()
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_large_stereonet_uses_bounded_scratch_and_preserves_row_order():
    from core.geology import stereonet

    strikes = np.arange(2048, dtype=float)
    dips = strikes % 91
    curves, peak = _peak_bytes(lambda: stereonet.generate_great_circles_batch(strikes, dips, 45))
    assert curves.shape == (2048, 61, 2)
    assert peak < curves.nbytes + MIB
    for i in (0, 66, 67, 68, 91, 2047):
        expected = stereonet.generate_great_circle_points(strikes[i], dips[i], 45, num_points=61)
        np.testing.assert_allclose(curves[i], expected, rtol=0, atol=1e-12)


@pytest.mark.parametrize("mode,component,reader", [
    (bitmaps.BitmapColorMode.PALETTED, "palette", "read_image_palette"),
    (bitmaps.BitmapColorMode.DUOTONE, "duotone", "read_duotone"),
])
def test_native_digest_visits_each_tile_once_and_streams_rows(monkeypatch, mode, component, reader):
    row = bytes(range(256)) * 4
    block = (row + b"pad") * 64
    tiles = [NS(Left=0, Bottom=i * 64, Width=1024, Height=64, BytesPerPixel=1,
                BytesPerLine=len(row) + 3, PixelData=block) for i in range(64)]
    item = Mock(side_effect=lambda i: tiles[-i])
    image = NS(Type=3, Width=1024, Height=4096, Tiles=NS(Count=len(tiles), Item=item))
    bitmap = NS(Mode=mode, SizeWidth=image.Width, SizeHeight=image.Height, Image=image)
    hook = Mock(return_value=["ink"])
    monkeypatch.setattr(bitmaps, reader, hook)
    monkeypatch.setattr(bitmaps, "_extract_canonical_image_bytes", Mock(side_effect=AssertionError("full raster")))
    parts = {}
    _, peak = _peak_bytes(lambda: bitmaps.compute_bitmap_digest(NS(Bitmap=bitmap), components=parts))
    assert peak < MIB
    assert item.call_count == len(tiles)
    hook.assert_called_once_with(image if component == "palette" else bitmap)
    assert parts[component] == sha256(b'["ink"]').hexdigest()
    assert parts["pixels"] == sha256(row * image.Height).hexdigest()


@pytest.mark.parametrize("count,unaligned", [(1, False), (256, False), (257, False), (257, True)])
def test_run_labels_preserve_rgba_order_and_inverse_across_palette_sizes(count, unaligned):
    # Equal RGB values with distinct alpha must remain distinct, including alpha zero.
    colors = np.arange(count, dtype=">u4").view(np.uint8).reshape(-1, 4)[::-1]
    lengths = np.full(count, max(32, 4096 // count))
    if unaligned:
        lengths[-1] += 1
    rows = np.repeat(colors, lengths, axis=0)
    expected, indices = np.unique(rows, axis=0, return_inverse=True)
    palette, inverse = images._rgba_labels(rows)
    np.testing.assert_array_equal(palette, expected)
    np.testing.assert_array_equal(inverse, indices)
    np.testing.assert_array_equal(palette[inverse], rows)
    assert inverse.dtype == indices.dtype
    assert inverse.tobytes() == indices.tobytes()


def test_shared_edge_simplification_has_zero_gap_and_zero_overlap(tmp_path, monkeypatch):
    path = tmp_path / "partition.png"
    y, x = np.indices((48, 64))
    pixels = np.where(x < 24 + y // 3, 0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(path)
    hooks = {name: Mock(wraps=getattr(images, name)) for name in ("Path", "_region_labels", "_import_rasterio")}
    for name, hook in hooks.items():
        monkeypatch.setattr(images, name, hook)
    report = images.analyze_image(path, page_width_mm=32, simplify_mm=0.75)
    for hook in hooks.values():
        hook.assert_called_once()
    assert report["source"]["unchanged"] and report["region_count_complete"]
    assert sum(r["source_area_pixels"] for r in report["regions"]) == pixels.size
    first, second = [Polygon(r["polygon_mm"]["exterior"]) for r in report["regions"]]
    assert first.intersection(second).area == 0
    assert first.union(second).equals(box(0, 0, 32, 24))
    assert first.boundary.intersection(second.boundary).length >= 24
    assert len(first.exterior.coords) < 12  # actual simplification, beyond preservation alone


def test_smallest_positive_pixel_scale_is_valid_for_metadata_only(tmp_path):
    path = tmp_path / "tiny.png"
    Image.new("RGB", (1, 2)).save(path)
    result = images.analyze_image(path, page_width_mm=5e-324, include_regions=False)
    assert result["coordinates"]["scale_mm_per_pixel"] == 5e-324
    assert result["coordinates"]["page_height_mm"] == 1e-323
    with pytest.raises(ValueError, match="area"):
        images.analyze_image(path, page_width_mm=5e-324, include_regions=True)


def test_ocr_comparison_skips_disjoint_pairs_and_never_loads_regions(tmp_path, monkeypatch):
    path = tmp_path / "ocr.png"
    Image.new("RGB", (1024, 16)).save(path)
    boxes = [[(x, 0), (x+4, 0), (x+4, 8), (x, 8)] for x in range(0, 1024, 8)]
    output = NS(boxes=boxes, txts=[str(i) for i in range(len(boxes))], scores=[1.0] * len(boxes))
    engine = Mock(side_effect=lambda name, paths: (name, lambda pixels: output, True))
    iou = Mock(wraps=images._polygon_iou)
    monkeypatch.setattr(images, "_build_ocr_engine", engine)
    monkeypatch.setattr(images, "_polygon_iou", iou)
    monkeypatch.setattr(images, "_import_rasterio", Mock(side_effect=AssertionError("region extraction")))
    report = images.analyze_image(path, engine="a", compare_engine="b", include_regions=False)
    assert engine.call_count == 2 and iou.call_count == len(boxes)
    comparison = report["ocr"]["comparison"]
    assert comparison["text_agreement_count"] == len(boxes) and not comparison["disagreements"]


def test_mesh_codec_roundtrip_allocation_and_indexed_anchors(monkeypatch):
    payloads = [(MESH / f"{stem}.bin").read_bytes() for stem in (
        "baseline", "node-alpha", "node-color", "node-moved", "indexed-closed-curve",
    )]
    for module in (cdr_mesh, cdr_mesh_edit):
        monkeypatch.setattr(module, "mesh_node_anchor", Mock(side_effect=AssertionError("linear scan")))

    def roundtrip():
        for payload in payloads:
            assert cdr_mesh_edit.encode_mesh_section(cdr_mesh.decode_mesh_section(payload)) == payload

    roundtrip()
    _, peak = _peak_bytes(roundtrip)
    # Phase 2 measured 143,256 B before the codec optimization on CPython 3.12.
    assert peak < 143_256 * 0.7


def test_publish_hook_can_inspect_zip_and_its_own_type_error_aborts_publication(tmp_path, monkeypatch):
    payload = (MESH / "node-moved.bin").read_bytes()

    def inspect(staged, destination):
        assert staged.parent == destination.parent
        with zipfile.ZipFile(staged) as archive:
            assert cdr_mesh.read_mesh_sections(archive) == [cdr_mesh.decode_mesh_section(payload)]
        raise TypeError("invalid publication argument")

    monkeypatch.setattr(cdr_mesh_edit.os, "replace", inspect)
    with pytest.raises(TypeError, match="invalid publication argument"):
        cdr_mesh_edit.rewrite_single_mesh_cdr(MESH / "isolated-native-mesh.cdr", tmp_path / "out.cdr", payload)
    assert not list(tmp_path.iterdir())


def test_stream_splice_preserves_large_prefix_record_tail_and_external_offsets(tmp_path):
    member = "content/data/x.dat"
    block = bytes(range(256)) * 256
    prefix_size = 6 * MIB
    src = tmp_path / "initial.cdr"

    def record(mesh):
        end = 40 + len(mesh)
        return struct.pack("<10I", end + 4, 2, 20, 32, 32, 40, end, end + 4, 100, 2) + mesh + b"tail"

    original = record((MESH / "baseline.bin").read_bytes())
    body = b"CDRM" + struct.pack("<4s5I", b"loda", 16, 0, len(original), prefix_size, 0)
    body += struct.pack("<4s5I", b"ftil", 16, 0, 4, prefix_size + len(original), 0)
    with zipfile.ZipFile(src, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("content/root.dat", b"RIFF" + struct.pack("<I", len(body)) + body)
        archive.writestr("content/dataFileList.dat", b"x.dat")
        with archive.open(member, "w") as stream:
            for _ in range(prefix_size // len(block)):
                stream.write(block)
            stream.write(original + b"next")
            for _ in range(prefix_size // len(block)):
                stream.write(block)

    for stem, delta in (("node-alpha", 261), ("baseline", -261)):
        dst = tmp_path / f"{stem}.cdr"
        payload = (MESH / f"{stem}.bin").read_bytes()
        proof, peak = _peak_bytes(partial(cdr_mesh_edit.rewrite_single_mesh_cdr, src, dst, payload))
        assert peak < 4 * MIB
        assert proof["delta"] == delta and proof["shifted_reference_count"] == 1
        with zipfile.ZipFile(dst) as archive:
            assert cdr_mesh.read_mesh_sections(archive) == [cdr_mesh.decode_mesh_section(payload)]
            root = archive.read("content/root.dat")
            assert struct.unpack_from("<I", root, root.index(b"ftil") + 16)[0] == prefix_size + len(record(payload))
            with archive.open(member) as stream:
                for _ in range(prefix_size // len(block)):
                    assert stream.read(len(block)) == block
                assert stream.read(len(record(payload)) + 4) == record(payload) + b"next"
                for _ in range(prefix_size // len(block)):
                    assert stream.read(len(block)) == block
                assert stream.read(1) == b""
        src = dst
