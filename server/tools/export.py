# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
import os
import math
from pathlib import Path

from core.connection import get_connection,operation_timeout
from core.coordinates import PageGeometry
from core.models import ToolResult

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# Export filter constants (CorelDRAW X6/16.1 COM filter IDs)
_CDR_DXF = 1296
_CDR_AI = 1305
_CDR_SVG = 1345
_CDR_PNG = 802
_CDR_JPEG = 774

_CDR_ALL_PAGES = 0
_CDR_CURRENT_PAGE = 1
_PDF_CURRENT_PAGE = 1
_CDR_RGB_COLOR_IMAGE = 4
_CDR_NORMAL_ANTIALIASING = 1
_CDR_COMPRESSION_NONE = 0
_CDR_MILLIMETER = 3

_DXF_VERSION = {"R12": 0, "R14": 1, "R2000": 3, "R2004": 4}


def resolve_export_path(path: str) -> str:
    """Resolve relative paths under the project root to avoid permission errors."""
    p = Path(path)
    if not p.is_absolute():
        p = _PROJECT_ROOT / p
    return str(p)


def _ensure_dir(path: str) -> str:
    """Create the destination directory and return an absolute path."""
    abs_path = resolve_export_path(path)
    dirpath = os.path.dirname(abs_path)
    if dirpath:
        os.makedirs(dirpath, exist_ok=True)
    return abs_path



def _page_size_mm(doc):
    """Return the active page size in millimetres."""
    page = doc.ActivePage
    geometry = PageGeometry.read(doc, page)
    return float(page.SizeWidth) * geometry.factor, float(page.SizeHeight) * geometry.factor


def _prepare_current_page_export(doc) -> int:
    """Read export metadata without changing selection or layer state.

    Preview/export tools are read-only with respect to the CDR document. Hidden
    and non-printable layers therefore remain exactly as the designer set them.
    """
    page = doc.ActivePage
    shapes_count = 0
    try:
        shapes_count = page.Shapes.Count
    except Exception:
        pass
    try:
        page.Activate()
    except Exception:
        pass
    return shapes_count


def _finish_export_filter(export_filter) -> None:
    if export_filter is not None:
        export_filter.Finish()


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except Exception:
        return 0


def _verify_exported(path: str) -> int:
    size = _file_size(path)
    if size <= 0:
        raise RuntimeError(f"Export failed; output file was not created or is empty: {path}")
    return size


def _page_export_area(app, doc):
    page = doc.ActivePage
    if page.SizeWidth <= 0 or page.SizeHeight <= 0:
        return None
    geometry = PageGeometry.read(doc, page)
    try:
        return app.CreateRect(geometry.left, geometry.top - page.SizeHeight,
                              page.SizeWidth, page.SizeHeight)
    except Exception:
        return None


_PDF_STATE_FIELDS=(
    'pdfVersion','PublishRange','PageRange','ColorMode','IncludeBleed','Bleed','CropMarks',
    'TextAsCurves','EmbedFonts','UseColorProfile','ColorProfile','Overprints','ConvertSpotColors',
    'ComplexFillsAsBitmaps','SubsetFonts','SubsetPct','BitmapCompression','JPEGQualityFactor',
    'CompressText','Encoding','FountainSteps','Linearize','DownsampleColor','DownsampleGray',
    'DownsampleMono','ColorResolution','GrayResolution','MonoResolution','EmbedBaseFonts',
    'TrueTypeToType1','Hyperlinks','Bookmarks','Halftones','SpotColors','EPSAs','Startup',
    'ProtectedTextAsCurves','OutputSpotColorsAs','OverprintBlackLimit')


def _pdf_equal(actual,wanted):
    if isinstance(wanted,bool):return bool(actual)==wanted
    if isinstance(wanted,(int,float)):
        return isinstance(actual,(int,float)) and abs(float(actual)-float(wanted))<0.00001
    return actual==wanted


def export_pdf_document(doc,path,*,bleed_mm=0.0,crop_marks=False,multi_page=False,
                        pdfx_version='',color_profile='',color_mode='native',
                        text_as_curves=False,embed_fonts=True,complex_fills_as_bitmaps=None):
    """Publish one explicitly bound document; verify options and restore settings.

    Corel v21 Bleed uses tenth-micron units (0.0001 mm), independent of
    Document.Unit. This conversion is checked against native PDF BleedBox.
    ColorProfile is an enum selecting a document/printer profile, not an ICC name.
    The receipt proves native settings readback; independent PDF/X preflight is
    still required for a production certification claim.
    """
    if not isinstance(bleed_mm,(float,int)) or isinstance(bleed_mm,bool) or not math.isfinite(bleed_mm) or bleed_mm<0:
        raise ValueError('bleed_mm must be finite and nonnegative')
    versions={'PDFX1a':4,'PDFX3':5,'PDFX4':10}
    if pdfx_version and pdfx_version not in versions:raise ValueError('Unsupported PDF/X version')
    modes={'rgb':0,'cmyk':1,'grayscale':2,'native':3}
    if color_mode not in modes:raise ValueError('Unsupported PDF color mode')
    profiles={'':None,'composite':0,'separation':1}
    if color_profile not in profiles:
        raise ValueError('Named ICC profile was not applied: v21 PDFSettings.ColorProfile accepts composite/separation, not an ICC name. Configure and verify the document profile separately.')
    wanted={'PublishRange':0 if multi_page else 1,'PageRange':'' if multi_page else str(doc.ActivePage.Index),
        'ColorMode':modes[color_mode],'IncludeBleed':bleed_mm>0,'Bleed':float(bleed_mm)*10000,
        'CropMarks':bool(crop_marks),'TextAsCurves':bool(text_as_curves),'EmbedFonts':bool(embed_fonts)}
    if pdfx_version:wanted={'pdfVersion':versions[pdfx_version],**wanted}
    if complex_fills_as_bitmaps is not None:
        if not isinstance(complex_fills_as_bitmaps,bool):raise ValueError('complex_fills_as_bitmaps must be boolean or omitted')
        wanted['ComplexFillsAsBitmaps']=complex_fills_as_bitmaps
    if color_profile:wanted.update(UseColorProfile=True,ColorProfile=profiles[color_profile])
    settings=doc.PDFSettings
    # Use the installed type library to retain all writable PDF preferences,
    # including metadata and passwords. Values stay in this local call only;
    # receipts and errors never include this private snapshot.
    mapped=set(getattr(settings,'_prop_map_get_',{})) & set(getattr(settings,'_prop_map_put_',{}))
    fields=tuple(dict.fromkeys((*_PDF_STATE_FIELDS,*sorted(mapped))))
    before={}
    for key in fields:
        try:before[key]=getattr(settings,key)
        except AttributeError:
            if key in wanted or key=='pdfVersion' or key in mapped:raise
    if before.get('pdfVersion')==0 and hasattr(settings,'_oleobj_') and not mapped:
        raise RuntimeError('PDF_SETTINGS_SNAPSHOT_FAILED: legacy version zero requires a complete native property map')
    result=None;failure=None
    try:
        for key,value in wanted.items():
            if not _pdf_equal(getattr(settings,key),value):
                try:setattr(settings,key,value)
                except Exception as exc:raise RuntimeError(f'PDF_SETTING_UNSUPPORTED: {key}={value!r}: {exc}') from exc
        applied={key:getattr(settings,key) for key in wanted}
        mismatched={key:{'requested':wanted[key],'actual':applied[key]} for key in wanted if not _pdf_equal(applied[key],wanted[key])}
        if mismatched:raise RuntimeError(f'PDF_SETTINGS_READBACK_FAILED: {mismatched}')
        doc.PublishToPDF(str(path))
        result={'path':str(path),'file_size':_verify_exported(path),'applied_settings':applied,
            'bleed_mm':float(bleed_mm),'pdfx_version':pdfx_version,
            'color_profile_selector':color_profile or 'inherited_from_document',
            'effective_profile_settings':{key:getattr(settings,key) for key in ('UseColorProfile','ColorProfile')},
            'text_as_curves':bool(text_as_curves),
            'certification':'NATIVE_SETTINGS_READBACK_ONLY; independent PDF/X preflight required'}
    except BaseException as exc:failure=exc
    restore_errors=[]
    reset_legacy=before.get('pdfVersion')==0 and not _pdf_equal(settings.pdfVersion,0)
    if reset_legacy:
        # v21 exposes zero for an uninitialised/default compatibility state, but
        # its version setter coerces zero to one. Native Reset restores zero;
        # every captured writable preference is then restored and checked.
        try:settings.Reset()
        except Exception as exc:restore_errors.append(f'legacy Reset: {type(exc).__name__}')
    # Restore version first because it can constrain or reset other options.
    for key,value in before.items():
        try:
            if not _pdf_equal(getattr(settings,key),value):setattr(settings,key,value)
        except Exception as exc:restore_errors.append(f'{key}: restore setter failed ({type(exc).__name__})')
    # Restoring another option can switch Corel's compatibility selector. Reapply
    # the original version last, then verify every captured field again. This
    # handles the host coupling without silently accepting an altered setting.
    if 'pdfVersion' in before:
        try:
            if not _pdf_equal(settings.pdfVersion,before['pdfVersion']):settings.pdfVersion=before['pdfVersion']
        except Exception as exc:restore_errors.append(f'pdfVersion final restore: {type(exc).__name__}')
    for key,value in before.items():
        try:
            actual=getattr(settings,key)
            if not _pdf_equal(actual,value):restore_errors.append(f'{key}: restore readback mismatch')
        except Exception as exc:restore_errors.append(f'{key}: restore readback failed ({type(exc).__name__})')
    if restore_errors:raise RuntimeError(f'{failure or "PDF was written"}; PDF_SETTINGS_RESTORE_FAILED: {restore_errors}') from failure
    if failure:raise failure
    result['settings_restored']=True
    result['settings_restored_property_count']=len(before)
    result['settings_restore_method']='native_reset_and_full_property_restore' if reset_legacy else 'property_restore'
    return result


def export_pdf(
    path: str,
    color_profile: str = "",
    bleed: float = 3.0,
    crop_marks: bool = True,
    multi_page: bool = False,
    pdfx_version: str = "",
) -> ToolResult:
    """Export a production PDF with color, bleed, crop-mark, multipage, and PDF/X options."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        result=export_pdf_document(doc,output_path,bleed_mm=bleed,crop_marks=crop_marks,
            multi_page=multi_page,pdfx_version=pdfx_version,color_profile=color_profile)
        result['shapes_count']=shapes_count
        return result

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"PDF exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "PDF export failed"))


def export_dxf(path: str, version: str = "R14", layer_filter: str = "", export_hidden: bool = False) -> ToolResult:
    """Export DXF for laser cutting/engraving with version and layer options."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    dxf_ver = _DXF_VERSION.get(version, 1)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        # Try ExportEx (newer CorelDRAW). X6 often rejects this with COM object error;
        # fall back to basic Export which works silently in automation mode.
        try:
            expflt = doc.ExportEx(output_path, _CDR_DXF, _CDR_CURRENT_PAGE, None, None)
            for attr, val in [("BitmapType", 0), ("TextAsCurves", True),
                              ("Version", dxf_ver), ("Units", 3), ("FillUnmapped", True)]:
                try:
                    setattr(expflt, attr, val)
                except Exception:
                    pass
            if layer_filter:
                filter_layers = [l.strip() for l in layer_filter.split(",") if l.strip()]
                if filter_layers:
                    try:
                        expflt.LayerFilter = ",".join(filter_layers)
                    except Exception:
                        pass
            _finish_export_filter(expflt)
        except Exception:
            doc.Export(output_path, _CDR_DXF, _CDR_CURRENT_PAGE, None, None)
        file_size = _verify_exported(output_path)
        return {
            "path": output_path,
            "version": version,
            "text_as_curves": True,
            "shapes_count": shapes_count,
            "file_size": file_size,
        }

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"DXF exported: {path} (v{version})", **result["result"])
    return ToolResult.fail(result.get("error", "DXF export failed"))


def export_ai(path: str) -> ToolResult:
    """Export Adobe Illustrator format."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        doc.Export(output_path, _CDR_AI, _CDR_CURRENT_PAGE, None, None)
        file_size = _verify_exported(output_path)
        return {"path": output_path, "format": "ai", "shapes_count": shapes_count, "file_size": file_size}

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"AI exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "AI export failed"))


def export_svg(path: str) -> ToolResult:
    """Export SVG vector format."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        doc.Export(output_path, _CDR_SVG, _CDR_CURRENT_PAGE, None, None)
        from core.svg_import import normalize_corel_svg_export
        original = Path(output_path).read_bytes()
        normalized, compatibility = normalize_corel_svg_export(original)
        if normalized != original:
            Path(output_path).write_bytes(normalized)
        file_size = _verify_exported(output_path)
        return {"path": output_path, "format": "svg", "shapes_count": shapes_count,
                "file_size": file_size, **compatibility}

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"SVG exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "SVG export failed"))


def export_png(path: str, dpi: int = 300, width: int = 0, background_transparent: bool = False) -> ToolResult:
    """Export PNG with DPI, width, and transparency options."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        page_w_mm, page_h_mm = _page_size_mm(doc)
        if width > 0 and page_w_mm > 0:
            export_dpi = int(width / (page_w_mm / 25.4))
        else:
            export_dpi = dpi
        export_dpi = max(72, export_dpi)
        if page_w_mm > 0 and page_h_mm > 0:
            pixel_w = max(1, int(page_w_mm / 25.4 * export_dpi))
            pixel_h = max(1, int(page_h_mm / 25.4 * export_dpi))
        else:
            pixel_w = 0
            pixel_h = 0

        exported = False
        try:
            export_area = _page_export_area(conn.app, doc)
            expflt = doc.ExportBitmap(
                output_path,
                _CDR_PNG,
                _CDR_CURRENT_PAGE,
                _CDR_RGB_COLOR_IMAGE,
                pixel_w,
                pixel_h,
                export_dpi,
                export_dpi,
                _CDR_NORMAL_ANTIALIASING,
                False,
                background_transparent,
                True,
                False,
                _CDR_COMPRESSION_NONE,
                None,
                export_area,
            )
            _finish_export_filter(expflt)
            exported = True
        except Exception:
            pass

        if not exported:
            doc.Export(output_path, _CDR_PNG, _CDR_CURRENT_PAGE, None, None)

        file_size = _verify_exported(output_path)
        return {
            "path": output_path,
            "dpi": export_dpi,
            "width_px": pixel_w,
            "height_px": pixel_h,
            "format": "png",
            "shapes_count": shapes_count,
            "file_size": file_size,
        }

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"PNG exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "PNG export failed"))


def export_jpeg(path: str, quality: int = 85, dpi: int = 300) -> ToolResult:
    """Export JPEG with quality and resolution options."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        page_w_mm, page_h_mm = _page_size_mm(doc)
        if page_w_mm > 0 and page_h_mm > 0:
            pixel_w = max(1, int(page_w_mm / 25.4 * dpi))
            pixel_h = max(1, int(page_h_mm / 25.4 * dpi))
        else:
            pixel_w = 0
            pixel_h = 0

        exported = False
        try:
            export_area = _page_export_area(conn.app, doc)
            expflt = doc.ExportBitmap(
                output_path,
                _CDR_JPEG,
                _CDR_CURRENT_PAGE,
                _CDR_RGB_COLOR_IMAGE,
                pixel_w,
                pixel_h,
                dpi,
                dpi,
                _CDR_NORMAL_ANTIALIASING,
                False,
                False,
                True,
                False,
                _CDR_COMPRESSION_NONE,
                None,
                export_area,
            )
            # Set JPEG quality (0-100)
            try:
                expflt.JPEGQuality = quality
            except Exception:
                pass
            _finish_export_filter(expflt)
            exported = True
        except Exception:
            pass

        if not exported:
            doc.Export(output_path, _CDR_JPEG, _CDR_CURRENT_PAGE, None, None)

        file_size = _verify_exported(output_path)
        return {
            "path": output_path,
            "quality": quality,
            "dpi": dpi,
            "width_px": pixel_w,
            "height_px": pixel_h,
            "format": "jpeg",
            "shapes_count": shapes_count,
            "file_size": file_size,
        }

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"JPEG exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "JPEG export failed"))


def export_preview_png(path: str, width: int = 800, width_px: int = 0, region_mm: dict | None = None) -> ToolResult:
    """Export a low-resolution PNG preview for visual inspection."""
    if width_px > 0:
        width = width_px
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")
    output_path = _ensure_dir(path)

    def _export():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        shapes_count = _prepare_current_page_export(doc)
        page_w_mm, page_h_mm = _page_size_mm(doc)
        export_area = _page_export_area(conn.app, doc)
        if region_mm is not None:
            from core.contracts import Bounds
            region = Bounds.model_validate(region_mm)
            if region.x < 0 or region.y < 0 or region.x + region.width > page_w_mm + 0.001 or region.y + region.height > page_h_mm + 0.001:
                raise ValueError('Preview region must lie within the bound page')
            geometry = PageGeometry.read(doc, doc.ActivePage)
            left, top = geometry.point(region.x, region.y)
            export_area = conn.app.CreateRect(left, top-region.height/geometry.factor,
                region.width/geometry.factor, region.height/geometry.factor)
            page_w_mm, page_h_mm = region.width, region.height
        if page_w_mm > 0:
            export_dpi = int(width / (page_w_mm / 25.4))
        else:
            export_dpi = 72
        export_dpi = max(1, min(export_dpi, 1200 if region_mm is not None else 300))
        if page_w_mm > 0 and page_h_mm > 0:
            pixel_w = max(1, int(page_w_mm / 25.4 * export_dpi))
            pixel_h = max(1, int(page_h_mm / 25.4 * export_dpi))
        else:
            pixel_w = width
            pixel_h = 0

        exported = False
        try:
            expflt = doc.ExportBitmap(
                output_path,
                _CDR_PNG,
                _CDR_CURRENT_PAGE,
                _CDR_RGB_COLOR_IMAGE,
                pixel_w,
                pixel_h,
                export_dpi,
                export_dpi,
                _CDR_NORMAL_ANTIALIASING,
                False,
                False,
                True,
                False,
                _CDR_COMPRESSION_NONE,
                None,
                export_area,
            )
            _finish_export_filter(expflt)
            exported = True
        except Exception:
            pass

        if not exported:
            from core.blank_preview import render_empty_page
            blank=render_empty_page(doc,lambda:export_preview_png(
                output_path,width_px=width,region_mm=region_mm))
            if blank is not None:return blank
            if region_mm is not None:
                raise RuntimeError('Native region preview failed; refusing a full-page substitute')
            doc.Export(output_path, _CDR_PNG, _CDR_CURRENT_PAGE, None, None)

        file_size = _verify_exported(output_path)
        return {
            "path": output_path,
            "width_px": width,
            "actual_width_px": pixel_w,
            "actual_height_px": pixel_h,
            "dpi": export_dpi,
            "region_mm": region_mm,
            "shapes_count": shapes_count,
            "file_size": file_size,
        }

    result = conn.safe_call(_export, timeout=operation_timeout())
    if result["success"]:
        return ToolResult.ok(f"Preview exported: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "Preview export failed"))


def batch_export(pages: str, format: str, output_dir: str) -> ToolResult:
    """Export selected pages; pages accepts lists, ranges, or all."""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW is not connected")

    format = format.lower()

    def _batch():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("No document is open in CorelDRAW")
        _ensure_dir(os.path.join(output_dir, "dummy.txt"))

        all_pages = list(doc.Pages)
        if pages.strip().lower() == "all":
            selected_pages = all_pages
        elif "-" in pages:
            start, end = [int(p.strip()) for p in pages.split("-")]
            selected_pages = [p for p in all_pages if start <= p.Index <= end]
        else:
            indices = [int(p.strip()) for p in pages.split(",") if p.strip()]
            selected_pages = []
            for p in all_pages:
                if p.Index in indices:
                    selected_pages.append(p)

        results = []
        doc_name = doc.FileName or "Untitled"
        base = os.path.splitext(doc_name)[0] if doc_name else "output"

        for page in selected_pages:
            page.Activate()
            ext = format if format != "ai" else "ai"
            out_path = os.path.join(output_dir, f"{base}_p{page.Index}.{ext}")
            try:
                _prepare_current_page_export(doc)
                if format == "pdf":
                    try:
                        doc.PDFSettings.PublishRange = _PDF_CURRENT_PAGE
                        doc.PDFSettings.PageRange = str(page.Index)
                    except Exception:
                        pass
                    doc.PublishToPDF(out_path)
                elif format == "dxf":
                    try:
                        expflt = doc.ExportEx(out_path, _CDR_DXF, _CDR_CURRENT_PAGE, None, None)
                        expflt.BitmapType = 0
                        expflt.TextAsCurves = True
                        expflt.Version = 1
                        expflt.Units = 3
                        _finish_export_filter(expflt)
                    except Exception:
                        doc.Export(out_path, _CDR_DXF, _CDR_CURRENT_PAGE, None, None)
                elif format == "png":
                    page_w_mm, page_h_mm = _page_size_mm(doc)
                    if page_w_mm > 0 and page_h_mm > 0:
                        pixel_w = max(1, int(page_w_mm / 25.4 * 150))
                        pixel_h = max(1, int(page_h_mm / 25.4 * 150))
                    else:
                        pixel_w = 0
                        pixel_h = 0
                    export_area = _page_export_area(conn.app, doc)
                    expflt = doc.ExportBitmap(
                        out_path,
                        _CDR_PNG,
                        _CDR_CURRENT_PAGE,
                        _CDR_RGB_COLOR_IMAGE,
                        pixel_w,
                        pixel_h,
                        150,
                        150,
                        _CDR_NORMAL_ANTIALIASING,
                        False,
                        False,
                        True,
                        False,
                        _CDR_COMPRESSION_NONE,
                        None,
                        export_area,
                    )
                    _finish_export_filter(expflt)
                elif format == "svg":
                    doc.Export(out_path, _CDR_SVG, _CDR_CURRENT_PAGE, None, None)
                else:
                    raise ValueError(f"Unsupported export format: {format}")
                _verify_exported(out_path)
                results.append({"page": page.Index, "path": out_path, "status": "success"})
            except Exception as e:
                results.append({"page": page.Index, "path": out_path, "status": "failed", "error": str(e)})

        return {"format": format, "total": len(results), "results": results}

    result = conn.safe_call(_batch, timeout=operation_timeout())
    if result["success"]:
        r = result["result"]
        succeeded = sum(1 for x in r["results"] if x["status"] == "success")
        return ToolResult.ok(f"Batch export completed: {succeeded}/{r['total']} succeeded", **r)
    return ToolResult.fail(result.get("error", "Batch export failed"))
