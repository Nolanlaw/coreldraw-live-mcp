import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from core.connection import ConnectionConfig, CorelDrawConnection


class FailingThread:
    def __init__(self, error):
        self.error = error
        self.calls = 0
    def call(self, *args, **kwargs):
        self.calls += 1
        raise self.error


class ConnectionRetryTests(unittest.TestCase):
    def connection_with(self, error):
        conn = object.__new__(CorelDrawConnection)
        conn.config = ConnectionConfig(max_retries=3, reconnect_on_failure=True)
        conn._com_thread = FailingThread(error)
        conn.reconnect = lambda: True
        return conn

    def test_non_idempotent_call_is_never_retried(self):
        conn = self.connection_with(RuntimeError("RPC rejected"))
        result = conn.safe_call(lambda: None, idempotent=False)
        self.assertFalse(result["success"])
        self.assertEqual(conn._com_thread.calls, 1)

    @unittest.skipUnless(sys.platform=='win32','Windows COM attachment')
    def test_existing_only_recovers_from_missing_rot_through_same_native_host_without_launch(self):
        app=SimpleNamespace(Version='21.0.0.593',AppWindow=SimpleNamespace(Handle=42))
        mutex=SimpleNamespace(Close=lambda:None)
        events=SimpleNamespace(CreateMutex=lambda *args:mutex,
            WaitForSingleObject=lambda *args:0,WAIT_OBJECT_0=0,WAIT_ABANDONED=128)
        processes=SimpleNamespace(GetWindowThreadProcessId=lambda handle:(1,71))
        conn=object.__new__(CorelDrawConnection)
        conn.config=ConnectionConfig(attach_policy='existing_only',app_name='CorelDRAW.Application.21')
        conn._writer_mutex=None
        conn._com_thread=SimpleNamespace(call=lambda callback:callback())
        with patch.dict(sys.modules,{'win32event':events,'win32process':processes}), \
             patch('core.connection.win32com.client.GetActiveObject',side_effect=RuntimeError('MK_E_UNAVAILABLE')), \
             patch('core.connection.win32com.client.Dispatch',side_effect=AssertionError('Must never activate a class factory')), \
             patch('core.connection.win32com.client.gencache.EnsureDispatch',side_effect=lambda obj:obj), \
             patch('core.connection.load_from_application'), \
             patch('core.native_style_reader.get_native_application',return_value=app,create=True), \
             patch('core.native_style_reader.bind_native_reader',return_value=(None,{'status':'test'})):
            self.assertTrue(conn.connect(),conn.status.last_error)
            self.assertEqual(conn.status.instance_id,'pid:71/hwnd:42')

    def test_timeout_is_never_retried(self):
        conn = self.connection_with(TimeoutError("slow export"))
        result = conn.safe_call(lambda: None, idempotent=True)
        self.assertFalse(result["success"])
        self.assertEqual(conn._com_thread.calls, 1)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows COM attachment')
    def test_corrupt_gen_py_attribute_error_heals_and_retries_once_without_dispatch(self):
        app = SimpleNamespace(Version='21.0.0.593', AppWindow=SimpleNamespace(Handle=42))
        mutex = SimpleNamespace(Close=lambda: None)
        events = SimpleNamespace(
            CreateMutex=lambda *args: mutex,
            WaitForSingleObject=lambda *args: 0,
            WAIT_OBJECT_0=0,
            WAIT_ABANDONED=128,
        )
        processes = SimpleNamespace(GetWindowThreadProcessId=lambda handle: (1, 71))
        conn = object.__new__(CorelDrawConnection)
        conn.config = ConnectionConfig(attach_policy='existing_only', app_name='CorelDRAW.Application.21')
        conn._writer_mutex = None
        conn._com_thread = SimpleNamespace(call=lambda callback: callback())

        ensure_calls = {'n': 0}

        def flaky_ensure(obj):
            ensure_calls['n'] += 1
            if ensure_calls['n'] == 1:
                raise AttributeError("module 'win32com.gen_py.95E23C91' has no attribute 'CLSIDToClassMap'")
            return obj

        with patch.dict(sys.modules, {'win32event': events, 'win32process': processes}), \
             patch('core.connection.win32com.client.GetActiveObject', return_value=app), \
             patch('core.connection.win32com.client.Dispatch', side_effect=AssertionError('Must never call Dispatch')), \
             patch('core.connection.win32com.client.gencache.EnsureDispatch', side_effect=flaky_ensure), \
             patch('core.connection._heal_corrupt_gen_py_cache', return_value=['broken_dir']) as heal_mock, \
             patch('core.connection.load_from_application'), \
             patch('core.native_style_reader.bind_native_reader', return_value=(None, {'status': 'test'})):
            self.assertTrue(conn.connect(), conn.status.last_error)
            self.assertEqual(ensure_calls['n'], 2)
            self.assertEqual(heal_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
