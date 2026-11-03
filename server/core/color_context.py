"""Read the native color definitions which determine document appearance."""
def _context(context):
    if context is None:return None
    profiles={}
    for model,attribute in (('rgb','RGBColorProfile'),('cmyk','CMYKColorProfile'),('gray','GrayscaleColorProfile')):
        profile=getattr(context,attribute)
        profiles[model]=None if profile is None else {
            'id':str(profile.ID),'name':str(profile.Name),'color_model':int(profile.ColorModel),
            'generic':bool(profile.Generic)}
    return {'rendering_intent':int(context.RenderingIntent),'blending_color_model':int(context.BlendingColorModel),
        'profiles':profiles}


def read_color_context(doc):
    try:
        context=doc.ColorContext;manager=doc.Application.ColorManager
    except AttributeError:
        if hasattr(doc,'_oleobj_'):raise
        return None
    return {'document':_context(context),'defaults':_context(manager.DefaultColorContext),
        'conversion':{name:getattr(manager,name) for name in
            ('ColorEngine','SpotColorDefinition','PreservePureBlack','MapGrayToCMYKBlack')}}
