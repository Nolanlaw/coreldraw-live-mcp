"""Native v21 page background and master-layer state, without changing the host."""


def layer_record(layer):
    return {'name': str(layer.Name), 'visible': bool(layer.Visible),
            'editable': bool(layer.Editable), 'printable': bool(layer.Printable),
            'master': bool(layer.Master), 'special': bool(layer.IsSpecialLayer)}


def native_page_layout(doc, page):
    if not hasattr(doc, '_oleobj_'):
        return {}
    value = {'background': {'mode': int(page.Background),
        'color': str(page.Color.ToString()), 'print_export': bool(page.PrintExportBackground)}}
    if int(page.Index) != 0:
        value['all_layers'] = [layer_record(layer) for layer in page.AllLayers]
        value['master_layers'] = [row for row in value['all_layers'] if row['master']]
    return value


def master_snapshot(doc, inspect_page, *, first_page=None):
    if not hasattr(doc, '_oleobj_'):
        return None
    from core.coordinates import PageGeometry
    from copy import deepcopy
    first = (inspect_page(doc, 1, max_shapes=100000, curve_detail=False)
             if first_page is None else first_page)
    value = inspect_page(doc, -1, max_shapes=100000, curve_detail=False,
                         _geometry=PageGeometry.read(doc, doc.Pages(1)))
    if first['truncated'] or value['truncated']:
        raise RuntimeError('Master page exceeds the verified inspection scope')
    projected = {shape['shape_id']: shape for shape in first['shapes']}
    shapes = []
    for shape in value['shapes']:
        row = deepcopy(projected.get(shape['shape_id'], shape))
        row['page'] = 0
        shapes.append(row)
    return {'canvas': first['canvas'], 'layers': value['layers'], 'shapes': shapes,
            'coordinate_page_index': 1}
