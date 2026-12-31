# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""PDF settings snapshot, application and restoration."""

import math
from core.models import ToolResult
from tools.export_io import _run_export, _write_export


def _validate_pdfx(pdfx_version, color_mode, embed_fonts):
    if pdfx_version == "PDFX1a" and (color_mode.lower() == "rgb" or not embed_fonts):
        raise ValueError("PDFX1a requires a non-RGB color mode and embedded fonts")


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


def _snapshot_pdf_settings(settings, required):
    # Use the installed type library to retain all writable PDF preferences,
    # including metadata and passwords. Values stay in this local call only;
    # receipts and errors never include this private snapshot.
    mapped=set(getattr(settings,'_prop_map_get_',{})) & set(getattr(settings,'_prop_map_put_',{}))
    fields=tuple(dict.fromkeys((*_PDF_STATE_FIELDS,*sorted(mapped))))
    before={}
    for key in fields:
        try:before[key]=getattr(settings,key)
        except AttributeError:
            if key in required or key in mapped:raise
    if before.get('pdfVersion')==0 and hasattr(settings,'_oleobj_') and not mapped:
        raise RuntimeError('PDF_SETTINGS_SNAPSHOT_FAILED: legacy version zero requires a complete native property map')
    return before


def _restore_pdf_settings(settings, before):
    restore_errors = []
    reset_legacy = False
    if before.get("pdfVersion") == 0:
        try:
            reset_legacy = not _pdf_equal(settings.pdfVersion, 0)
        except Exception as exc:
            restore_errors.append(f"pdfVersion reset check: {type(exc).__name__}")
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
    if restore_errors:
        raise RuntimeError(f"PDF_SETTINGS_RESTORE_FAILED: {restore_errors}")
    return reset_legacy


def export_pdf_document(doc,path,*,bleed_mm=0.0,crop_marks=False,multi_page=False,
                        pdfx_version='',color_profile='',color_mode='native',
                        text_as_curves=False,embed_fonts=True,complex_fills_as_bitmaps=None,page=None):
    """Publish one explicitly bound document; verify options and restore settings.

    Corel v21 Bleed uses tenth-micron units (0.0001 mm), independent of
    Document.Unit. This conversion is checked against native PDF BleedBox.
    ColorProfile is an enum selecting a document/printer profile, not an ICC name.
    The receipt proves native settings readback; independent PDF/X preflight is
    still required for a production certification claim.
    """
    _validate_pdfx(pdfx_version, color_mode, embed_fonts)
    if not isinstance(bleed_mm,(float,int)) or isinstance(bleed_mm,bool) or not math.isfinite(bleed_mm) or bleed_mm<0:
        raise ValueError('bleed_mm must be finite and nonnegative')
    versions={'PDFX1a':4,'PDFX3':5,'PDFX4':10}
    if pdfx_version and pdfx_version not in versions:raise ValueError('Unsupported PDF/X version')
    modes={'rgb':0,'cmyk':1,'grayscale':2,'native':3}
    if color_mode not in modes:raise ValueError('Unsupported PDF color mode')
    profiles={'':None,'composite':0,'separation':1}
    if color_profile not in profiles:
        raise ValueError('Named ICC profile was not applied: v21 PDFSettings.ColorProfile accepts composite/separation, not an ICC name. Configure and verify the document profile separately.')
    if page is None and not multi_page:
        page = doc.ActivePage
    wanted={'PublishRange':0 if multi_page else 1,'PageRange':'' if multi_page else str(page.Index),
        'ColorMode':modes[color_mode],'IncludeBleed':bleed_mm>0,'Bleed':float(bleed_mm)*10000,
        'CropMarks':bool(crop_marks),'TextAsCurves':bool(text_as_curves),'EmbedFonts':bool(embed_fonts)}
    if pdfx_version:wanted={'pdfVersion':versions[pdfx_version],**wanted}
    if complex_fills_as_bitmaps is not None:
        if not isinstance(complex_fills_as_bitmaps,bool):raise ValueError('complex_fills_as_bitmaps must be boolean or omitted')
        wanted['ComplexFillsAsBitmaps']=complex_fills_as_bitmaps
    if color_profile:wanted.update(UseColorProfile=True,ColorProfile=profiles[color_profile])
    settings=doc.PDFSettings
    before = _snapshot_pdf_settings(settings, {*wanted, "pdfVersion"})
    try:
        for key,value in wanted.items():
            if not _pdf_equal(getattr(settings,key),value):
                try:setattr(settings,key,value)
                except Exception as exc:raise RuntimeError(f'PDF_SETTING_UNSUPPORTED: {key}={value!r}: {exc}') from exc
        applied={key:getattr(settings,key) for key in wanted}
        mismatched={key:{'requested':wanted[key],'actual':applied[key]} for key in wanted if not _pdf_equal(applied[key],wanted[key])}
        if mismatched:raise RuntimeError(f'PDF_SETTINGS_READBACK_FAILED: {mismatched}')
        result = _write_export(doc, path, "pdf", doc.PublishToPDF)
        result.update({'applied_settings':applied,
            'bleed_mm':float(bleed_mm),'pdfx_version':pdfx_version,
            'color_profile_selector':color_profile or 'inherited_from_document',
            'effective_profile_settings':{key:getattr(settings,key) for key in ('UseColorProfile','ColorProfile')},
            'text_as_curves':bool(text_as_curves),
            'certification':'NATIVE_SETTINGS_READBACK_ONLY; independent PDF/X preflight required'})
    finally:
        reset_legacy = _restore_pdf_settings(settings, before)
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
    *,
    color_mode: str = "native",
    embed_fonts: bool = True,
    doc=None,
    page=None,
) -> ToolResult:
    """Export a production PDF with color, bleed, crop-mark, multipage, and PDF/X options."""
    _validate_pdfx(pdfx_version, color_mode, embed_fonts)
    return _run_export(doc, page, lambda bound, target: export_pdf_document(
        bound, path, bleed_mm=bleed, crop_marks=crop_marks, multi_page=multi_page,
        pdfx_version=pdfx_version, color_profile=color_profile, color_mode=color_mode,
        embed_fonts=embed_fonts, page=target))
