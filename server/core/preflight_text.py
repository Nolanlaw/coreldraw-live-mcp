"""Overflow and frame evidence."""
from __future__ import annotations
import typing
from core.preflight_inputs import CDR_TEXT_SHAPE


def _check_text_overflow(
    all_shapes: list[dict[str, typing.Any]],
) -> tuple[dict[str, typing.Any], list[dict[str, typing.Any]]]:
    """Check text overflow state on all text shapes, including linked and empty frames."""
    findings: list[dict[str, typing.Any]] = []
    text_shapes: list[dict[str, typing.Any]] = []

    for s in all_shapes:
        kind = s.get("native_type")
        stype = str(s.get("type") or "").lower()
        if kind == CDR_TEXT_SHAPE or stype == "text" or "text_overflow" in s:
            text_shapes.append(s)

    if not text_shapes:
        return {
            "status": "not_applicable",
            "total_text_shapes": 0,
            "overflow_count": 0,
            "unverified_count": 0,
            "overflow_items": [],
        }, findings

    overflow_items: list[dict[str, typing.Any]] = []
    unverified_items: list[dict[str, typing.Any]] = []

    for s in text_shapes:
        sid = str(s.get("shape_id") or "")
        page = s.get("page")
        name = str(s.get("name") or "")
        parent_path = s.get("parent_path", [])
        text_content = str(s.get("text") if s.get("text") is not None else s.get("story") or "")
        preview = text_content[:50] if text_content else ""

        if s.get("text_overflow") is not True and s.get("text_overflow") is not False:
            unverified_items.append({
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
            })
            findings.append({
                "level": "incomplete",
                "code": "text_overflow_unverified",
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "message": f"Text shape {sid} on page {page} has missing or unknown text_overflow evidence",
            })
        elif s["text_overflow"] is True:
            overflow_items.append({
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "content_preview": preview,
            })
            findings.append({
                "level": "error",
                "code": "text_overflow",
                "shape_id": sid,
                "page": page,
                "name": name,
                "parent_path": parent_path,
                "content_preview": preview,
                "message": f"Text shape {sid} on page {page} has reported paragraph text overflow",
            })
        else:
            # Explicit False
            pass

    if overflow_items:
        status = "fail"
    elif unverified_items:
        status = "incomplete"
    else:
        status = "pass"

    report = {
        "status": status,
        "total_text_shapes": len(text_shapes),
        "overflow_count": len(overflow_items),
        "unverified_count": len(unverified_items),
        "overflow_items": overflow_items,
    }
    return report, findings
