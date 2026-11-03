"""Corel zero coordinates must cross DSH's lossless-JSON boundary."""
import json
import math
from types import SimpleNamespace

from core.effects import read_effects, SHADOW_FIELDS
from core.models import ToolResult
from test_operations import Collection


def test_native_shadow_zero_offset_has_no_negative_zero():
    shadow = SimpleNamespace(**{name: 0 for name in SHADOW_FIELDS})
    shadow.OffsetX = -0.0
    shadow.OffsetY = 0.0
    shadow.Color = None
    shadow.ShadowGroup = SimpleNamespace(StaticID=2)
    source = SimpleNamespace(Effects=Collection([SimpleNamespace(Type=5, DropShadow=shadow)]))
    result = read_effects(source, SimpleNamespace(factor=1.0), lambda value: None)
    assert result[0]['shadow']['offset_mm'] == [0.0, 0.0]
    assert all(math.copysign(1.0, v) == 1.0 for v in result[0]['shadow']['offset_mm'])


def test_historical_receipt_wire_json_normalizes_zero_without_changing_native_record():
    record = {'result': {'after': {'effects': [{'shadow': {'offset_mm': [0.0, -0.0]}}]}},
              'native_style': '{"native-value":"-0.0"}', 'nonzero': [-1.5, 1e-300],
              'flag': False, 'count': 0, 'tuple': (-0.0, 2.0)}
    result = ToolResult.ok('Request receipt', status='committed', result=record)
    wire = json.loads(result.model_dump_json())['data']['result']
    assert math.copysign(1.0, wire['result']['after']['effects'][0]['shadow']['offset_mm'][1]) == 1.0
    assert math.copysign(1.0, wire['tuple'][0]) == 1.0
    assert wire['native_style'] == record['native_style']
    assert wire['nonzero'] == record['nonzero']
    assert wire['flag'] is False and type(wire['count']) is int
    assert math.copysign(1.0, record['result']['after']['effects'][0]['shadow']['offset_mm'][1]) == -1.0
    assert math.copysign(1.0, result.data['result']['tuple'][0]) == -1.0


def test_json_mode_also_normalizes_error_details_and_warning_metadata():
    result = ToolResult(success=False, error='literal -0.0 stays unchanged',
        details={'position': [-0.0, 2.25]}, warnings=[{'offset': -0.0}])
    wire = result.model_dump(mode='json')
    assert math.copysign(1.0, wire['details']['position'][0]) == 1.0
    assert math.copysign(1.0, wire['warnings'][0]['offset']) == 1.0
    assert wire['error'] == 'literal -0.0 stays unchanged'
    assert wire['details']['position'][1] == 2.25
