"""Optional, host-bound read-only CPG acceleration; full COM reads remain available."""
import json
import logging

CLSID = '{8FC00D5F-4969-438F-8649-31CF054D6075}'
BUILD_ID = 'style-reader-v21-x64-r4-20261101'


def validate_host(reader, pid, version):
    actual = {'pid': int(reader.HostProcessId), 'version': str(reader.HostVersion), 'build': str(reader.BuildId)}
    if actual != {'pid': pid, 'version': version, 'build': BUILD_ID}:
        raise RuntimeError(f'Native style reader identity mismatch: {actual}')
    return {'status': 'available', **actual}


def get_native_application(app_name):
    """Attach through the loaded CPG only; never activate a COM class factory."""
    if app_name.casefold() not in {'coreldraw.application','coreldraw.application.21'}:
        raise RuntimeError('The native attachment bridge requires CorelDRAW v21')
    import pythoncom
    import win32com.client
    import win32process
    reader=win32com.client.Dispatch(pythoncom.GetActiveObject(CLSID).QueryInterface(pythoncom.IID_IDispatch))
    app=reader.HostApplication
    pid=win32process.GetWindowThreadProcessId(int(app.AppWindow.Handle))[1]
    validate_host(reader,pid,str(app.Version))
    return app


def bind_native_reader(app):
    """Called on the owning COM STA; never launches or installs a plugin."""
    try:
        import pythoncom
        import win32com.client
        import win32process
        reader = win32com.client.Dispatch(pythoncom.GetActiveObject(CLSID).QueryInterface(pythoncom.IID_IDispatch))
        pid = win32process.GetWindowThreadProcessId(int(app.AppWindow.Handle))[1]
        status = validate_host(reader, pid, str(app.Version))
        reader._FlagAsMethod('ResolveStyle')
        return reader, status
    except Exception as exc:
        return None, {'status': 'unavailable', 'reason': str(exc)}


def read_native_style(style, connection):
    """None requests complete reference fallback; malformed/failed native data is discarded."""
    reader = getattr(connection, 'native_style_reader', None)
    if reader is None:
        return None
    try:
        value = json.loads(str(reader.ResolveStyle(style)))
        if not isinstance(value, dict):
            raise ValueError('Native style result must be a complete JSON object')
        return value
    except Exception as exc:
        connection.native_style_reader = None
        connection.native_style_reader_status = {
            **getattr(connection, 'native_style_reader_status', {}),
            'status': 'reference_fallback', 'reason': str(exc)}
        logging.getLogger(__name__).warning('Native style read failed; using complete reference reader: %s', exc)
        return None
