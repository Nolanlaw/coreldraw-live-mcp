"""Pattern resource contracts and exact native fill/spot readback guards."""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.advanced_fills import PatternFill,SpotFill,CopyFill,verify_spot,verify_pattern,pattern_resource
from core.advanced_fills import embedded_resource_digest
from core.advanced_fills import read_pattern,apply_fill
from core.coordinates import PageGeometry


def test_pattern_resource_and_canvas_contracts(tmp_path):
    with pytest.raises(ValueError):PatternFill(target='x',kind='bitmap')
    with pytest.raises(ValueError):PatternFill(target='x',tile_width_mm=0)
    with pytest.raises(ValueError):PatternFill(target='x',canvas_rows=['010','11'])
    with pytest.raises(ValueError):PatternFill(target='x',canvas_rows=['01','0x'])
    with pytest.raises(ValueError):SpotFill(target='x',palette_identifier='p',color_name='n',tint=101)
    assert CopyFill(target='x',source_id='y').source_id=='y'
    file=tmp_path/'tile.png';file.write_bytes(b'controlled pattern input')
    op=PatternFill(target='x',kind='bitmap',resource_path=str(file)).model_dump()
    receipt=pattern_resource(op);assert receipt['sha256'] and receipt['bytes']==len(file.read_bytes())
    with pytest.raises(ValueError,match='SHA'):
        pattern_resource({**op,'resource_sha256':'0'*64})


def test_spot_readback_never_accepts_process_color_or_wrong_tint():
    op=SpotFill(target='x',palette_identifier='p',color_name='Geology red',tint=65).model_dump()
    color={'is_spot':True,'palette_identifier':'p','spot_name':'Geology red','tint':65,'type':25,'spot_id':17}
    verify_spot(color,op)
    with pytest.raises(RuntimeError):verify_spot({**color,'is_spot':False,'type':2},op)
    with pytest.raises(RuntimeError):verify_spot({**color,'tint':64},op)


def test_pattern_readback_checks_every_requested_transform_and_color():
    op=PatternFill(target='x',tile_width_mm=3,tile_height_mm=4,origin_x_mm=7,origin_y_mm=8,
        rotation_degrees=15,foreground_rgb=[1,2,3]).model_dump()
    data={'kind':'two_color','tile_width_mm':3,'tile_height_mm':4,'origin_x_mm':7,'origin_y_mm':8,
        'rotation_degrees':15,'skew_degrees':0,'mirror_x':False,'mirror_y':False,'transform_with_shape':True,
        'foreground_rgb':[1,2,3],'background_rgb':[255,255,255],'canvas':{'width':16,'height':16,'data':'native bits'}}
    verify_pattern(data,op)
    verify_pattern({**data,'rotation_degrees':14.99883},op)
    with pytest.raises(RuntimeError):verify_pattern({**data,'rotation_degrees':14.99},op)
    for key,value in (('tile_width_mm',3.1),('origin_y_mm',9),('mirror_x',True),('foreground_rgb',[1,2,4])):
        with pytest.raises(RuntimeError):verify_pattern({**data,key:value},op)


def test_embedded_payload_not_transient_filename_is_protected(tmp_path):
    from zipfile import ZipFile
    def read(name,payload):
        path=tmp_path/(name+'.zip')
        with ZipFile(path,'w') as archive:archive.writestr('styles/'+name,payload)
        with ZipFile(path) as archive:return embedded_resource_digest(archive,name)
    original=read('source.colorbitmap',b'complete native payload')
    assert original==read('renamed.colorbitmap',b'complete native payload')
    assert original!=read('changed.colorbitmap',b'complete native payloae')
    with ZipFile(tmp_path/'source.colorbitmap.zip') as archive:
        with pytest.raises(RuntimeError,match='missing'):embedded_resource_digest(archive,'missing.colorbitmap')
        with pytest.raises(RuntimeError,match='missing'):embedded_resource_digest(archive,'../source.colorbitmap')
    with pytest.raises(RuntimeError,match='empty'):read('empty.vector',b'')


@pytest.mark.parametrize('factor',[1,25.4])
def test_pattern_origin_uses_object_lower_left_in_page_and_local_frames(factor):
    # Native origin (2,3) is relative to the object's lower-left, not the page.
    color=SimpleNamespace(RGBRed=0,RGBGreen=0,RGBBlue=0)
    pattern=SimpleNamespace(Type=0,TileWidth=5/factor,TileHeight=7/factor,
        OriginX=2/factor,OriginY=3/factor,RotationAngle=0,SkewAngle=0,
        MirrorFillX=False,MirrorFillY=False,TransformWithShape=True,
        TileOffset=0,TileOffsetType=0,FrontColor=color,BackColor=color,
        Canvas=SimpleNamespace(Width=2,Height=2,Data='1001'))
    source=SimpleNamespace(LeftX=30/factor,BottomY=50/factor,TopY=70/factor,
        Fill=SimpleNamespace(Pattern=pattern))
    page=read_pattern(source,PageGeometry(10/factor,110/factor,factor))
    assert (page['origin_x_mm'],page['origin_y_mm'])==(22,57)
    local=read_pattern(source,PageGeometry(source.LeftX,source.TopY,factor))
    assert (local['origin_x_mm'],local['origin_y_mm'])==(2,17)
    copied=copy.copy(source)
    copied.LeftX=68/factor;copied.BottomY=40/factor;copied.TopY=60/factor
    again=read_pattern(copied,PageGeometry(copied.LeftX,copied.TopY,factor))
    assert again==local


@pytest.mark.parametrize('factor',[1,25.4])
def test_setting_pattern_page_origin_writes_object_relative_native_coordinates(factor):
    color=lambda r,g,b:SimpleNamespace(RGBRed=r,RGBGreen=g,RGBBlue=b)
    pattern=SimpleNamespace(Type=0,TileWidth=0,TileHeight=0,OriginX=0,OriginY=0,
        RotationAngle=0,SkewAngle=0,MirrorFillX=False,MirrorFillY=False,
        TransformWithShape=True,TileOffset=0,TileOffsetType=0,
        Canvas=SimpleNamespace(Width=2,Height=2,Data='1001'))
    def native_apply(kind,path,index,front,back,transform):
        pattern.FrontColor=front;pattern.BackColor=back
        return pattern
    shape=SimpleNamespace(LeftX=30/factor,BottomY=50/factor,
        Locked=False,Layer=SimpleNamespace(Editable=True),Type=1,
        Effects=SimpleNamespace(Count=0),
        Fill=SimpleNamespace(Pattern=pattern,ApplyPatternFill=native_apply))
    app=SimpleNamespace(CreateRGBColor=color,PatternCanvases=SimpleNamespace(Count=1))
    op=PatternFill(target='x',origin_x_mm=22,origin_y_mm=57).model_dump()
    actual=apply_fill(shape,op,app,PageGeometry(10/factor,110/factor,factor))
    assert (pattern.OriginX,pattern.OriginY)==pytest.approx((2/factor,3/factor))
    assert (actual['fill_details']['pattern']['origin_x_mm'],
            actual['fill_details']['pattern']['origin_y_mm'])==(22,57)
