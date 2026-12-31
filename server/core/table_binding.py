"""Isolated SDK binding and accessors."""
import math
from functools import lru_cache


@lru_cache(maxsize=1)
def _table_class():
    """Generate the installed SDK binding in this project's output, not global gen_py."""
    import hashlib
    import importlib.util
    from tempfile import NamedTemporaryFile
    import sys
    from pathlib import Path
    import pythoncom
    import pywintypes
    from win32com.client import genpy, makepy

    library_id = pywintypes.IID('{D3BDB528-11F5-4B19-A632-544B47C6E000}')
    source = Path(pythoncom.QueryPathOfRegTypeLib(library_id, 1, 0, 0))
    stamp = hashlib.sha256(source.read_bytes() + sys.implementation.cache_tag.encode()
                           + str(genpy.makepy_version).encode()).hexdigest()[:20]
    root = Path(__file__).resolve().parents[2] / 'output' / '.table-binding'
    root.mkdir(parents=True, exist_ok=True)
    generated = root / ('TableToolOM_' + stamp + '.py')
    if not generated.is_file():
        output = NamedTemporaryFile(mode="w", encoding="utf-8", dir=root,
                                    prefix=generated.stem + ".", suffix=".tmp", delete=False)
        temporary = Path(output.name)
        try:
            with output:
                makepy.GenerateFromTypeLibSpec(pythoncom.LoadTypeLib(str(source)),
                                              file=output, bForDemand=False)
            temporary.replace(generated)
        finally:
            temporary.unlink(missing_ok=True)
    spec = importlib.util.spec_from_file_location('_corel_table_' + stamp, generated)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    return module.ITableShape


def table_api(shape, *, typed=False):
    """Use the existing custom IDispatch; no class activation or registration."""
    if int(shape.Type) != 21:
        return None
    custom = shape.Custom
    if str(custom.TypeID) != 'Table':
        return None
    if hasattr(custom, '_oleobj_'):
        if typed:
            binding = _table_class()
            for name in ('TypeID', 'Rows', 'Columns', 'Cells', 'CellSpacingX', 'SeparatedBorders'):
                if custom._oleobj_.GetIDsOfNames(name) != binding._prop_map_get_[name][0]:
                    raise RuntimeError('TABLE_BINDING_MISMATCH: installed interface ' + name)
            return binding(custom._oleobj_)
        from win32com.client.dynamic import DumbDispatch
        return DumbDispatch(custom._oleobj_)
    return custom


def _items(collection):
    return [collection.Item(i) for i in range(1, int(collection.Count) + 1)]


def _mm(value, geo):
    result = float(value) * geo.factor
    if not math.isfinite(result):
        raise RuntimeError('TABLE_READ_FAILED: nonfinite native measurement')
    return round(result, 5)
