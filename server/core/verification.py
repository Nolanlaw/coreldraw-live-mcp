"""Deterministic semantic differences; process-local IDs are explicit."""
from copy import deepcopy
import unicodedata
from core.appearance import style_field
from core.geometry import verify_created_arc
from core.effects import (verify_contour,verify_effect,verify_lens_paint,verify_baked_shape,verify_effect_edit,
    verify_separated_shadow_part,EFFECT_LIFECYCLE,CREATE_EFFECT_TYPES)
from core.node_topology import NODE_TOPOLOGY_OP_NAMES,CORNER_OP_NAMES,corner_parameters
from core.mesh_placement import MESH_AFFINE_OPS,mesh_affine_parameters,verify_mesh_intrinsic_placement
from core.bitmaps import BITMAP_OPERATION_NAMES,verify_monochrome_paint
from core.advanced_fills import ADVANCED_FILL_OPS
from core.mesh_fills import MESH_FILL_OPS,verify_mesh_intent,verify_mesh_transparency_patch,verify_mesh_grid_bounds
from core.mesh_node_native import MESH_NODE_OP,verify_mesh_node_result
from core.artistic_media import ARTISTIC_CREATE,verify_calligraphic
from core.artistic_media_edit import artistic_edit_permissions,artistic_fill_permissions
from core.special_fills import SPECIAL_FILL_OPS,verify_special_fill
from core.text_flow import TEXT_FLOW_OP_NAMES
from core.dimensions import DIMENSION_OPS,DIMENSION_DETACH,verify_dimension_requested,verify_dimension_graph,verify_dimension_detach
from core.text_path import TEXT_PATH_OP_NAMES,verify_text_path_patch
from core.clones import CLONE_OP_NAMES
from core.clone_verification import clone_patch_permissions
from core.symbol_verification import symbol_patch_permissions
from core.table_verification import table_patch_permissions
from core.repetition import verify_repetition
from core.layout_verification import verify_page_layout


def differences(before, after, path="", limit=20):
    result = []
    if type(before) is not type(after):
        return [{"path": path, "before": before, "after": after}]
    if isinstance(before, dict):
        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                result.append({"path": f"{path}/{key}", "before": before.get(key), "after": after.get(key)})
            else:
                result.extend(differences(before[key], after[key], f"{path}/{key}", limit))
            if len(result) >= limit:
                break
    elif isinstance(before, (list, tuple)):
        if len(before) != len(after):
            return [{"path": path + "/length", "before": len(before), "after": len(after)}]
        for index, (left, right) in enumerate(zip(before, after)):
            result.extend(differences(left, right, f"{path}/{index}", limit))
            if len(result) >= limit:
                break
    elif before != after:
        result.append({"path": path, "before": before, "after": after})
    return result[:limit]


def empty_cjk_refill_character_unchanged(before, after):
    """v21 resolves only dormant Latin face metadata when refilling CJK text.

    The native font-method probe reproduces the same technology/version change
    with Text, InsertAfterWide and ReplaceWide. Keep the actual glyph face and
    every other root property strict, including dormant family/charset/style.
    """
    text = after.get('text', '')
    if (before.get('native_type') != 6 or after.get('native_type') != 6
            or before.get('text') != '' or before.get('text_runs') != []
            or not text or any(ord(ch) > 0xffff or not unicodedata.name(ch, '').startswith(
                ('CJK UNIFIED IDEOGRAPH', 'CJK COMPATIBILITY IDEOGRAPH')) for ch in text)
            or before.get('text_style') != after.get('text_style')):
        return False
    old = before.get('native_styles', {}).get('character')
    new = after.get('native_styles', {}).get('character')
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    wanted = old.get('farEast')
    style = before.get('text_style', {})
    if not isinstance(wanted, dict) or not wanted or not style.get('Font'):
        return False
    cursor = 0
    for row in after.get('text_runs', []):
        value = row.get('Text', '')
        if (not value or row.get('Start') != cursor or row.get('Length') != len(value)
                or text[cursor:cursor + len(value)] != value
                or any(row.get(k) != style.get(k) for k in ('Font', 'Size', 'Bold', 'Italic'))
                or str(row.get('CharSet')) != str(wanted.get('charset'))):
            return False
        actual = row.get('native_styles', {}).get('character', {}).get('farEast', {})
        if any(actual.get(k) != v for k, v in wanted.items()):
            return False
        cursor += len(value)
    if cursor != len(text):
        return False
    old, new = deepcopy(old), deepcopy(new)
    for value in (old, new):
        face = value.get('latin')
        if not isinstance(face, dict):
            return False
        for field in ('technology', 'version'):
            face.pop(field, None)
    return old == new


def canonical_dimension_parts(state):
    """Rebind only native-generated dimension descendants, keeping real content.

    v21 redo may recreate a slanted dimension's generated curve with a new
    StaticID. Root, independent label, source and all user-authored IDs stay
    strict; every part's order, hierarchy, complete geometry and style stay
    compared. Raw inspection continues to return the current native IDs.
    """
    pages=state.get('pages') if isinstance(state.get('pages'),list) else [state]
    if not any(s.get('native_type')==14 for page in pages for s in page.get('shapes',[])):return state
    result=deepcopy(state);pages=result.get('pages') if isinstance(result.get('pages'),list) else [result]
    for page in pages:
        shapes=page.get('shapes',[]);roots={s['shape_id'] for s in shapes if s.get('native_type')==14}
        ids={}
        for root in roots:
            descendants=[s for s in shapes if root in s['parent_path']]
            for number,shape in enumerate(descendants):ids[shape['shape_id']]=f'dimension:{root}:part:{number}'
        for shape in shapes:
            shape['shape_id']=ids.get(shape['shape_id'],shape['shape_id'])
            shape['parent_path']=[ids.get(key,key) for key in shape['parent_path']]
            for point in shape.get('dimension',{}).get('points',{}).values():
                point['shape_id']=ids.get(point['shape_id'],point['shape_id'])
            if 'dimension'in shape:
                dim=shape['dimension'];dim['label_id']=ids.get(dim['label_id'],dim['label_id'])
            for key in ('source_id','target_id'):
                if key in shape.get('connection',{}):shape['connection'][key]=ids.get(shape['connection'][key],shape['connection'][key])
    return result


def dimension_restoration_differences(before, after):
    """Compare restored content, allowing one observed v21 derived grid tick.

    This is only an undo/redo restoration rule, never the external-edit guard.
    Sources, references, text, formatting, node/segment types, hierarchy and
    all ordinary geometry remain exact. Dimension-generated full node/control
    coordinates and dimension/label bounds/anchor may differ by 0.0001mm.
    A compact digest cannot qualify for this rule: full coordinates are needed.
    """
    import math
    left=deepcopy(canonical_dimension_parts(before))
    right=deepcopy(canonical_dimension_parts(after))
    lp=left.get('pages') if isinstance(left.get('pages'),list) else [left]
    rp=right.get('pages') if isinstance(right.get('pages'),list) else [right]
    def align(a,b):
        if isinstance(a,(int,float)) and not isinstance(a,bool) and isinstance(b,(int,float)) and not isinstance(b,bool):
            return a if math.isfinite(a) and math.isfinite(b) and abs(a-b)<=0.00010000001 else b
        if isinstance(a,(list,tuple)) and isinstance(b,type(a)) and len(a)==len(b):
            return type(b)(align(x,y) for x,y in zip(a,b))
        return b
    for old_page,new_page in zip(lp,rp):
        old_shapes=old_page.get('shapes',[]);new_shapes=new_page.get('shapes',[])
        roots={s['shape_id'] for s in old_shapes if s.get('native_type')==14}
        labels={s['dimension']['label_id'] for s in old_shapes if s.get('native_type')==14 and 'dimension'in s}
        old_by_id={s['shape_id']:s for s in old_shapes}
        for shape in new_shapes:
            old=old_by_id.get(shape['shape_id'])
            if old is None:continue
            generated=bool(roots.intersection(old.get('parent_path',[])))
            if generated or old['shape_id'] in roots|labels:
                for key,value in old.get('bounds',{}).items():
                    if key in shape.get('bounds',{}):shape['bounds'][key]=align(value,shape['bounds'][key])
            if old['shape_id'] in roots and 'dimension'in shape:
                key='label_anchor_mm'
                if key in old.get('dimension',{}) and key in shape['dimension']:
                    shape['dimension'][key]=align(old['dimension'][key],shape['dimension'][key])
            if generated and isinstance(old.get('curve'),list) and isinstance(shape.get('curve'),list):
                for old_path,new_path in zip(old['curve'],shape['curve']):
                    if 'nodes'in old_path and 'nodes'in new_path:new_path['nodes']=align(old_path['nodes'],new_path['nodes'])
                    for old_segment,new_segment in zip(old_path.get('segments',[]),new_path.get('segments',[])):
                        for key in ('StartingControlPoint','EndingControlPoint'):
                            if key in old_segment and key in new_segment:new_segment[key]=align(old_segment[key],new_segment[key])
    return differences(left,right)


def reopened_content(state):
    """Compare page/object structure while explicitly rebinding StaticIDs.

    Shape order, names (including duplicate names), type, hierarchy, text,
    geometry, styles and layers remain part of the comparison.
    """
    state = deepcopy(state)
    factor = state["pages"][0]["canvas"]["native_units_to_mm"] if state["pages"] else 1
    state["origin"] = [round(float(value) * factor, 5) for value in state["origin"]]
    # Document.Unit is the COM caller's numeric unit. Corel opens a new COM
    # document with its default unit, independently of the saved ruler units.
    # Compare physical content in millimetres and retain the actual ruler units.
    state["unit"] = "canonical_mm"
    global_ids={shape['shape_id']:f'page:{pi}:object:{si}'
        for pi,page in enumerate(state['pages']) for si,shape in enumerate(page['shapes'])}
    master = state.get('master_page')
    master_ids = {shape['shape_id']: f'master:object:{i}'
                  for i, shape in enumerate(master.get('shapes', []))} if master else {}
    if master is not None:
        content = {'pages': [master], 'origin': [0, 0], 'unit': state.get('unit', 3)}
        state['master_page'] = reopened_content(content)['pages'][0]
    for definition in state.get('symbol_library',[]):
        for key in ('instances','instance_ids'):
            definition[key]=[global_ids.get(value,value) for value in definition[key]]
        if definition.get('definition_shapes') is not None:
            # Unused masters have no page instance. Apply the same observed
            # CDR font-descriptor rules to their complete protected content.
            content={'pages':[{'canvas':{'native_units_to_mm':1},'shapes':definition['definition_shapes']}],
                     'origin':[0,0],'unit':3}
            definition['definition_shapes']=reopened_content(content)['pages'][0]['shapes']
    for page in state["pages"]:
        if 'master_shape_ids' in page:
            page['master_shape_ids']=[master_ids.get(sid,global_ids.get(sid,sid)) for sid in page['master_shape_ids']]
        for key in ("native_page_left", "native_page_top", "native_units_to_mm"):
            page["canvas"].pop(key, None)
        ids = {shape["shape_id"]: f"object:{index}" for index, shape in enumerate(page["shapes"])}
        for shape in page["shapes"]:
            if shape['shape_id'] in master_ids:
                # Preserve the shared master identity even if CDR rewrites the
                # process-local StaticID on reopen. Independent copies cannot
                # masquerade as one cross-page master object.
                shape['master_shape_ref'] = master_ids[shape['shape_id']]
            shape["shape_id"] = ids[shape["shape_id"]]
            shape["parent_path"] = [ids.get(key, key) for key in shape["parent_path"]]
            if 'text_runs' in shape:
                # v21 CDR does not persist the unused secondary white of an
                # empty uniform text object, even after an explicit override.
                # Keep raw inspection/transaction checks exact; only reopen
                # comparison recognizes these two observed default whites.
                fill=shape.get('native_styles',{}).get('fill',{})
                default_whites={
                    'CMYK,USER,0,0,0,0,100,00000000-0000-0000-0000-000000000000',
                    'RGB255,USER,255,255,255,100,00000000-0000-0000-0000-000000000000'}
                if shape.get('native_type')==6 and shape.get('text')=='' and not shape['text_runs'] and str(fill.get('type'))=='1' and fill.get('secondaryColor') in default_whites:
                    fill['secondaryColor']='v21_nonpersistent_empty_uniform_secondary_white'
                # CDR reload resolves script-font descriptors even for scripts
                # absent from the story. Actual used fonts and formatting stay
                # fully compared through native same-format text ranges.
                character=shape.get('native_styles',{}).get('character',{})
                for script in ('latin','farEast','RTL'):
                    values=character.get(script,{})
                    for key in ('font','charset','technology','version'):values.pop(key,None)
                for row in shape['text_runs']:
                    text=row.get('Text','')
                    # Native v21 angle labels use the Latin face for U+00B0.
                    # Its dormant RTL descriptor resolves at CDR reload just
                    # like an ASCII label's; preserve the actual Latin face,
                    # glyph Font/Size and every script's style attributes.
                    if text.isascii() or text and all(ord(ch)<128 or ch=='\N{DEGREE SIGN}' or
                            unicodedata.name(ch,'').startswith('GREEK ') for ch in text):used={'latin'}
                    elif text and all(ch.isspace() or 0x3400<=ord(ch)<=0x9fff or 0x20000<=ord(ch)<=0x323af for ch in text):
                        used={'farEast'}
                    elif (text and row.get('native_styles',{}).get('paragraph',{}).get('RTL') in (0,'0',False)
                          and all(ch.isspace() or ord(ch)<128 or ch=='\N{DEGREE SIGN}' or
                            unicodedata.name(ch,'').startswith('GREEK ') or 0x3400<=ord(ch)<=0x9fff or
                            0x20000<=ord(ch)<=0x323af for ch in text)):
                        # A native left-to-right CJK/Latin mixed range uses
                        # both those faces, without using the dormant RTL slot.
                        used={'latin','farEast'}
                    else:used={'latin','farEast','RTL'}
                    faces=row.get('native_styles',{}).get('character',{})
                    for script in ('latin','farEast','RTL'):
                        values=faces.get(script,{})
                        values.pop('fontdoc',None)
                        # CDR reload resolves default descriptors for scripts
                        # absent from an unambiguous Latin/CJK range. Preserve
                        # every used face plus actual native Font/Size/style.
                        if script not in used:
                            for key in ('font','charset','technology','version'):values.pop(key,None)
            if "connection" in shape:
                for key in ("source_id", "target_id"):
                    shape["connection"][key] = ids.get(shape["connection"][key], shape["connection"][key])
            if 'text_flow'in shape:
                flow=shape['text_flow']
                for key in ('shape_id','next_shape_id','previous_shape_id'):
                    flow[key]=ids.get(flow[key],flow[key])
                flow['chain_shape_ids']=[ids.get(key,key) for key in flow['chain_shape_ids']]
            if 'table' in shape:
                # Cell containers, text and placed artwork are ordinary native
                # descendants. Rebind only their IDs on reopen; keep the full
                # grid, content, margins and all child styles compared.
                for cell in shape['table']['cells']:
                    for key in ('cell_shape_id', 'text_shape_id'):
                        if key in cell:cell[key]=ids.get(cell[key],cell[key])
                    if 'placed_shape_ids' in cell:
                        cell['placed_shape_ids']=[ids.get(key,key) for key in cell['placed_shape_ids']]
            if 'dimension'in shape:
                dim=shape['dimension'];dim['label_id']=ids.get(dim['label_id'],dim['label_id'])
                for point in dim['points'].values():point['shape_id']=ids.get(point['shape_id'],point['shape_id'])
            if 'clone'in shape:
                clone=shape['clone'];rebind=lambda key:ids.get(key,global_ids.get(key,key))
                clone['parent_id']=rebind(clone['parent_id'])
                clone['child_ids']=[rebind(key) for key in clone['child_ids']]
            for effect in shape.get('effects',[]):
                if 'controller_shape_ids' in effect:effect['controller_shape_ids']=[ids.get(i,i) for i in effect['controller_shape_ids']]
                for relationship in effect.get('text_path_controls',[]):
                    for key in ('text_shape_id','path_shape_id'):
                        if key in relationship:relationship[key]=ids.get(relationship[key],relationship[key])
                for part in effect.values():
                    if not isinstance(part,dict):continue
                    for key in list(part):
                        if key.endswith('_id'):part[key]=ids.get(part[key],part[key])
                        if key=='frozen_child_ids':part[key]=[ids.get(i,i) for i in part[key]]
    return state


def verify_reflow_frame_paint(before,after):
    """A frame's first ink may change when existing differently styled text flows in."""
    from core.text_flow import same_rich_text
    if before.get('text')!=after.get('text') or not same_rich_text(before.get('text_runs',[]),after.get('text_runs',[])):
        raise RuntimeError('PRESERVATION_FAILED: reflow changed story text or actual character formats')
    flow=after['text_flow'];interval=flow.get('frame_interval_utf16')
    if not interval or interval['count']<=0:
        raise RuntimeError('READBACK_FAILED: reflow paint lacks an allocated native frame interval')
    start,count=interval['start'],interval['count']
    raw=after['text'].encode('utf-16-le')
    if start<0 or count<0 or (start+count)*2>len(raw) or raw[start*2:(start+count)*2].decode('utf-16-le')!=flow['frame_text']:
        raise RuntimeError('READBACK_FAILED: reflow frame allocation differs from its story interval')
    row=next((r for r in after['text_runs'] if r['Start']<=start<r['Start']+r['Length']),None)
    if row is None:raise RuntimeError('READBACK_FAILED: allocated frame glyph has no protected native run')
    actual=row.get('native_styles',{}).get('character',{})
    for paint in ('fill','outline'):
        if paint not in actual or after.get('native_styles',{}).get(paint)!=actual[paint]:
            raise RuntimeError('PRESERVATION_FAILED: derived frame '+paint+' differs from actual allocated glyph')


def verify_created_code(current,op,receipt):
    """Bind the verified complete module geometry to the transaction snapshot."""
    from core.codes import code_geometry
    geometry=code_geometry(op)
    expected={k:v for k,v in geometry.items() if k!='black_rectangles'}
    if receipt.get('code_geometry')!=expected or receipt.get('rectangle_count')!=len(geometry['black_rectangles']):
        raise RuntimeError('READBACK_FAILED: encoded code data or pattern differs')
    sid=receipt['shape_id'];root=current[sid];parts=receipt.get('code_parts',[])
    children={key for key,value in current.items() if sid in value['parent_path']}
    if (root['native_type']!=7 or children!={p['shape_id'] for p in parts} or
            set(receipt.get('created_ids',[]))!={sid,*children}):
        raise RuntimeError('READBACK_FAILED: code group content differs')
    expected_nodes=[4]+[4*min(90,len(geometry['black_rectangles'])-i)
                        for i in range(0,len(geometry['black_rectangles']),90)]
    if [p.get('node_count') for p in parts]!=expected_nodes:
        raise RuntimeError('READBACK_FAILED: code geometry is incomplete')
    for number,proof in enumerate(parts):
        part=current[proof['shape_id']]
        rgb=[255,255,255] if number==0 else [0,0,0]
        color=part.get('fill',{}).get('color',{})
        if (part['native_type']!=3 or part['parent_path']!=[sid] or part['layer']!=root['layer'] or
                part.get('curve')!=proof['curve'] or part.get('node_count')!=proof['node_count'] or
                proof.get('rgb')!=rgb or part.get('fill',{}).get('type')!=1 or
                [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]!=rgb or
                part.get('outline',{}).get('type')!=0):
            raise RuntimeError('READBACK_FAILED: code module geometry or paint differs')
    bounds={'x':op['x'],'y':op['y'],'width':geometry['width_mm'],'height':geometry['height_mm']}
    if any(abs(root['bounds'][key]-value)>0.00011 for key,value in bounds.items()):
        raise RuntimeError('READBACK_FAILED: code physical bounds differ')


def check_patch(before, after, operations, results, allowed_changes=None):
    """Verify changed fields and preservation of every non-target object."""
    previous = {shape["shape_id"]: shape for shape in before["shapes"]}
    current = {shape["shape_id"]: shape for shape in after["shapes"]}
    original_ids=set(previous)
    replacements={r['replaced_source_id']:r['shape_id'] for r in results if 'replaced_source_id'in r}
    def final_id(sid):
        for _ in range(len(replacements)):
            if sid not in replacements:return sid
            sid=replacements[sid]
        return sid
    previous={final_id(key):{**value,'shape_id':final_id(key)} for key,value in previous.items()}
    results=[{**r,'shape_id':final_id(r.get('shape_id'))} for r in results]
    last_source_write={r['shape_id']:r for r in results if r.get('shape_id')}
    for op,receipt in zip(operations,results):
        sid=receipt.get('shape_id')
        if op['op'] not in MESH_AFFINE_OPS or 'mesh_placement' not in previous.get(sid,{}):continue
        proof=receipt.get('mesh_affine',{})
        if proof.get('parameters')!=mesh_affine_parameters(op):
            raise RuntimeError('READBACK_FAILED: Mesh affine proof does not match requested parameters')
        if 'mesh_final_placement' not in receipt or current.get(sid,{}).get('mesh_placement')!=receipt['mesh_final_placement']:
            raise RuntimeError('READBACK_FAILED: Mesh placement changed after native batch execution')
        if receipt['mesh_final_placement'] is not None and current[sid].get('rotation_degrees')!=receipt.get('mesh_final_angle'):
            raise RuntimeError('READBACK_FAILED: Mesh angle changed after native batch execution')
    for op,receipt in zip(operations,results):
        if op['op'] not in CORNER_OP_NAMES:continue
        if receipt.get('corner_request')!=corner_parameters(op):
            raise RuntimeError('READBACK_FAILED: corner proof does not match requested parameters')
        if 'corner_final_curve' not in receipt:
            raise RuntimeError('READBACK_FAILED: corner final batch geometry is missing')
        shape=current.get(receipt['shape_id'])
        if (shape.get('curve') if shape is not None else None)!=receipt['corner_final_curve']:
            raise RuntimeError('READBACK_FAILED: corner geometry changed after native batch execution')
    permissions = {}
    bitmap_permissions={}
    expected_new = set()
    expected_deleted = set()
    symbol_permissions,symbol_new,symbol_deleted=symbol_patch_permissions(previous,current,operations,results)
    expected_new.update(symbol_new);expected_deleted.update(symbol_deleted)
    for key,fields in symbol_permissions.items():permissions.setdefault(key,set()).update(fields)
    table_permissions,table_new,table_deleted=table_patch_permissions(previous,current,operations,results)
    expected_new.update(table_new);expected_deleted.update(table_deleted)
    for key,fields in table_permissions.items():permissions.setdefault(key,set()).update(fields)
    artistic_permissions,artistic_new,artistic_deleted=artistic_edit_permissions(previous,current,operations,results)
    expected_new.update(artistic_new);expected_deleted.update(artistic_deleted)
    for key,fields in artistic_permissions.items():permissions.setdefault(key,set()).update(fields)
    for key,fields in artistic_fill_permissions(previous,current,operations,results).items():
        permissions.setdefault(key,set()).update(fields)
    detached_dimensions=set()
    master_ids=set(before.get('master_shape_ids',[]))
    for op,receipt in zip(operations,results):
        if op['op'] not in {'layer.rename','layer.delete'}:continue
        target_master=(op.get('scope')=='master')
        targets={sid for sid,shape in previous.items() if shape.get('layer')==op['layer']
                 and (sid in master_ids)==target_master}
        if op['op']=='layer.delete':
            if set(receipt.get('deleted_ids',[]))!=targets:
                raise RuntimeError('READBACK_FAILED: deleted layer identities differ from the requested scope')
            expected_deleted.update(targets)
        else:
            for sid in targets:
                if current.get(sid,{}).get('layer')!=op['name']:
                    raise RuntimeError('READBACK_FAILED: renamed layer object membership differs')
                permissions.setdefault(sid,set()).add('layer')
    for op,receipt in zip(operations,results):
        if op['op']!=DIMENSION_DETACH:continue
        detached_dimensions.add(receipt['shape_id'])
        for key,fields in verify_dimension_detach(previous,current,receipt).items():
            permissions.setdefault(key,set()).update(fields)
    field_map = {
        'fill.create_mesh': {'type','native_type','display_curve','native_shape','curve','node_count','fill','fill_details','mesh','mesh_placement','bounds'},
        'fill.set_mesh_grid': {'mesh','mesh_placement','bounds'},
        'fill.set_mesh_transparency': {'mesh'},
        MESH_NODE_OP: {'mesh','mesh_placement','bounds'},
        **{name:{'fill','fill_details'} for name in ADVANCED_FILL_OPS},
        **{name:{'bounds','curve','node_count'} for name in NODE_TOPOLOGY_OP_NAMES},
        **{name:{'bounds','bitmap'} for name in BITMAP_OPERATION_NAMES-{'bitmap.rasterize_vector'}},
        "text.set_content": {"text", "bounds", "text_overflow", "text_runs","text_flow"},
        "text.set_style": {"text_style", "bounds", "text_overflow", "text_runs","text_flow"},
        "shape.move": {"bounds", "curve", "display_curve", "native_shape"}, "shape.resize": {"bounds", "curve", "display_curve", "native_shape"},
        "shape.set_bounds": {"bounds", "curve", "display_curve", "native_shape"},
        "shape.rotate": {"bounds", "curve", "display_curve", "native_shape", "rotation_degrees"},
        "curve.set_paths": {"bounds", "curve", "node_count"},
        "curve.node_move": {"bounds","curve"}, "curve.node_set_type": {"bounds","curve"},
        "effect.create_contour":{'effects'},
        "effect.create_blend":{'effects'},"effect.create_lens":{'effects','fill'},
        "effect.create_extrude":{'effects'},"effect.create_envelope":{'effects','bounds','curve'},
        "effect.create_shadow":{'effects'},
        **{name:{'effects','bounds','curve','display_curve'} for name in
           ('effect.create_push_pull','effect.create_zipper','effect.create_twister','effect.create_perspective')},
        "fill.set_rgb": {"fill","fill_details"}, "fill.set_cmyk": {"fill","fill_details"}, "fill.remove": {"fill","fill_details"},
        "fill.set_gradient": {"fill","fill_details"},
        "transparency.set_uniform": {"transparency"}, "transparency.remove": {"transparency"},
        "outline.set": {"outline"},
        "shape.flip": {"bounds","curve","display_curve","native_shape","rotation_degrees"},
        "shape.skew": {"bounds","curve","display_curve","native_shape","rotation_degrees"},
        'shape.align':{'bounds','curve','display_curve','native_shape'},
        "connector.set_ports": {"bounds", "connection"},
        "shape.move_to_layer": {"layer"},
    }
    for op, receipt in zip(operations, results):
        kind, sid = op["op"], receipt.get("shape_id")
        if kind == ARTISTIC_CREATE:
            expected_new.update(receipt['created_ids'])
        if kind=='shape.step_repeat':
            copied=verify_repetition(previous,current,op,receipt)
            if copied!=set(receipt['created_ids']):raise RuntimeError('REPEAT_FAILED: unexpected generated scope')
            expected_new.update(copied)
        if kind in TEXT_PATH_OP_NAMES:
            pid=receipt['path_shape_id']
            if sid not in previous or sid not in current or pid not in previous or pid not in current:
                raise RuntimeError('PRESERVATION_FAILED: path edit created or deleted a participant')
            verify_text_path_patch(previous[sid],current[sid],previous[pid],current[pid],op,receipt)
            # Curved native layouts split equal-format runs per glyph. The
            # helper compares complete UTF-16 intervals before allowing that
            # representation change; no character attribute is discarded.
            permissions.setdefault(sid,set()).update({'bounds','effects','text_native_type','text_flow','text_runs'})
            permissions.setdefault(pid,set()).add('effects')
        if kind in TEXT_FLOW_OP_NAMES:
            expected_new.update(receipt.get('created_ids',[]));expected_deleted.update(receipt.get('deleted_ids',[]))
            prior=previous[sid]['text_flow']['chain_shape_ids']
            expected=set(prior)
            if kind=='text.link_frames':expected.add(receipt['target_shape_id'])
            else:expected={final_id(key) for key in expected}
            if set(receipt['flow_participant_ids'])!=expected:
                raise RuntimeError('PRESERVATION_FAILED: unexpected text flow participant')
            for key in expected:
                permissions.setdefault(key,set()).update({'text','text_runs','text_style','text_flow','text_overflow'})
        if kind in BITMAP_OPERATION_NAMES:
            expected_new.update(receipt.get('created_ids',[]));expected_deleted.update(receipt.get('deleted_ids',[]))
            fields={'bitmap.resample':{'pixel_width','pixel_height','dpi_x','dpi_y','content_digest','content_components','source_frame','crop_curve'},
                    'bitmap.convert_mode':{'mode','mode_code','native_image_type','bits_per_pixel','content_digest','content_components'},
                    'bitmap.crop':{'cropped','crop_envelope_modified','crop_curve'}}.get(kind,set())
            bitmap_permissions.setdefault(sid,set()).update(fields)
        if kind in {'shape.move','shape.resize','shape.set_bounds','shape.rotate','shape.flip','shape.skew','shape.align'} and sid:
            for key,value in previous.items():
                if key==sid or sid in value['parent_path']:
                    if 'mesh_placement' in value:
                        permissions.setdefault(key,set()).add('mesh_placement')
                        if key==sid and kind in {'shape.resize','shape.set_bounds'} and 'mesh_affine' in receipt:
                            permissions[key].add('rotation_degrees')
                    if 'bitmap'in value:
                        permissions.setdefault(key,set()).add('bitmap')
                        bitmap_permissions.setdefault(key,set()).update({'source_frame','crop_curve','dpi_x','dpi_y'})
                    for peer in value.get('text_flow',{}).get('chain_shape_ids',[]):
                        permissions.setdefault(peer,set()).update({'text_flow','text_overflow'})
                        if (peer in current and previous[peer]['text_flow'].get('frame_text')!=current[peer].get('text_flow',{}).get('frame_text')
                                and current[peer].get('text_flow',{}).get('frame_text')):
                            verify_reflow_frame_paint(previous[peer],current[peer])
                            permissions[peer].update({'fill','outline'})
        if kind in {'text.set_style','text.set_content'} and sid:
            for peer in previous.get(sid,{}).get('text_flow',{}).get('chain_shape_ids',[]):
                permissions.setdefault(peer,set()).update(field_map[kind]|({'text_style'} if kind=='text.set_content' else set()))
        if sid and sid not in previous:
            expected_new.add(sid)
        if kind == "bitmap.trace":
            expected_new.update(receipt.get("created_ids", []))
        if kind in {'shape.duplicate','shape.create_code'} or kind in CLONE_OP_NAMES:expected_new.update(receipt.get('created_ids',[]))
        if kind in DIMENSION_OPS:expected_new.update(receipt.get('created_ids',[]))
        if kind == 'effect.create_contour':expected_new.update(receipt.get('created_ids',[]))
        if kind in EFFECT_LIFECYCLE:
            expected_new.update(receipt['created_ids']);expected_deleted.update(receipt['deleted_ids'])
            owner=previous.get(sid)
            if owner is None:owner=current.get(sid)
            prior_effects=receipt['effects_before']
            selected=prior_effects[op['effect_index']-1]
            if (kind in {'effect.set_shadow','effect.set_push_pull','effect.set_zipper','effect.set_twister','effect.set_perspective'}
                    and last_source_write.get(sid) is receipt):
                verify_effect_edit(prior_effects,current[sid].get('effects'),op,
                    native_mode_reset=receipt.get('perspective_mode_reset'))
            roots={part[k] for part in selected.values() if isinstance(part,dict)
                   for k in ('group_id','bevel_group_id') if k in part}
            old_generated={k for k,s in previous.items() if k in roots or roots.intersection(s['parent_path'])}
            # The receipt's generated scope comes from native before readback,
            # and is checked again against the transaction's original graph.
            if not set(receipt['generated_ids_before']).issuperset(old_generated):raise RuntimeError('PRESERVATION_FAILED: missing generated effect scope')
            if kind=='effect.separate' and selected['native_type']==5:
                parts=receipt.get('separated_shadow_parts',[])
                old_leaves=old_generated-roots
                if (len(parts)!=1 or {part['old_id'] for part in parts}!=old_leaves
                        or set(receipt['created_ids'])!={part['new_id'] for part in parts}
                        or set(receipt['deleted_ids'])!=old_generated):
                    raise RuntimeError('PRESERVATION_FAILED: separated shadow dependency mapping differs')
                for part in parts:
                    verify_separated_shadow_part(previous[part['old_id']],current[part['new_id']],part['transparency'])
                old_order=[s['shape_id'] for s in before['shapes'] if s['shape_id'] not in old_generated]
                new_order=[s['shape_id'] for s in after['shapes'] if s['shape_id'] not in receipt['created_ids']]
                if old_order!=new_order:raise RuntimeError('PRESERVATION_FAILED: shadow separation reordered unrelated objects')
                siblings=[s['shape_id'] for s in after['shapes'] if not s['parent_path'] and s['layer']==current[sid]['layer']]
                if siblings.index(parts[0]['new_id'])!=siblings.index(sid)+1:
                    raise RuntimeError('READBACK_FAILED: static shadow is not immediately behind its controller')
            for k in receipt['effect_participant_ids']:permissions.setdefault(k,set()).add('effects')
            if kind=='effect.separate' and selected['native_type']==0:
                for key in ('start_shape_id','end_shape_id'):
                    peer=selected['blend'][key]
                    old_effects=previous[peer].get('effects') or []
                    matches=[i for i,e in enumerate(old_effects,1) if e.get('native_type')==0
                             and e['blend']['group_id']==selected['blend']['group_id']]
                    if len(matches)!=1:raise RuntimeError('READBACK_FAILED: missing unique blend controller relationship')
                    verify_effect_edit(old_effects,current[peer].get('effects'),{'op':kind,'effect_index':matches[0]})
                for k in roots:
                    if k not in current or current[k]['native_type']!=7:
                        raise RuntimeError('READBACK_FAILED: separated blend is not an ordinary native group')
                    permissions.setdefault(k,set()).update({'type','native_type','fill','outline'})
            else:
                for k in old_generated & current.keys():
                    permissions.setdefault(k,set()).update({'bounds','curve','display_curve','node_count','fill','outline','native_styles','native_shape'})
                    if kind=='effect.separate':permissions[k].update({'type','native_type'})
                    if kind=='effect.set_shadow':
                        permissions[k].add('embedded_mask_resource')
                        # Corel rotates its generated shadow when the requested
                        # shadow direction changes. Keep controllers and peers
                        # protected, and do not authorize opacity-only rotation.
                        observed=receipt['effects_after'][op['effect_index']-1]['shadow']
                        if any(argument in op and selected['shadow'][field]!=observed[field]
                               for argument,field in (('kind','Type'),('perspective_angle_degrees','PerspectiveAngle'))):
                            permissions[k].add('rotation_degrees')
            if selected['native_type']==2:permissions.setdefault(sid,set()).update({'bounds','curve','display_curve'})
            if selected['native_type'] in {7,8} and kind!='effect.bake':permissions.setdefault(sid,set()).update({'bounds','curve','display_curve'})
            if kind=='effect.bake':
                verify_baked_shape(previous[sid],current[sid],receipt)
                permissions.setdefault(sid,set()).update({'type','native_type','curve','display_curve','native_shape','node_count'})
        if kind in CREATE_EFFECT_TYPES:
            expected_new.update(receipt.get('created_ids',[]))
            if kind=='effect.create_blend':
                other=op['other_shape_id']
                other=other if other in current else next(k for k,s in current.items() if s['name']==other)
                if set(receipt['effect_participant_ids'])!={sid,other}:raise RuntimeError('PRESERVATION_FAILED: unexpected effect participant')
                permissions.setdefault(other,set()).add('effects')
        if kind == "shape.delete":
            expected_deleted.add(sid)
            expected_deleted.update(key for key, shape in previous.items() if sid in shape["parent_path"])
            if 'dimension'in previous.get(sid,{}):expected_deleted.add(previous[sid]['dimension']['label_id'])
        if sid:
            permissions.setdefault(sid, set()).update(field_map.get(kind, set()))
            if kind=='bitmap.convert_mode' and op['mode']=='black_white':
                permissions[sid].update({'fill','outline'})
                if sid in previous and sid in current and not any(
                        later.get('shape_id')==sid and following['op'] in {'fill.set_rgb','fill.set_cmyk','fill.remove','fill.set_gradient','outline.set','bitmap.convert_mode'}
                        for following,later in list(zip(operations,results))[operations.index(op)+1:]):
                    paint_before={**current[sid],**{field:previous[sid][field] for field in ('fill','outline')}}
                    paint_before['native_styles']={**current[sid].get('native_styles',{}),
                        **{field:previous[sid].get('native_styles',{}).get(field,{}) for field in ('fill','outline')}}
                    verify_monochrome_paint(paint_before,current[sid])
            if kind=='text.set_style' and any(k in op for k in ('alignment','character_spacing','word_spacing','line_spacing')):
                permissions[sid].add('paragraph_style')
        if kind == "shape.group":
            for target in op["shape_ids"]:
                key = target if target in previous else next((k for k, s in previous.items() if s["name"] == target), target)
                permissions.setdefault(key, set()).update({"parent_path", "layer"})
        if kind=='shape.ungroup':
            removed={sid}
            if op['recursive']:
                removed.update(key for key,s in previous.items() if sid in s['parent_path'] and s['native_type']==7)
            expected_deleted.update(removed)
            for key,s in previous.items():
                if sid in s['parent_path'] and key not in removed:
                    permissions.setdefault(key,set()).add('parent_path')
                    wanted=[p for p in s['parent_path'] if p not in removed]
                    if current.get(key,{}).get('parent_path')!=wanted:raise RuntimeError('READBACK_FAILED: ungrouped parent path differs')
        if kind=='powerclip.add':
            container_id=op['container_id']
            if container_id not in previous:container_id=next(k for k,s in previous.items() if s['name']==container_id)
            for key,s in previous.items():
                if key==sid or sid in s['parent_path']:
                    permissions.setdefault(key,set()).add('parent_path')
                    wanted=[container_id,'powerclip',*s['parent_path']]
                    if current.get(key,{}).get('parent_path')!=wanted:raise RuntimeError('READBACK_FAILED: PowerClip content parent differs')
        if kind=='powerclip.extract':
            prefix=[*previous[sid]['parent_path'],sid,'powerclip']
            for key,s in previous.items():
                if s['parent_path'][:len(prefix)]==prefix:
                    permissions.setdefault(key,set()).add('parent_path')
                    if current.get(key,{}).get('parent_path')!=s['parent_path'][len(prefix):]:raise RuntimeError('READBACK_FAILED: extracted parent path differs')
    for key,fields in clone_patch_permissions(previous,current,operations,results).items():
        permissions.setdefault(key,set()).update(fields)
    if allowed_changes is not None:
        explicit = {}
        for item in allowed_changes:
            key = final_id(str(item["object_id"]))
            fields = set(item["properties"])
            if "text_bounds" in fields:
                fields.remove("text_bounds")
                fields.add("bounds")
            explicit[key] = fields
        for key in permissions:
            permissions[key].intersection_update(explicit.get(key, set()))
    # Moving a group changes the layer of its nested children as a consequence,
    # while keeping their hierarchy and all other fields protected.
    moved_layers = {}
    for op, receipt in zip(operations, results):
        sid = receipt.get("shape_id")
        if op["op"] == "shape.move_to_layer" and sid:
            moved_layers[sid] = op["layer"]
    for sid, layer in list(moved_layers.items()):
        if "layer" in permissions.get(sid, set()):
            for key, item in previous.items():
                if sid in item.get("parent_path", []):
                    permissions.setdefault(key, set()).add("layer")
                    moved_layers.setdefault(key, layer)
    for sid, layer in moved_layers.items():
        if sid in current and current[sid].get("layer") != layer:
            raise RuntimeError(f"READBACK_FAILED: destination layer differs for {sid}")
    if moved_layers and all(op["op"] in {"shape.move_to_layer", "layer.create"} for op in operations):
        before_order = [item["shape_id"] for item in before["shapes"] if item["shape_id"] not in moved_layers]
        after_order = [item["shape_id"] for item in after["shapes"] if item["shape_id"] not in moved_layers]
        if before_order != after_order:
            raise RuntimeError("PRESERVATION_FAILED: relative order of unmoved objects changed")
    # Parent bounding boxes and native attached connector endpoints are
    # mechanically derived from the edited target, rather than unrelated edits.
    for key in list(permissions):
        for ancestor in previous.get(key, {}).get("parent_path", []):
            if ancestor in previous:
                permissions.setdefault(ancestor, set()).add("bounds")
    for op,receipt in zip(operations,results):
        sid=receipt.get('shape_id')
        if op['op'] not in {'shape.move','shape.align'} or sid not in previous:continue
        old,new=previous[sid]['bounds'],current[sid]['bounds'];dx=new['x']-old['x'];dy=new['y']-old['y']
        for key,s in previous.items():
            if sid not in s['parent_path']:continue
            permissions.setdefault(key,set()).update({'bounds','curve','display_curve','native_shape'})
            expected={**s['bounds'],'x':s['bounds']['x']+dx,'y':s['bounds']['y']+dy}
            if any(abs(current[key]['bounds'][k]-v)>0.001 for k,v in expected.items()):
                raise RuntimeError('READBACK_FAILED: contained object translation differs')
    for key, shape in previous.items():
        relation = shape.get("connection", {})
        if any(target in permissions for target in (relation.get("source_id"), relation.get("target_id")) if target):
            permissions.setdefault(key, set()).update({"bounds", "connection"})
            if relation and current.get(key, {}).get("connection"):
                for field in ("source_id", "target_id"):
                    if relation[field] != current[key]["connection"][field]:
                        raise RuntimeError("PRESERVATION_FAILED: connector relationship changed")
    for field in ("canvas", "native_unit", "reference_point",'color_context'):
        if before.get(field) != after.get(field):
            raise RuntimeError(f"PRESERVATION_FAILED: document/page setting changed: {field}")
    verify_page_layout(before,after,operations)
    dimension_edits={r['shape_id']:op for op,r in zip(operations,results) if op['op']=='dimension.set_options'}
    dimension_scopes=set()
    for root in previous.keys() & current.keys():
        if root in detached_dimensions:continue
        if 'dimension'not in previous[root]:continue
        dim=previous[root]['dimension'];related={root,dim['label_id'],*(p['shape_id'] for p in dim['points'].values())}
        authorized=root in dimension_edits or any(
            permissions.get(key,set()) & {'bounds','curve','native_shape','text_style','text'}
            for sid in related for key in [sid,*previous.get(sid,{}).get('parent_path',[])])
        if not authorized:continue
        dimension_scopes.add(root)
        old_children={key for key,s in previous.items() if root in s['parent_path']}
        new_children={key for key,s in current.items() if root in s['parent_path']}
        expected_new.update(new_children-old_children);expected_deleted.update(old_children-new_children)
        for key in old_children & new_children:
            permissions.setdefault(key,set()).update({'bounds','curve','node_count','rotation_degrees','display_curve'})
        permissions.setdefault(root,set()).update({'bounds','display_curve'})
    net_new=expected_new-expected_deleted
    net_deleted=expected_deleted-expected_new
    if current.keys() - original_ids != net_new:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object creation")
    if original_ids - current.keys() != net_deleted:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object deletion")
    for op,receipt in zip(operations,results):
        if op['op']!='shape.order':continue
        sid=receipt['shape_id'];target=previous[sid]
        siblings=lambda state:[s['shape_id'] for s in state['shapes'] if s['parent_path']==target['parent_path'] and s['layer']==target['layer']]
        expected=siblings(before);old_index=expected.index(sid);expected.remove(sid)
        position=op['position']
        if position=='front':new_index=0
        elif position=='back':new_index=len(expected)
        elif position=='forward':new_index=max(0,old_index-1)
        elif position=='backward':new_index=min(len(expected),old_index+1)
        else:
            reference=op['reference_id']
            if reference not in previous:reference=next(k for k,s in previous.items() if s['name']==reference)
            new_index=expected.index(reference)+(position=='behind')
        expected.insert(new_index,sid)
        if siblings(after)!=expected:raise RuntimeError('READBACK_FAILED: requested object order differs')
        if [s['shape_id'] for s in before['shapes'] if s['shape_id']!=sid]!=[s['shape_id'] for s in after['shapes'] if s['shape_id']!=sid]:
            raise RuntimeError('PRESERVATION_FAILED: relative order of unmoved objects changed')
    empty_refills = {r.get('shape_id') for op, r in zip(operations, results)
                     if op['op'] == 'text.set_content'}
    changes = []
    for key in previous.keys() & current.keys():
        if key in detached_dimensions:continue
        if 'dimension'not in previous[key]:continue
        old,new=previous[key]['dimension'],current[key].get('dimension')
        if new is None:raise RuntimeError('PRESERVATION_FAILED: native dimension state disappeared')
        if old!=new or key in dimension_edits:
            if key not in dimension_scopes:raise RuntimeError('PRESERVATION_FAILED: unrequested dimension reflow')
            label=old['label_id']
            verify_dimension_graph(old,new,previous[label],current[label],dimension_edits.get(key),previous,current)
            permissions.setdefault(key,set()).update({'dimension','bounds','display_curve'})
            permissions.setdefault(label,set()).update({'text','text_runs','bounds','rotation_degrees','text_flow','text_overflow','text_style'})
    for key in previous.keys() & current.keys():
        old_bitmap=previous[key].get('bitmap',{});new_bitmap=current[key].get('bitmap',{})
        bitmap_changes={name for name in old_bitmap.keys()|new_bitmap.keys() if old_bitmap.get(name)!=new_bitmap.get(name)}
        forbidden_bitmap=bitmap_changes-bitmap_permissions.get(key,set())
        if forbidden_bitmap:raise RuntimeError(f'PRESERVATION_FAILED: object {key} changed protected bitmap fields {sorted(forbidden_bitmap)}')
        old_styles=previous[key].get('native_styles',{})
        new_styles=current[key].get('native_styles',{})
        style_changes={name for name in old_styles.keys()|new_styles.keys() if old_styles.get(name)!=new_styles.get(name)}
        forbidden_styles={name for name in style_changes if style_field(name) not in permissions.get(key,set())}
        if ('character' in forbidden_styles and key in empty_refills
                and empty_cjk_refill_character_unchanged(previous[key], current[key])):
            forbidden_styles.remove('character')
        if forbidden_styles:
            details={name:differences(old_styles.get(name),new_styles.get(name))[:3] for name in sorted(forbidden_styles)}
            raise RuntimeError(f'PRESERVATION_FAILED: object {key} changed native styles {details}')
        changed = {field for field in previous[key].keys() | current[key].keys()
                   if previous[key].get(field) != current[key].get(field)}
        changed.discard('native_styles')
        disallowed = changed - permissions.get(key, set())
        if disallowed:
            detail = {field: {"before": previous[key].get(field), "after": current[key].get(field)} for field in sorted(disallowed)}
            raise RuntimeError(f"PRESERVATION_FAILED: object {key} changed protected fields {detail}")
        if changed:
            changes.append({"shape_id": key, "properties": sorted(changed)})
    last_bitmap={receipt['shape_id']:receipt['bitmap_after'] for op,receipt in zip(operations,results) if op['op'] in BITMAP_OPERATION_NAMES}
    # Flow operations verify opaque control paints inside the command group
    # with native CompareWith. Check complete final style records here, after
    # EndGroup, where resource/paint materialization cannot disturb native undo.
    from core.text_flow import slice_runs,rich_text_difference
    for op,receipt in zip(operations,results):
        if op['op'] not in TEXT_FLOW_OP_NAMES:continue
        source=previous[receipt['shape_id']]
        if op['op']=='text.link_frames':
            wanted=source['text_runs']
            targets=receipt['flow_participant_ids']
            for key in targets:
                if rich_text_difference(wanted,current[key]['text_runs']) is not None:
                    raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final linked story differs')
            continue
        interval=receipt['detached_interval_utf16'];start=interval['start'];count=interval['count']
        original=source['text_runs'];length=sum(row['Length'] for row in original)
        wanted=slice_runs(original,start,start+count)
        detail=rich_text_difference(wanted,current[receipt['shape_id']]['text_runs'])
        if detail is not None:raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final detached style differs: '+str(detail))
        wanted=slice_runs(original,0,start)
        wanted.extend({**row,'Start':row['Start']+start} for row in slice_runs(original,start+count,length))
        wanted=slice_runs(wanted,0,length-count)
        for key in receipt['remaining_chain_shape_ids']:
            detail=rich_text_difference(wanted,current[key]['text_runs'])
            if detail is not None:raise RuntimeError('TEXT_FORMAT_PRESERVATION_FAILED: final remaining style differs: '+str(detail))
    last_fill={}
    for op,receipt in zip(operations,results):
        if op['op'].startswith('fill.'):
            last_fill.pop(receipt.get('shape_id'),None)
            if op['op'] in ADVANCED_FILL_OPS:last_fill[receipt['shape_id']]=receipt
    for sid,receipt in last_fill.items():
        if current.get(sid,{}).get('fill_details')!=receipt.get('fill_details'):
            raise RuntimeError('READBACK_FAILED: final native fill details differ from the verified operation')
        if 'fill_style'in receipt and current.get(sid,{}).get('native_styles',{}).get('fill')!=receipt['fill_style']:
            raise RuntimeError('READBACK_FAILED: final copied fill style differs')
    for sid,wanted in last_bitmap.items():
        actual=current.get(sid,{}).get('bitmap')
        if actual is None:raise RuntimeError('READBACK_FAILED: bitmap result disappeared')
        for key in wanted:
            if key not in {'source_frame','crop_curve','dpi_x','dpi_y'} and actual.get(key)!=wanted[key]:
                raise RuntimeError(f'READBACK_FAILED: final bitmap {key} differs from verified native operation: {wanted[key]!r} != {actual.get(key)!r}')
    # A font-family request is not permission to reset bold/italic/size or move
    # the text. Check final intent in addition to the broad field allowlist.
    text_intent={}
    for op,receipt in zip(operations,results):
        sid=receipt.get('shape_id')
        if sid not in previous or op['op'] not in {'text.set_style','text.set_content'} or 'start'in op:
            continue
        desired=text_intent.setdefault(sid,dict(previous[sid].get('text_style',{})))
        if op['op']=='text.set_style':
            for argument,field in [('font_family','Font'),('font_size_pt','Size'),('bold','Bold'),('italic','Italic')]:
                if argument in op:desired[field]=op[argument]
    for sid,desired in text_intent.items():
        shape=current[sid];actual=shape['text_style']
        for field in ('Size','Bold','Italic'):
            if desired.get(field) is not None and abs(float(actual[field])-float(desired[field]))>0.001:
                raise RuntimeError(f'READBACK_FAILED: unrequested text style change: {sid}/{field}')
        if actual.get('Font')!=desired.get('Font'):
            from core.fonts import glyph_coverage
            resolved=glyph_coverage(str(desired['Font']),shape.get('text','')).get('resolved_font')
            if str(actual.get('Font','')).casefold() not in {str(desired.get('Font','')).casefold(),str(resolved or '').casefold()}:
                raise RuntimeError(f'READBACK_FAILED: requested text font differs for {sid}')
        geometry_requested=any(receipt.get('shape_id')==sid and op['op'] in
            {'shape.move','shape.resize','shape.rotate','shape.set_bounds'} for op,receipt in zip(operations,results))
        if not geometry_requested and any(abs(shape['bounds'][key]-previous[sid]['bounds'][key])>0.001 for key in ('x','y')):
            raise RuntimeError(f'READBACK_FAILED: unrequested text movement for {sid}')
    for op, receipt in zip(operations, results):
        shape = current.get(receipt.get("shape_id"))
        kind = op["op"]
        if shape is None:
            continue
        if kind == "text.set_content" and shape.get("text") != op["value"]:
            raise RuntimeError("READBACK_FAILED: text change did not take effect")
        if kind in SPECIAL_FILL_OPS:verify_special_fill(shape.get('fill_details',{}),op)
        if kind in MESH_FILL_OPS:verify_mesh_intent(shape,op)
        if kind in {'fill.create_mesh','fill.set_mesh_grid'}:
            verify_mesh_grid_bounds(previous[receipt['shape_id']],shape)
        if kind == 'fill.set_mesh_transparency':
            verify_mesh_transparency_patch(previous[receipt['shape_id']]['mesh'], shape['mesh'], op, receipt['mesh_rgb_before'])
        if kind == MESH_NODE_OP:verify_mesh_node_result(shape,receipt)
        if kind in {'fill.set_mesh_grid',MESH_NODE_OP} and 'mesh_placement' in previous[receipt['shape_id']]:
            verify_mesh_intrinsic_placement(previous[receipt['shape_id']],shape)
        if kind == ARTISTIC_CREATE:verify_calligraphic(current,op,receipt)
        if kind == 'shape.create_code':verify_created_code(current,op,receipt)
        if kind == 'shape.create_spiral':
            proof=receipt.get('native_spiral',{})
            if (shape.get('native_type')!=3 or shape.get('node_count')!=4*op['revolutions']+1
                    or shape.get('curve')!=proof.get('curve')):
                raise RuntimeError('READBACK_FAILED: native spiral geometry differs')
            if any(abs(shape['bounds'][key]-op['bounds'][key])>.0002 for key in ('x','y','width','height')):
                raise RuntimeError('READBACK_FAILED: native spiral bounds differ')
        if kind in DIMENSION_OPS-{DIMENSION_DETACH}:
            verify_dimension_requested(shape.get('dimension',{}),op,receipt)
            label_id=shape['dimension']['label_id']
            if label_id not in current or current[label_id]['native_type']!=6:
                raise RuntimeError('READBACK_FAILED: native dimension label is missing')
            if kind.startswith('dimension.create_'):
                from core.fonts import glyph_coverage
                font=glyph_coverage(op['font_family'],current[label_id]['text'])
                names={op['font_family'].casefold(),str(font['resolved_font']).casefold()}
                for row in current[label_id]['text_runs']:
                    if str(row['Font']).casefold() not in names or abs(row['Size']-op['font_size_pt'])>.001:
                        raise RuntimeError('READBACK_FAILED: dimension glyph font/size differs')
                    fill=row['native_styles']['character']['fill']
                    if str(fill.get('type'))!='1' or fill.get('primaryColor')!=receipt['dimension_text_color']:
                        raise RuntimeError('READBACK_FAILED: dimension text ink differs')
        if kind in {'shape.create_arc','shape.create_pie'}:
            verify_created_arc(shape.get('native_shape',{}),op)
        if kind=='effect.create_contour':verify_contour(shape.get('effects'),op)
        if kind in CREATE_EFFECT_TYPES:
            template=None
            if kind=='effect.create_envelope':
                template_id=op['template_id'];template=next(s['curve'] for s in current.values() if s['shape_id']==template_id or s['name']==template_id)
            verify_effect(shape.get('effects'),op,participants=receipt.get('effect_participant_ids'),template_curve=template)
            if kind=='effect.create_lens' and receipt['shape_id'] in previous:
                verify_lens_paint(previous[receipt['shape_id']]['fill'],shape['fill'],op)
        if kind in {"text.create_frame", "text.create_artistic"}:
            if op.get('paragraph_effects'):
                from core.paragraph_effects import verify_created_paragraph_effects
                verify_created_paragraph_effects(shape,op,receipt)
            elif shape.get("text") != op["text"]:
                raise RuntimeError("READBACK_FAILED: created text differs")
            if shape["bounds"]["width"] > op["bounds"]["width"] + 0.01 or shape["bounds"]["height"] > op["bounds"]["height"] + 0.01:
                raise RuntimeError(f"TEXT_DOES_NOT_FIT: {op.get('name') or receipt.get('shape_id')} "
                    f"needs {shape['bounds']['width']} x {shape['bounds']['height']} mm; "
                    f"available {op['bounds']['width']} x {op['bounds']['height']} mm")
            if shape.get("text_overflow"):
                raise RuntimeError("TEXT_OVERFLOW: Corel reports a paragraph overflow")
        desired = {}
        if kind in {"shape.create_rectangle", "shape.create_ellipse", "shape.set_bounds", "bitmap.import"}:
            desired = op["bounds"]
        elif kind == "shape.move":
            desired = {key: op[key] for key in ("x", "y")}
        elif kind == "shape.resize":
            desired = {key: op[key] for key in ("width", "height")}
        elif kind=='shape.align':
            reference={'x':0,'y':0,'width':after['canvas']['width'],'height':after['canvas']['height']}
            if op['reference']=='shape':
                target=op['reference_id']
                reference=next(s['bounds'] for s in after['shapes'] if s['shape_id']==target or s['name']==target)
            box=shape['bounds']
            if op.get('horizontal'):
                desired['x']=reference['x']+{'left':0,'center':0.5,'right':1}[op['horizontal']]*(reference['width']-box['width'])
            if op.get('vertical'):
                desired['y']=reference['y']+{'top':0,'center':0.5,'bottom':1}[op['vertical']]*(reference['height']-box['height'])
        if any(abs(shape["bounds"][key] - value) > 0.001 for key, value in desired.items()):
            raise RuntimeError(f"READBACK_FAILED: requested geometry differs for {receipt['shape_id']}: requested {desired}, actual {shape['bounds']}")
    return {"protected_objects_unchanged": True, "changed": changes,
            "created": sorted(net_new), "deleted": sorted(net_deleted)}
