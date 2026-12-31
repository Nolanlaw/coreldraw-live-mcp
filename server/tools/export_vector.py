# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""DXF, AI and SVG."""

from core.models import ToolResult
from tools.export_io import (
    _CDR_DXF, _CDR_AI, _CDR_SVG, _CDR_CURRENT_PAGE, _DXF_VERSION, _run_export, _write_export,
)


def _basic_export(doc, path, fmt, filter_id):
    def write(fresh):
        doc.Export(fresh, filter_id, _CDR_CURRENT_PAGE, None, None)
    return _write_export(doc, path, fmt, write)


def _dxf(doc, path, version, layer_filter, export_hidden):
    if version not in _DXF_VERSION:
        raise ValueError(f"Unsupported DXF version: {version}")
    requested = {"BitmapType": 0, "TextAsCurves": True, "Version": _DXF_VERSION[version],
                 "Units": 3, "FillUnmapped": True}
    if layer_filter:
        requested["LayerFilter"] = ",".join(item.strip() for item in layer_filter.split(",") if item.strip())
    if export_hidden:
        requested["ExportHidden"] = True

    def write(fresh):
        try:
            flt = doc.ExportEx(fresh, _CDR_DXF, _CDR_CURRENT_PAGE, None, None)
            unapplied = []
            for key, value in requested.items():
                try:
                    setattr(flt, key, value)
                    if getattr(flt, key) != value:
                        unapplied.append(key)
                except Exception:
                    unapplied.append(key)
            flt.Finish()
            return {"unapplied_settings": unapplied, "fallback": False}
        except Exception as exc:
            raise _FilterFailed(str(exc)) from exc

    try:
        result = _write_export(doc, path, "dxf", write)
    except _FilterFailed:
        result = _basic_export(doc, path, "dxf", _CDR_DXF)
        result.update(fallback=True, unapplied_settings=list(requested))
    failed = result["unapplied_settings"]
    actual = {"AC1009": "R12", "AC1014": "R14", "AC1015": "R2000", "AC1018": "R2004"}.get(
        result.get("acad_version"))
    if result.get("acad_version") and actual != version and "Version" not in failed:
        failed.append("Version")
    if result.get("insunits") not in (None, 4) and "Units" not in failed:
        failed.append("Units")
    result.update(requested_version=version, version=actual or (None if "Version" in failed else version),
                  text_as_curves=None if "TextAsCurves" in failed else True,
                  degraded=bool(failed), fallback_used=result["fallback"])
    return result


class _FilterFailed(RuntimeError):
    """Only a native filter failure may retry through the basic export API."""


def export_dxf(path: str, version: str = "R14", layer_filter: str = "", export_hidden: bool = False,
               *, doc=None, page=None) -> ToolResult:
    """Export DXF and report missing filter options and observed header values."""
    return _run_export(doc, page, lambda bound, target: _dxf(bound, path, version, layer_filter, export_hidden))


def export_ai(path: str, *, doc=None, page=None) -> ToolResult:
    """Export Adobe Illustrator format."""
    return _run_export(doc, page, lambda bound, target: _basic_export(bound, path, "ai", _CDR_AI))


def export_svg(path: str, *, doc=None, page=None) -> ToolResult:
    """Export SVG vector format."""
    return _run_export(doc, page, lambda bound, target: _basic_export(bound, path, "svg", _CDR_SVG))
