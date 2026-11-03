import sys
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.color_context import read_color_context


def test_context_reads_profile_identity_and_actual_color_conversion_controls():
    profile=NS(ID='native-profile-id',Name='test profile',ColorModel=5,Generic=False)
    ctx=NS(RGBColorProfile=profile,CMYKColorProfile=None,GrayscaleColorProfile=None,
        RenderingIntent=1,BlendingColorModel=2)
    manager=NS(DefaultColorContext=ctx,ColorEngine=0,SpotColorDefinition=1,PreservePureBlack=True,MapGrayToCMYKBlack=True)
    doc=NS(ColorContext=ctx,Application=NS(ColorManager=manager))
    before=read_color_context(doc)
    assert before['document']['profiles']['rgb']['id']=='native-profile-id'
    assert before['conversion']['SpotColorDefinition']==1
    profile.ID='another-profile'
    assert before!=read_color_context(doc)
    profile.ID='native-profile-id';manager.SpotColorDefinition=0
    assert before!=read_color_context(doc)
