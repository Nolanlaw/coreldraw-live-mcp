"""Regression from actual v21 BW paint, identity, and undo readback."""
import copy
import json
import sys
import struct
from types import SimpleNamespace
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.bitmaps import verify_monochrome_paint,_palette_size_from_bmp,read_image_palette,_native_palette_size,compute_bitmap_digest,BitmapColorMode,ConvertBitmapMode,verify_bitmap_mode
from core.verification import check_patch


def native_case():
    return json.loads((Path(__file__).parent/'fixtures/bitmap_native_monochrome.json').read_text(encoding='utf8'))


def test_monochrome_native_ink_changes_and_every_other_property():
    case=native_case();before,after=case['before_shape'],case['after_shape']
    verify_monochrome_paint(before,after)
    corrupt=copy.deepcopy(after);corrupt['native_styles']['fill']['overprint']='1'
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        verify_monochrome_paint(before,corrupt)
    corrupt=copy.deepcopy(after);corrupt['outline']['color']['CMYKBlack']=99
    with pytest.raises(RuntimeError,match='ink'):
        verify_monochrome_paint(before,corrupt)


def test_replacement_protects_old_identity_contents_and_non_targets():
    case=native_case();old,new=case['before_shape'],case['after_shape']
    protected={**copy.deepcopy(old),'shape_id':'99','name':'protected_bitmap'}
    base={'canvas':{},'native_unit':3,'reference_point':0,'layers':[{'name':old['layer']}]}
    before={**base,'shapes':[old,protected]};after={**base,'shapes':[new,copy.deepcopy(protected)]}
    op={'op':'bitmap.convert_mode','mode':'black_white','shape_id':old['shape_id']}
    receipt={'shape_id':new['shape_id'],'replaced_source_id':old['shape_id'],
        'created_ids':[new['shape_id']],'deleted_ids':[old['shape_id']],'bitmap_after':new['bitmap']}
    result=check_patch(before,after,[op],[receipt])
    assert result['created']==[new['shape_id']]
    assert result['deleted']==[old['shape_id']]
    corrupt=copy.deepcopy(after);corrupt['shapes'][1]['bitmap']['content_digest']='changed'
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,corrupt,[op],[receipt])
    corrupt=copy.deepcopy(after);corrupt['shapes'][0]['name']='lost_original_name'
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,corrupt,[op],[receipt])


def test_palette_count_is_defined_count_and_export_cannot_remap_indices(monkeypatch):
    image=SimpleNamespace(Width=3,Height=1)
    monkeypatch.setattr('core.bitmaps._extract_canonical_image_bytes',lambda img:b'\x00\x01\x02')
    bitmap=bytearray(70);bitmap[:2]=b'BM'
    struct.pack_into('<I',bitmap,10,66);struct.pack_into('<Iii',bitmap,14,40,3,1)
    struct.pack_into('<H',bitmap,28,8);struct.pack_into('<I',bitmap,46,3)
    bitmap[66:]=b'\x00\x01\x02\x00'
    assert _palette_size_from_bmp(bytes(bitmap),image)==3
    corrupt=bytearray(bitmap);corrupt[67]=0
    with pytest.raises(RuntimeError,match='remapped'):
        _palette_size_from_bmp(bytes(corrupt),image)
    corrupt=bytearray(bitmap);struct.pack_into('<I',corrupt,46,2)
    with pytest.raises(RuntimeError,match='remapped'):
        _palette_size_from_bmp(bytes(corrupt),image)
    with pytest.raises(ValueError,match='defined entry count'):
        read_image_palette(SimpleNamespace(_oleobj_=object()))


def test_native_palette_uses_rgbquad_table_without_pixel_cache_queries(monkeypatch):
    image=SimpleNamespace(Width=3,Height=1)
    monkeypatch.setattr('core.bitmaps._extract_canonical_image_bytes',lambda img:b'\x00\x01\x02')
    bitmap=bytearray(70);bitmap[:2]=b'BM'
    struct.pack_into('<I',bitmap,10,66);struct.pack_into('<Iii',bitmap,14,40,3,1)
    struct.pack_into('<H',bitmap,28,8);struct.pack_into('<I',bitmap,46,3)
    bitmap[54:66]=bytes([30,20,10,0,60,50,40,0,90,80,70,0]);bitmap[66:]=b'\x00\x01\x02\x00'
    def export(filename,*args):
        return SimpleNamespace(Finish=lambda:Path(filename).write_bytes(bitmap))
    shape=SimpleNamespace(Bitmap=SimpleNamespace(Mode=3,Transparent=False,SaveAs=export))
    palette=[]
    assert _native_palette_size(shape,image,palette)==3
    assert palette[0].startswith('RGB255,USER,10,20,30,100,')
    assert palette[2].startswith('RGB255,USER,70,80,90,100,')


def test_duotone_protects_gray_samples_and_inks_without_a_generated_display_lut(monkeypatch):
    tile=SimpleNamespace(Left=0,Bottom=0,Width=2,Height=1,BytesPerPixel=1,BytesPerLine=2,PixelData=b'\x00\xff')
    image=SimpleNamespace(Width=2,Height=1,Type=3,Tiles=SimpleNamespace(Count=1,Item=lambda i:tile))
    shape=SimpleNamespace(Bitmap=SimpleNamespace(SizeWidth=2,SizeHeight=1,Mode=6,Image=image,ImageAlpha=None))
    inks={'type':0,'use_overprints':False,'inks':[{'color':'real spot identity','levels':list(range(256)),'handles':[0,16711935]}],'overprints':[]}
    monkeypatch.setattr('core.bitmaps.read_duotone',lambda bitmap:inks)
    def unexpected(*args):raise AssertionError('A generated duotone display palette is not an independent color table')
    monkeypatch.setattr('core.bitmaps.read_image_palette',unexpected)
    parts={};before=compute_bitmap_digest(shape,components=parts)
    assert parts['palette'] is None and parts['duotone'] and parts['pixels']
    assert compute_bitmap_digest(shape)==before
    inks['inks'][0]['levels'][128]=127
    assert compute_bitmap_digest(shape)!=before
    inks['inks'][0]['levels'][128]=128;tile.PixelData=b'\x01\xff'
    assert compute_bitmap_digest(shape)!=before


def test_bitmap_type_names_do_not_confuse_native_image_depth_enumeration():
    assert int(BitmapColorMode.COLORS16)==1
    assert int(BitmapColorMode.CMYK_MULTI_CHANNEL)==8
    assert int(BitmapColorMode.RGB_MULTI_CHANNEL)==9
    with pytest.raises(ValueError):ConvertBitmapMode(target='x',mode='rgb48')
    with pytest.raises(ValueError):ConvertBitmapMode(target='x',mode='grayscale16')
    with pytest.raises(RuntimeError,match='INDEPENDENT_MODE_UNSUPPORTED'):
        verify_bitmap_mode(SimpleNamespace(Bitmap=SimpleNamespace(Mode=6)),expected_mode='duotone')
