# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Image analysis and delegation of reviewed file slices."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from .common import ToolResult, _error, _validated_destination
from .prepare import _ReviewedSlice
from .commit import apply_operations


def analyze_reference_image(
    source_path: str, destination_path: str, page_width_mm: float = 210,
    palette_colors: int | None = 16, engine: Literal['none','rapidocr-v6','rapidocr-v4'] = 'rapidocr-v6',
    compare_engine: Literal['none','rapidocr-v6','rapidocr-v4'] = 'none',
    include_regions: bool = True, max_regions: int = 5000, simplify_mm: float = 0,
    text_exclusions: list[list[list[float]]] | None = None, overwrite: bool = False,
) -> ToolResult:
    """Analyze a reference image without changing CorelDRAW or the source file.

    Write complete pixel-cell polygons with true holes, RGBA, OCR quadrilaterals
    and uncertainty to JSON. Coordinates are top-left millimetres. Review the
    source and correct labels/symbols before claiming a complete reconstruction;
    OCR confidence and agreement are not accuracy. Text is excluded from region
    tracing only through explicit reviewed pixel quadrilaterals. Region limits
    return is_truncated and an incomplete count. Raster analysis can use
    engine='none'; OCR engines require extra dependencies and model files described
    in docs/TROUBLESHOOTING.md.
    """
    try:
        from core.image_reconstruction import analyze_image
        source=Path(source_path).expanduser()
        if not source.is_absolute() or not source.is_file():raise ValueError('source_path must be an existing absolute image path')
        destination=_validated_destination(destination_path,suffixes={'.json'},overwrite=overwrite)
        if destination==source.resolve():raise ValueError('Analysis must not overwrite the source')
        result=analyze_image(source,page_width_mm=page_width_mm,palette_colors=palette_colors,
            include_regions=include_regions,engine=engine,compare_engine=compare_engine,
            max_regions=max_regions,simplify_mm=simplify_mm,text_exclusions=text_exclusions)
        encoded=json.dumps(result,ensure_ascii=False,allow_nan=False).encode('utf8')
        destination.parent.mkdir(parents=True,exist_ok=True)
        with destination.open('wb' if overwrite else 'xb') as handle:handle.write(encoded)
        ocr=result.get('ocr') or {}
        return ToolResult.ok('Image analysis saved; source review precedes final reconstruction',
            analysis_path=str(destination),analysis_sha256=hashlib.sha256(encoded).hexdigest(),
            source=result['source'],coordinates=result['coordinates'],palette=result['palette'],
            returned_regions_count=result['returned_regions_count'],is_truncated=result['is_truncated'],
            region_count_complete=result['region_count_complete'],ocr=ocr,
            limitations=result['limitations'])
    except Exception as exc:return _error(exc,'IMAGE_ANALYSIS_FAILED')


def apply_operation_file(
    session_id: str, expected_revision: int, label: str, operations_path: str,
    source_sha256: str, request_id: str, offset: int = 0, count: int = 250,
    page_id: str | None = None, timeout_seconds: float | None = None,
    response_scope: Literal['changed','document'] = 'changed', record_process: bool | None = None,
) -> ToolResult:
    """Apply one explicit slice of a reviewed JSON operation list through apply_operations.

    Hash the exact UTF-8 file bytes, then supply that SHA256 on every batch.
    The same typed validation, document/page identity, revision, preservation,
    journal and native single writer are used. This tool executes no scripts.
    Keep request_id stable on retries and reconcile unknown outcomes first.
    """
    try:
        source=Path(operations_path).expanduser()
        if not source.is_absolute() or source.suffix.lower()!='.json' or not source.is_file():
            raise ValueError('operations_path must be an existing absolute .json file')
        if offset<0 or not 1<=count<=250:raise ValueError('offset must be nonnegative; count must be1..250')
        encoded=source.read_bytes()
        if hashlib.sha256(encoded).hexdigest()!=source_sha256.lower():raise ValueError('Operation file changed; review and hash the current file')
        operations=json.loads(encoded.decode('utf-8-sig'))
        if not isinstance(operations,list) or offset>=len(operations):raise ValueError('File must contain an operation list with the requested offset')
        batch=_ReviewedSlice(operations[offset:offset+count])
        return apply_operations(session_id,expected_revision,label,batch,request_id,page_id=page_id,
            timeout_seconds=timeout_seconds,response_scope=response_scope,record_process=record_process)
    except Exception as exc:return _error(exc,'OPERATION_FILE_FAILED')
