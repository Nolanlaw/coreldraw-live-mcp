"""Detach, requested state, graph and label verification."""
from __future__ import annotations

from .dimension_models import PORTS, requested_style


def verify_dimension_detach(previous,current,receipt):
    """Permit only the proven dimension-to-group representation transition.

    Dimension children have detailed paths in the before snapshot. Ordinary
    groups use compact, complete native curve signatures. Capture those same
    signatures before BreakApartEx and compare them after EndCommandGroup;
    no child coordinate, control, node flag, paint or label is discarded.
    """
    from copy import deepcopy
    from core.verify.delta import differences
    root=receipt.get('shape_id');old=previous.get(root,{});new=current.get(root,{})
    proof=receipt.get('dimension_detach',{});dimension=old.get('dimension',{})
    if (old.get('native_type')!=14 or new.get('native_type')!=7 or new.get('type')!='group'
            or 'dimension' in new or proof.get('label_id')!=dimension.get('label_id')):
        raise RuntimeError('READBACK_FAILED: detached dimension identity/association differs')
    transitioned={'type','native_type','dimension','display_curve','outline','native_styles'}
    if differences({k:v for k,v in old.items() if k not in transitioned},
                   {k:v for k,v in new.items() if k not in transitioned}):
        raise RuntimeError('READBACK_FAILED: detached dimension changed retained group geometry or metadata')
    children={key for key,value in previous.items() if root in value.get('parent_path',[])}
    if (not children or set(proof.get('curve_signatures_before',{}))!=children
            or {key for key,value in current.items() if root in value.get('parent_path',[])}!=children):
        raise RuntimeError('READBACK_FAILED: detached dimension component scope differs')
    for key in children:
        if (previous[key].get('native_type')!=3 or current[key].get('native_type')!=3
                or current[key].get('curve')!=proof['curve_signatures_before'][key]):
            raise RuntimeError('READBACK_FAILED: detached dimension curve differs')
    if (new.get('fill',{}).get('type')!=0 or new.get('outline',{}).get('type')!=0
            or new.get('outline',{}).get('width_mm')!=0):
        raise RuntimeError('READBACK_FAILED: detached dimension group has unexpected paint')
    styles=deepcopy(old.get('native_styles',{}))
    retained={'textStyle','textPlacement','units','showLeadingZero','precision','dynamicText',
              'boxAroundText','showUnits','prefix','suffix','horizontalText','centerText'}
    if dimension.get('kind')=='angular':
        retained=retained-{'textStyle','textPlacement','units','horizontalText'}|{'angularUnits'}
    styles['dimension']={k:v for k,v in styles.get('dimension',{}).items() if k in retained}
    # This root becomes a non-text group. Native Style drops its inherited
    # character defaults, sometimes whole default OpenType/fill sections.
    # Retained values must agree; the actual, separate TextShape and all its
    # glyph/run/style/paint fields remain fully protected outside this scope.
    def retained_values(original,observed):
        if not isinstance(observed,dict):return original
        if not isinstance(original,dict) or observed.keys()-original.keys():
            raise RuntimeError('READBACK_FAILED: detached group introduced a character style field')
        return {key:retained_values(original[key],value) for key,value in observed.items()}
    styles['character']=retained_values(styles.get('character',{}),new.get('native_styles',{}).get('character',{}))
    style_differences=differences(styles,new.get('native_styles',{}))
    if style_differences:
        raise RuntimeError('READBACK_FAILED: detached group changed retained native style: '+str(style_differences[:3]))
    return {root:{'type','native_type','dimension','display_curve','outline','text_style'},
            **{key:{'curve'} for key in children}}


def verify_dimension_requested(state,op,receipt):
    if state!=receipt.get('dimension_after'):raise RuntimeError('READBACK_FAILED: native dimension state changed after execution')
    kind=int(state['kind']=='angular')
    for key,value in requested_style(op,kind).items():
        if str(state['style'].get(key))!=str(value):raise RuntimeError(f'READBACK_FAILED: dimension style {key} differs')
    if 'clockwise'in op and state['specific']['Clockwise']!=op['clockwise']:
        raise RuntimeError('READBACK_FAILED: angular direction differs')
    if 'text_x'in op and state['style']['centerText']=='0':
        if any(abs(a-b)>0.00011 for a,b in zip(state['label_anchor_mm'],(op['text_x'],op['text_y']))):
            raise RuntimeError('READBACK_FAILED: native dimension label anchor differs')
    if 'dimension_sources'in receipt:
        if abs(state['outline']['Width']-op['outline_width_mm'])>.00011 or state['outline']['color']!=receipt['dimension_outline_color']:
            raise RuntimeError('READBACK_FAILED: dimension outline width/color differs')
        for key,sid in receipt['dimension_sources'].items():
            point=state['points'][key]
            if point['shape_id']!=sid or point.get('bbox_type')!=PORTS[op[key]['port']]:
                raise RuntimeError('READBACK_FAILED: native dimension source association differs')


def verify_dimension_graph(old,new,label_before,label_after,operation=None,previous=None,current=None):
    """Protect associations and unrequested local style during native reflow."""
    from core.verify.delta import differences
    if old['kind']!=new['kind'] or old['label_id']!=new['label_id']:
        raise RuntimeError('PRESERVATION_FAILED: native dimension relationship changed')
    wanted=requested_style(operation,int(new['kind']=='angular')) if operation else {}
    changes={k for k in old['style'].keys()|new['style'].keys() if old['style'].get(k)!=new['style'].get(k)}
    if changes-wanted.keys():raise RuntimeError('PRESERVATION_FAILED: unrequested dimension style fields changed')
    if old['outline']!=new['outline']:raise RuntimeError('PRESERVATION_FAILED: dimension outline changed')
    if old['world_scale']!=new['world_scale']:raise RuntimeError('PRESERVATION_FAILED: drawing scale changed')
    projected={'precision':{'Precision'},'showUnits':{'ShowUnits'},'boxAroundText':{'BoxedText'},
        'showLeadingZero':{'LeadingZero'},'prefix':{'Prefix'},'suffix':{'Suffix'},'dynamicText':{'DynamicText'},
        'centerText':{'TextCentered'},'horizontalText':{'HorizontalText'},'showExtLines':{'ExtensionLinesVisible'},
        'showInnerExtensionLines':{'InnerExtensionLinesVisible'},'hideGapOnFreeExtension':{'GapOnFreeExtensionVisible'},
        'textPlacement':{'Placement'},'textStyle':{'Style'},'units':{'Units'},'angularUnits':{'Units'},
        'anchorGap':{'DistanceFromObject'},'useDefaultAnchorGap':{'UseDistanceFromObject'},
        'overhang':{'Overhang'},'useDefaultOverhang':{'UseOverhang'},'labelGap':{'TextLabelGap'},
        'useDefaultLabelGap':{'UseTextLabelGap'}}
    allowed=set().union(*(projected.get(k,set()) for k in wanted))
    if operation and 'clockwise'in operation:allowed.add('Clockwise')
    for section in ('common','specific'):
        changed={k for k in old[section].keys()|new[section].keys() if old[section].get(k)!=new[section].get(k)}
        if changed-allowed:raise RuntimeError('PRESERVATION_FAILED: unrequested native dimension properties changed')
    if old['native_point_getters']!=new['native_point_getters']:
        raise RuntimeError('PRESERVATION_FAILED: native dimension reference interpretation changed')
    for key,point in old['points'].items():
        if {k:v for k,v in point.items() if k!='position_mm'}!={k:v for k,v in new['points'][key].items() if k!='position_mm'}:
            raise RuntimeError('PRESERVATION_FAILED: native dimension source association changed')
        if previous is not None and current is not None:
            sid=point['shape_id']
            if sid not in previous or sid not in current:raise RuntimeError('PRESERVATION_FAILED: dimension source disappeared')
            source=current[sid];port=new['points'][key].get('bbox_type')
            if port in range(1,10) and not source.get('rotation_degrees'):
                offsets={1:(1,0),2:(.5,0),3:(0,0),4:(0,.5),5:(0,1),6:(.5,1),7:(1,1),8:(1,.5),9:(.5,.5)}
                box=source['bounds'];u,v=offsets[port];wanted_point=(box['x']+u*box['width'],box['y']+v*box['height'])
                if any(abs(a-b)>.00011 for a,b in zip(wanted_point,new['points'][key]['position_mm'])):
                    raise RuntimeError('READBACK_FAILED: dimension endpoint does not match its source bounding-box port')
    # Native regenerated numbers may change length. Uniform rich formatting
    # must remain identical; mixed formatting may only survive an exact story.
    left,right=label_format_signature(label_before.get('text_runs',[])),label_format_signature(label_after.get('text_runs',[]))
    if left!=right or len(left)>1 and label_before.get('text')!=label_after.get('text'):
        raise RuntimeError('PRESERVATION_FAILED: regenerated dimension label changed rich formatting: '+str(differences(left,right)[:3]))


def label_format_signature(rows):
    """Actual uniform glyph appearance across CJK/Latin regenerated label text.

    Raw inspection retains every script descriptor. During intentional text
    regeneration, v21 recomputes encoding and inactive font descriptors. Keep
    all actual run fields, used face version/technology, decorations, paints,
    paragraph/style features; compare those independently of inactive faces.
    """
    from copy import deepcopy
    result=[]
    for row in rows or []:
        value=deepcopy({k:v for k,v in row.items() if k not in {'Text','Start','Length'}})
        character=value.get('native_styles',{}).get('character',{})
        used=set()
        for char in row.get('Text',''):
            point=ord(char)
            used.add('farEast' if 0x3400<=point<=0x9fff or 0x20000<=point<=0x323af else
                     'RTL' if 0x590<=point<=0x8ff else 'latin')
        identities=[]
        for script in used:
            face=character.get(script,{})
            identity=tuple(face.get(key) for key in ('font','technology','version'))
            if any(v is not None for v in identity) and identity not in identities:identities.append(identity)
        if identities:value['used_font_faces']=sorted(identities,key=str)
        for script in ('latin','farEast','RTL'):
            face=character.get(script,{})
            for key in ('font','charset','technology','version','size','fontdoc'):face.pop(key,None)
        if not result or result[-1]!=value:result.append(value)
    return result


_LINEAR_LABELS = (
    ('"', '″'), ('in',), ('inch', 'inches', '英寸'), ('mm',), ('millimeter', 'millimeters', '毫米'),
    ('pc', 'pica', 'picas'), ('pt', 'point', 'points', '磅'), ('cc', 'cicero', 'ciceros'),
    ('dd', 'didot', 'didots'), ("'", '′'), ('ft', 'foot', 'feet', '英尺'),
    ('yd',), ('yard', 'yards', '码'), ('mi',), ('mile', 'miles', '英里'),
    ('cm',), ('centimeter', 'centimeters', '厘米'), ('m',), ('meter', 'meters', '米'),
    ('km',), ('kilometer', 'kilometers', '千米', '公里'))
_ANGULAR_LABELS = (('deg', 'degree', 'degrees', '度'), ('°',), ('rad', 'radian', 'radians', '弧度'),
                   ('grad', 'gradians', 'gon'))


def verify_dimension_number(state,text,convert_mm):
    """Independently check dynamic decimal measurements, including drawing scale."""
    import re
    style=state['style']
    if not int(style['dynamicText']) or (state['kind'] == 'linear' and int(style['textStyle']) != 0):
        return
    prefix, suffix = style.get('prefix', ''), style.get('suffix', '')
    if not text.startswith(prefix) or suffix and not text.endswith(suffix):
        raise RuntimeError('READBACK_FAILED: dimension label prefix/suffix differs')
    body=text[len(prefix):len(text)-len(suffix) if suffix else None]
    match = re.fullmatch(r'\s*([+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*([^\d\s]*)\s*', body)
    if not match:
        raise RuntimeError('READBACK_FAILED: invalid decimal dimension label')
    precision = int(style['precision'])
    number = match[1].replace(',', '.')
    if len(number.partition('.')[2]) != precision:
        raise RuntimeError('READBACK_FAILED: dimension precision differs')
    angular = state['kind'] == 'angular'
    labels = (_ANGULAR_LABELS[int(style['angularUnits'])] if angular else _LINEAR_LABELS[int(style['units'])])
    unit_label = match[2].casefold()
    show = style.get('showUnits')
    # Some converted snapshots carry a generic units placeholder and no visibility flag.
    if ((unit_label and unit_label not in labels and not (show is None and unit_label == 'units'))
            or (show is not None and bool(int(show)) != bool(unit_label))):
        raise RuntimeError('READBACK_FAILED: dimension units differ')
    if angular:
        key=('degrees', 'degrees', 'radians', 'gradians')[int(style['angularUnits'])]
        expected=state['measured'][key]
    else:
        # Style unit -> document physical unit, not IVGDimensionLinear.Units.
        unit={0:1,1:1,2:1,3:3,4:3,5:12,6:14,7:13,8:9,9:2,10:2,
              11:11,12:11,13:6,14:6,15:4,16:4,17:7,18:7,19:8,20:8}[int(style['units'])]
        expected=convert_mm(state['measured']['length_mm'],unit)
    actual=float(number)
    if not abs(actual-expected) <= 0.500001*10**(-precision)+1e-6:
        raise RuntimeError(f'READBACK_FAILED: dimension value {actual} differs from independently measured {expected}')
