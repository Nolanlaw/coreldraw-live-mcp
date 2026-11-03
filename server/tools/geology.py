"""Create reviewable native-operation plans from explicit geological data."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.models import ToolResult


def _analyte(value):
    from core.geology.models import AnalyteValue
    if not isinstance(value, dict):
        return AnalyteValue.parse(value)
    data=dict(value)
    if 'raw' in data and 'raw_str' not in data:
        data['raw_str']=data.pop('raw')
    if 'value' not in data and 'raw_str' in data:
        result=AnalyteValue.parse(data.pop('raw_str'))
        if data.keys() - {'unit'}:raise ValueError('Use either raw assay text or explicit assay fields')
        result.unit=data.get('unit')
        return result
    return AnalyteValue(**data)


def build_plan(data):
    """Translate a declared data type into native, validated edit operations."""
    if not isinstance(data,dict):raise ValueError('Geology input must be a JSON object')
    from core.geology.models import (RoseDiagramConfig,StratigraphicColumnConfig,
        StratigraphicUnit,REESeriesConfig,SampleGeochem,StereonetConfig,StructuralFeature)
    from core.geology.rose_diagram import build_rose_diagram_plan
    from core.geology.stratigraphic_column import build_stratigraphic_column_plan
    from core.geology.ree_series import build_ree_series_plan
    from core.geology.stereonet import build_stereonet_plan
    kind=data.get('kind');config=data.get('config',{})
    if not isinstance(config,dict):raise ValueError('config must be an object')
    allowed={'kind','config'}
    if kind=='rose':
        allowed.add('azimuths')
        plan=build_rose_diagram_plan(data['azimuths'],RoseDiagramConfig(**config))
    elif kind=='stratigraphic_column':
        allowed.add('units')
        plan=build_stratigraphic_column_plan([StratigraphicUnit(**u) for u in data['units']],
                                             StratigraphicColumnConfig(**config))
    elif kind in ('ree','spider'):
        allowed.add('samples')
        if 'diagram_type' in config and config['diagram_type']!=kind:
            raise ValueError('kind and diagram_type disagree')
        config={**config,'diagram_type':kind}
        if kind=='spider' and 'reference_model' not in config:
            raise ValueError('Choose the spider reference_model explicitly, for example PM_SM89')
        samples=[]
        for source in data['samples']:
            row=dict(source)
            row['analytes']={element:_analyte(value) for element,value in row['analytes'].items()}
            samples.append(SampleGeochem(**row))
        plan=build_ree_series_plan(samples,REESeriesConfig(**config))
    elif kind=='stereonet':
        allowed.add('features')
        plan=build_stereonet_plan([StructuralFeature(**f) for f in data['features']],StereonetConfig(**config))
    else:
        raise ValueError('kind must be rose, stratigraphic_column, ree, spider or stereonet')
    unknown=set(data)-allowed
    if unknown:raise ValueError('Unknown geology input fields: '+', '.join(sorted(unknown)))
    return plan


def plan_geological_diagram(source_path: str, destination_path: str, overwrite: bool = False) -> ToolResult:
    """Create a reviewable editable CorelDRAW operation file from geological JSON.

    JSON has kind and config. For rose supply azimuths as degrees and choose
    config.azimuth_type directional or axial. For stratigraphic_column supply
    units with unit_id, formation, lithology, top_depth, bottom_depth and
    depth_unit (m/ft). For ree or spider supply samples with sample_id, unit,
    analytes as element/value pairs; '<0.05' means below detection and an
    element may specify {'value': 10, 'unit': 'ppb'}. Select spider's reference
    explicitly, e.g. config.reference_model='PM_SM89'. For stereonet supply
    features with feature_id, feature_type and RHR strike/dip or trend/plunge.
    The full examples are in docs/GEOLOGY.md. Missing/censored values are
    preserved in metadata; graphics and labels remain editable native objects.
    Use the returned SHA256 and batch_size with apply_operation_file; page and
    session selection stay explicit, and creating a plan does not edit CorelDRAW.
    """
    written=[]
    try:
        from tools.live import _validated_destination
        source=Path(source_path).expanduser()
        if not source.is_absolute() or not source.is_file() or source.suffix.lower()!='.json':
            raise ValueError('source_path must be an existing absolute JSON file')
        target=_validated_destination(destination_path,suffixes={'.json'},overwrite=overwrite)
        metadata_path=target.with_name(target.stem+'.metadata.json')
        _validated_destination(str(metadata_path),suffixes={'.json'},overwrite=overwrite)
        if source.resolve() in (target.resolve(),metadata_path.resolve()):
            raise ValueError('A plan cannot overwrite its geological input')
        source_bytes=source.read_bytes()
        data=json.loads(source_bytes.decode('utf-8-sig'))
        plan=build_plan(data)
        operations=plan.flatten_operations()
        encoded=json.dumps(operations,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8')
        digest=hashlib.sha256(encoded).hexdigest()
        metadata={'input_path':str(source.resolve()),'input_sha256':hashlib.sha256(source_bytes).hexdigest(),
            'operations_sha256':digest,'kind':data['kind'],'operation_count':len(operations),
            'batch_size':200,'description':plan.description,'analysis':plan.metadata}
        meta_bytes=json.dumps(metadata,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8')
        target.parent.mkdir(parents=True,exist_ok=True)
        # Keep staging alongside the destination; never create a backup on C:.
        staging=[]
        try:
            for body in (encoded,meta_bytes):
                with NamedTemporaryFile(dir=target.parent,prefix='.geology-',delete=False) as tmp:
                    tmp.write(body);staging.append(Path(tmp.name))
            if not overwrite and (target.exists() or metadata_path.exists()):
                raise FileExistsError('Geological output was created concurrently')
            for destination in (target,metadata_path):
                temporary=staging[0]
                if overwrite:
                    os.replace(temporary,destination)
                elif os.name=='nt':
                    # Windows rename fails atomically when the target exists.
                    os.rename(temporary,destination)
                else:
                    os.link(temporary,destination)
                    temporary.unlink()
                staging.pop(0)
                written.append(str(destination))
        finally:
            for path in staging:path.unlink(missing_ok=True)
        return ToolResult.ok('Geological operation plan prepared',operations_path=str(target),
            metadata_path=str(metadata_path),operations_sha256=digest,operation_count=len(operations),
            batch_size=200,kind=data['kind'],analysis=plan.metadata)
    except ImportError as exc:
        return ToolResult.fail('Geological planning requires the project NumPy dependency: '+str(exc),code='GEOLOGY_DEPENDENCY_MISSING')
    except Exception as exc:
        return ToolResult.fail(str(exc),code='GEOLOGY_PLAN_FAILED',
            details={'written_paths':written} if written else None)
