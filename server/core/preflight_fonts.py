"""Glyph probes, substitutions and missing fonts."""
from __future__ import annotations
import typing
from core.preflight_inputs import CDR_TEXT_SHAPE


def _extract_runs(text_shapes):
    extracted_runs: list[dict[str, typing.Any]] = []
    total_characters = 0
    missing_font_evidence_count = 0

    for s in text_shapes:
        sid = str(s.get("shape_id") or "")
        page = s.get("page")
        parent_path = s.get("parent_path", [])

        runs = s.get("text_runs")
        if isinstance(runs, list) and runs:
            rows, count, missing = _shape_runs(s, runs, sid, page, parent_path)
            extracted_runs.extend(rows)
            total_characters += count
            missing_font_evidence_count += missing
        else:
            font = None
            if isinstance(s.get("text_style"), dict):
                font = s["text_style"].get("Font") or s["text_style"].get("font")
            if not font:
                font = s.get("font") or s.get("font_name")
            text = str(s.get("text") if s.get("text") is not None else s.get("story") or "")
            extracted_runs.append({
                "font": font,
                "text": text,
                "shape_id": sid,
                "page": page,
                "parent_path": parent_path,
            })
            total_characters += len(text)
            if not font and text:
                missing_font_evidence_count += 1
    return extracted_runs, total_characters, missing_font_evidence_count


def _shape_runs(s, runs, sid, page, parent_path):
    extracted_runs = []
    total_characters = missing_font_evidence_count = 0
    run_texts = []
    for r in runs:
        if not isinstance(r, dict):
            missing_font_evidence_count += 1
            continue
        font = r.get("font") or r.get("Font") or r.get("font_name")
        if not font and isinstance(s.get("text_style"), dict):
            font = s["text_style"].get("Font") or s["text_style"].get("font")
        text = str(r.get("text") if r.get("text") is not None else r.get("Text") or r.get("content") or "")
        run_texts.append(text)
        extracted_runs.append({
            "font": font,
            "text": text,
            "shape_id": sid,
            "page": page,
            "parent_path": parent_path,
        })
        total_characters += len(text)
        if not font and text:
            missing_font_evidence_count += 1
    story = s.get("text")
    if isinstance(story, str) and "".join(run_texts) != story:
        missing_font_evidence_count += 1
        total_characters += max(0, len(story)-sum(map(len, run_texts)))
    return extracted_runs, total_characters, missing_font_evidence_count


def _probe_evidence(run, probe_result, exc, findings):
    font = run["font"]
    text = run["text"]
    sid = run["shape_id"]
    page = run["page"]
    parent_path = run["parent_path"]
    if exc is not None:
        findings.append({
            "level": "incomplete",
            "code": "font_probe_failed",
            "font": font,
            "shape_id": sid,
            "page": page,
            "parent_path": parent_path,
            "error_type": type(exc).__name__,
            "message": f"Font probe failed for font '{font}' on shape {sid} (page {page}): {exc}",
        })
        return False

    if not isinstance(probe_result, dict):
        findings.append({
            "level": "incomplete",
            "code": "font_probe_invalid_result",
            "font": font,
            "shape_id": sid,
            "page": page,
            "message": f"Font probe returned non-dict result for font '{font}' on shape {sid}",
        })
        return False

    if probe_result.get("status") == "not_verified_off_windows":
        findings.append({
            "level": "incomplete",
            "code": "font_not_verified_off_windows",
            "font": font,
            "shape_id": sid,
            "page": page,
            "message": f"Font '{font}' glyph coverage not verified off-Windows",
        })
        return False

    glyphs = probe_result.get("missing_glyphs")
    if (probe_result.get("status") not in (None, "pass", "ok", "verified")
            or not isinstance(probe_result.get("resolved_font"), str) or not probe_result["resolved_font"].strip()
            or not isinstance(glyphs, list) or any(not isinstance(c, str) or len(c) != 1 for c in glyphs)
            or ("checked_characters" in probe_result and
                probe_result["checked_characters"] != len(text.replace("\r", "").replace("\n", "").replace("\t", "")))):
        findings.append({"level": "incomplete", "code": "font_probe_incomplete", "font": font,
                         "shape_id": sid, "page": page,
                         "message": "Font probe did not return complete supported glyph evidence"})
        return False
    return True


def _glyph_findings(run, probe_result, strict_font_substitution, findings):
    has_error = False
    missing_glyphs_count = 0
    font = run["font"]
    sid = run["shape_id"]
    page = run["page"]
    parent_path = run["parent_path"]
    requested_font = probe_result.get("requested_font") or font
    resolved_font = probe_result.get("resolved_font")
    if resolved_font and str(resolved_font).strip().casefold() != str(requested_font).strip().casefold():
        reject = strict_font_substitution and probe_result.get("substitution_approved") is not True
        has_error |= reject
        findings.append({
            "level": "error" if reject else "warning",
            "code": "substitution_or_alias",
            "font": requested_font,
            "resolved_font": resolved_font,
            "shape_id": sid,
            "page": page,
            "parent_path": parent_path,
            "message": (
                f"Font '{requested_font}' resolved to '{resolved_font}' on shape {sid} (page {page}); "
                "treated as possible localized alias or system substitution"
            ),
        })

    missing_glyphs = probe_result.get("missing_glyphs") or []
    if missing_glyphs:
        has_error = True
        missing_glyphs_count += len(missing_glyphs)
        codepoints = [f"U+{ord(c):04X}" for c in missing_glyphs]
        findings.append({
            "level": "error",
            "code": "missing_glyphs",
            "font": requested_font,
            "resolved_font": resolved_font,
            "shape_id": sid,
            "page": page,
            "parent_path": parent_path,
            "missing_glyphs": list(missing_glyphs),
            "codepoints": codepoints,
            "message": (
                f"Shape {sid} on page {page} has missing glyphs for font '{requested_font}': "
                f"{', '.join(codepoints)}"
            ),
        })
    return has_error, missing_glyphs_count


def _probe_runs(extracted_runs, font_probe, strict_font_substitution, missing_font_evidence_count, findings):
    probe_cache: dict[tuple[str, str], tuple[typing.Any, Exception | None]] = {}
    has_error = False
    has_incomplete = (missing_font_evidence_count > 0)
    missing_glyphs_count = 0

    for run in extracted_runs:
        font = run["font"]
        text = run["text"]
        if not font or not text:
            continue

        cache_key = (font, text)
        if cache_key in probe_cache:
            probe_result, exc = probe_cache[cache_key]
        else:
            try:
                probe_result = font_probe(font, text)
                exc = None
            except Exception as e:
                probe_result = None
                exc = e
            probe_cache[cache_key] = (probe_result, exc)
        if not _probe_evidence(run, probe_result, exc, findings):
            has_incomplete = True
            continue
        error, missing = _glyph_findings(run, probe_result, strict_font_substitution, findings)
        has_error |= error
        missing_glyphs_count += missing
    if has_error:
        status = "fail"
    elif has_incomplete:
        status = "incomplete"
    else:
        status = "pass"
    return status, missing_glyphs_count


def _check_fonts_and_glyphs(
    all_shapes: list[dict[str, typing.Any]],
    font_probe: typing.Callable[[str, str], dict[str, typing.Any]] | None,
    strict_font_substitution: bool = False,
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Inspect fonts, character runs, and probe glyph coverage."""
    findings: list[dict[str, typing.Any]] = []
    text_shapes: list[dict[str, typing.Any]] = []

    for s in all_shapes:
        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_TEXT_SHAPE or stype == "text" or "text_runs" in s or "text" in s:
            text_shapes.append(s)
    extracted_runs, total_characters, missing_font_evidence_count = _extract_runs(text_shapes)
    if not text_shapes or (total_characters == 0 and missing_font_evidence_count == 0):
        return {
            "status": "not_applicable",
            "total_text_shapes": len(text_shapes),
            "total_characters": total_characters,
            "fonts_used": [],
            "missing_glyphs_count": 0,
        }, findings

    fonts_used = sorted(list({r["font"] for r in extracted_runs if r["font"]}))

    if missing_font_evidence_count > 0:
        findings.append({
            "level": "incomplete",
            "code": "missing_font_evidence",
            "count": missing_font_evidence_count,
            "message": f"{missing_font_evidence_count} text run(s) have text characters but missing font specification",
        })

    if font_probe is None:
        findings.append({
            "level": "info",
            "code": "font_probe_not_provided",
            "message": "font_probe callback was not provided; font installation and glyph coverage not verified",
        })
        return {
            "status": "incomplete",
            "total_text_shapes": len(text_shapes),
            "total_characters": total_characters,
            "fonts_used": fonts_used,
            "probe_executed": False,
            "missing_glyphs_count": 0,
        }, findings
    status, missing_glyphs_count = _probe_runs(
        extracted_runs, font_probe, strict_font_substitution, missing_font_evidence_count, findings)
    report = {
        "status": status,
        "total_text_shapes": len(text_shapes),
        "total_characters": total_characters,
        "fonts_used": fonts_used,
        "probe_executed": True,
        "missing_glyphs_count": missing_glyphs_count,
    }
    return report, findings
