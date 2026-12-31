"""Resume, execution and failure reporting."""
from contextlib import closing
import json
import sqlite3
import re
from pathlib import Path
from core.data_merge import iter_csv_merge_records, plan_csv_merge_streaming
from core.models import ToolResult
from tools import live
from tools.merge_sources import _sha, _source_paths, plan_data_merge, _source_stamp, _guard_sources
from tools.merge_store import _MergeCheckpointStore, _write_manifest, _job_lock
from tools.merge_record import _record, _reconcile, _release_copy


def _process_rows(store, manifest, manifest_path, plan, records, stamps, hashes, workdir, timeout, completed):
    output = manifest_path.parent
    template = Path(manifest["template_path"])
    th = manifest["template_sha256"]
    outputs = []
    # Both iterators are lazy. Preflight all values once on the first
    # isolated copy, and never open either iterator for completed jobs.
    with closing(records()) as source, closing(records()) as checks:
        preflight = {**plan, "records": checks}
        for number in range(1, plan['record_count'] + 1):
            row = store.row(number)
            record = None if completed else next(source, None)
            _guard_sources(stamps, hashes)
            path = output / row['filename']
            if row['status'] == 'verified':
                if not path.is_file() or _sha(path) != row['sha256']:
                    raise RuntimeError('DATA_MERGE_OUTPUT_CHANGED: ' + str(path))
            elif (record is None or record['row_number'] != row['row_number']
                  or record['record_sha256'] != row['record_sha256'] or record['filename'] != row['filename']):
                raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: CSV record changed')
            elif path.exists() or row["status"] == "ready_to_save":
                _reconcile(path, row, record, store, workdir, timeout)
            elif row["status"] == "editing":
                raise RuntimeError("DATA_MERGE_RECOVERY_REQUIRED: reconcile the recorded edits before retrying")
            else:
                if row.get('session_id'):
                    raise RuntimeError('DATA_MERGE_RECOVERY_REQUIRED: reconcile the recorded '
                                       'native session before replaying this record')
                store.current = row
                try:
                    _record(template, th, path, record, row, manifest, manifest_path,
                            workdir, timeout, preflight)
                    preflight = None
                finally:
                    store.current = None
                    store.save(row)
            if row['status'] != 'verified':
                raise RuntimeError('DATA_MERGE_READBACK_FAILED: output not verified')
            if row.get("working_copy"):
                _release_copy(store, row, workdir, th)
            outputs.append(dict(row_number=number, path=str(path), sha256=row['sha256']))
    return outputs


def merge_csv_records(template_path:str,data_path:str,field_map:dict[str,list[dict]],filename_column:str,
                      output_dir:str,request_id:str,expected_template_sha256:str,expected_data_sha256:str,
                      timeout_seconds:float|None=None,encoding: str = "utf-8")->ToolResult:
    """Generate editable CDR variants, verify every saved file, and resume the same request.

    Obtain the input hashes from plan_data_merge. The original template is never
    opened or edited. Completed outputs are reused only while their bytes match;
    a save interrupted before verification is checked without repeating its edit.
    """
    manifest_path = None
    verified = 0
    try:
        timeout = live.operation_timeout(timeout_seconds)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', request_id):
            raise ValueError('request_id must use 1..80 letters/digits/_/-')
        template, data = _source_paths(template_path, data_path)
        stamps = {path: _source_stamp(path) for path in (template, data)}
        plan = plan_csv_merge_streaming(data, field_map, filename_column, preview_records=0, encoding=encoding)
        th, dh = _sha(template), plan["source_sha256"]
        if th != expected_template_sha256 or dh != expected_data_sha256:
            raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: re-plan the changed template/CSV before execution')
        hashes = {template: th, data: dh}
        output = Path(output_dir).expanduser()
        if not output.is_absolute():
            raise ValueError('output_dir must be absolute')
        output = output.resolve()
        live._validated_destination(str(output / 'merge-path-check.cdr'), suffixes={'.cdr'}, overwrite=True)
        output.mkdir(parents=True, exist_ok=True)
        manifest_path = output / f'coreldraw-merge-{request_id}.json'
        checkpoint = output / f'.coreldraw-merge-{request_id}.checkpoint.sqlite3'
        workdir = output / f'.coreldraw-merge-{request_id}-work'
        header = dict(schema="coreldraw-data-merge/v1", request_id=request_id,
                      template_path=str(template), data_path=str(data), template_sha256=th, data_sha256=dh)

        def records():
            return iter_csv_merge_records(data, field_map, filename_column, encoding=encoding)

        with _job_lock(output / f'.coreldraw-merge-{request_id}.lock'), closing(_MergeCheckpointStore(checkpoint)) as store:
            _guard_sources(stamps, hashes)
            with closing(records()) as source:
                manifest, completed = store.prepare(manifest_path, header, plan, source)
            try:
                if not completed:
                    if _sha(data) != dh:
                        raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: inputs changed during the batch')
                    manifest.update(status='running')
                    manifest.pop('error', None)
                    _write_manifest(manifest_path, manifest)
                    workdir.mkdir(exist_ok=True)
                outputs = _process_rows(store, manifest, manifest_path, plan, records, stamps, hashes,
                                        workdir, timeout, completed)
                if (_sha(template), _sha(data)) != (th, dh):
                    raise RuntimeError('DATA_MERGE_SOURCE_CHANGED: inputs changed during the batch')
                if not completed or not manifest_path.exists():
                    manifest.update(status='verified', source_bytes_unchanged=True)
                    _write_manifest(manifest_path, manifest)
                    if workdir.is_dir() and not any(workdir.iterdir()):
                        workdir.rmdir()
                return ToolResult.ok('All CSV variants saved, reopened and verified', manifest_path=str(manifest_path),
                                     record_count=len(outputs), source_bytes_unchanged=True, outputs=outputs)
            except Exception as exc:
                verified = sum(row['status'] == 'verified' for row in store)
                # Publish failures while the OS lock and the WAL connection are live.
                manifest.update(status='failed', error=str(exc))
                _write_manifest(manifest_path, manifest)
                raise
    except Exception as exc:
        return ToolResult.fail(str(exc), code='DATA_MERGE_FAILED', details={
            'manifest_path': str(manifest_path) if manifest_path else None, 'verified_records': verified})
