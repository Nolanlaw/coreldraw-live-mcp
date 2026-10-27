"""Resolve SVG language switches before the Corel 2019 importer.

The first matching child rule follows W3C SVG 1.1 section 5.8.2. Geometry,
style, transforms and IDs are left intact. The caller retains the raw input.
"""
import re
import xml.etree.ElementTree as ET

SVG = 'http://www.w3.org/2000/svg'


def normalize_corel_svg_export(source: bytes):
    """Remove only v21's malformed serialization of Sodipodi editor metadata.

    Never recover arbitrary XML or drop rendering nodes. Validate the complete
    result before the caller writes it; valid SVG bytes remain untouched.
    """
    try:
        root = ET.fromstring(source)
        count = 0
        result = source
    except ET.ParseError:
        text = source.decode('utf-8-sig')
        prefixes = re.findall(r'''xmlns:([A-Za-z_][\w.-]*)\s*=\s*['"]http://sodipodi\.sourceforge\.net/DTD/sodipodi-0\.dtd['"]''', text)
        count = 0
        for prefix in prefixes:
            p = re.escape(prefix)
            pattern = r'<' + p + r':linespacing="\d+(?:\.\d+)?%"\s+' + p + r':role="line"\s+COREL_TOKEN\s*/>'
            text, removed = re.subn(pattern, '', text)
            count += removed
        if not count:
            raise ValueError('Native SVG export is malformed; no recognized editor-metadata repair')
        result = text.encode('utf-8')
        root = ET.fromstring(result)
    if root.tag != f'{{{SVG}}}svg':
        raise ValueError('Native export did not produce an SVG root')
    return result, {'export_xml_verified': True, 'editor_metadata_tokens_removed': count}


def prepare_svg_language(source: bytes, language: str = 'en'):
    if b'<!ENTITY' in source.upper():
        raise ValueError('Entity declarations are not supported')
    root = ET.fromstring(source)
    if root.tag != f'{{{SVG}}}svg':
        raise ValueError('Expected an SVG root')
    count = 0
    for switch in list(root.iter(f'{{{SVG}}}switch')):
        chosen = None
        for child in switch:
            if child.get('requiredFeatures') or child.get('requiredExtensions'):
                raise ValueError('Resolve requiredFeatures/requiredExtensions explicitly before native import')
            requested = [x.strip().lower() for x in child.get('systemLanguage', '').split(',') if x.strip()]
            preferred = language.lower()
            if not requested or any(preferred == x or preferred.startswith(x + '-') for x in requested):
                chosen = child
                break
        for child in list(switch):
            if child is not chosen:
                switch.remove(child)
        switch.tag = f'{{{SVG}}}g'
        count += 1
    ET.register_namespace('', SVG)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True), {'language':language, 'switches_resolved':count}
