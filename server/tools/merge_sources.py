"""Digests, preview and source stamps."""
import hashlib
import json
import os
from pathlib import Path
from core.data_merge import plan_csv_merge_streaming
from core.models import ToolResult
from core.verification import reopened_content
from core.named_style_readback import canonical_color_references


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(',',':')).encode('utf8')).hexdigest()


def _content(state,contract_version=None):
    version=state.get('readback_contract_version',1) if contract_version is None else contract_version
    if type(version) is not int or version not in (1,2,3,4):
        raise ValueError('Unsupported merge readback contract version')
    actual=state.get('readback_contract_version',1)
    if actual in (3,4) and not isinstance(state.get('style_sheet'),dict):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH: missing stylesheet coverage')
    if version in (3,4):
        if actual!=version:raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH')
        return _digest(canonical_color_references(reopened_content(state)))
    if version==2 and actual not in (2,3,4):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH')
    if actual in (3,4) and any(ref['path']==[] for page in [*state['pages'],*([state['master_page']] if state.get('master_page') else [])]
                        for shape in page['shapes'] for ref in shape.get('style_links',[])):
        raise RuntimeError('DATA_MERGE_READBACK_CONTRACT_MISMATCH: legacy style-set checkpoints require the native legacy reader')
    # Persisted v1/v2 checkpoints retain their original exact hash contract.
    # Project only the new style coverage away; no document or record is rewritten.
    def shapes(rows):
        return [{k:v for k,v in shape.items() if k!='style_links'} for shape in rows]
    def page(row):
        return {**{k:v for k,v in row.items() if k!='all_layers'},'shapes':shapes(row.get('shapes',[]))}
    state={k:v for k,v in state.items() if k!='style_sheet'}
    state['pages']=[page(row) for row in state['pages']]
    if state.get('master_page') is not None:state['master_page']=page(state['master_page'])
    if 'symbol_library' in state:
        state['symbol_library']=[{**row,**({'definition_shapes':shapes(row['definition_shapes'])}
            if row.get('definition_shapes') is not None else {})} for row in state['symbol_library']]
    if version==1:
        # Old saved checkpoints cover the original page/object contract. New
        # records include the added native background/master-layer protection.
        state={k:v for k,v in state.items() if k not in {'readback_contract_version','master_page'}}
        state['pages']=[{k:v for k,v in page.items() if k not in {'background','master_layers','master_projection_offset_mm','master_shape_ids'}}
                        for page in state['pages']]
        for page in state['pages']:
            page['layers']=[{k:v for k,v in layer.items() if k not in {'master','special'}}
                            for layer in page.get('layers',[])]
    else:state['readback_contract_version']=2
    return _digest(reopened_content(state))


def _need(result):
    if not result.success:raise RuntimeError(f'{result.code}: {result.error}')
    return result.data


def _source_paths(template_path, data_path):
    template=Path(template_path).expanduser();data=Path(data_path).expanduser()
    if not template.is_absolute() or not data.is_absolute():raise ValueError('Use absolute template and CSV paths')
    template=template.resolve(strict=True);data=data.resolve(strict=True)
    if template.suffix.lower()!='.cdr' or data.suffix.lower()!='.csv':
        raise ValueError('A saved .cdr template and .csv source are required')
    return template, data


def _inputs(template_path,data_path,field_map,filename_column,encoding: str = "utf-8",*,preview_records=3):
    template, data = _source_paths(template_path, data_path)
    plan=plan_csv_merge_streaming(data,field_map,filename_column,preview_records=preview_records,encoding=encoding)
    return template,data,_sha(template),plan['source_sha256'],plan


def plan_data_merge(template_path:str,data_path:str,field_map:dict[str,list[dict]],
                    filename_column:str,preview_records:int=3,encoding: str = "utf-8")->ToolResult:
    """Plan named-text replacements from a saved CDR and a strictly decoded CSV."""
    try:
        if not 0<=preview_records<=50:raise ValueError('preview_records must be 0..50')
        template,data,th,dh,plan=_inputs(template_path,data_path,field_map,filename_column,encoding,
                                        preview_records=preview_records)
        return ToolResult.ok('CSV merge planned; native targets are preflighted on an isolated copy when executed',
            template_path=str(template),data_path=str(data),template_sha256=th,data_sha256=dh,encoding=encoding,
            record_count=plan['record_count'],columns=plan['columns'], source_sha256=dh,
            records_digest_sha256=plan['records_digest_sha256'],plan_identity_sha256=plan['plan_identity_sha256'],
            records=plan['records'],records_omitted=max(0,plan['record_count']-preview_records))
    except Exception as exc:return ToolResult.fail(str(exc),code='DATA_MERGE_PLAN_FAILED')


def _source_stamp(path):
    stat = path.stat()
    change = stat.st_ctime_ns
    if os.name == "nt":
        # Windows st_ctime is creation time. FILE_BASIC_INFO.ChangeTime also
        # changes on a same-length rewrite followed by restoring LastWriteTime.
        import ctypes
        import msvcrt
        with path.open("rb") as source:
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(source.fileno()))
            info = (ctypes.c_int64 * 5)()
            if not ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 0, info, ctypes.sizeof(info)):
                raise ctypes.WinError()
            change = info[3]
    return stat.st_size, stat.st_mtime_ns, stat.st_ino, change


def _guard_sources(stamps, hashes):
    for path, previous in stamps.items():
        try:
            current = _source_stamp(path)
            if current != previous:
                if _sha(path) != hashes[path]:
                    raise RuntimeError("DATA_MERGE_SOURCE_CHANGED: inputs changed during the batch")
                stamps[path] = current
        except OSError as exc:
            raise RuntimeError("DATA_MERGE_SOURCE_CHANGED: source unavailable") from exc
