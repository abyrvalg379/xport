# -*- coding: utf-8 -*-
"""H2B glTF: выгрузка анимированных KineFX-персонажей в .glb.

Скрипт выполняется на стороне Houdini через hrpyc, поэтому модуль не
импортирует bpy и проверяется статически в headless-смоуке.

Почему именно так (проверено headless 11.12):
- у `kinefx::fbxcharacterimport` скелет (output 2) статичен, анимация живёт
  в иерархии (output 3) — animated pose берётся оттуда;
- без фильтра `mixamorig:*` control-кости дают 10 корней, и glTF-экспорт
  падает с «multiple top level joints»;
- `cliprangemode='useattrib'` берёт диапазон клипа (1–30); 'on' увозит
  кадры сцены (240), 'off' — без анимации.
"""

BASE_SNIPPET = '''
import hou
import os
import json
import re
import time

base_dir = {base!r}
out_dir = os.path.join(base_dir, 'geo', 'h2b')
try:
    os.makedirs(out_dir, exist_ok=True)
except Exception:
    out_dir = os.path.join(os.path.expanduser('~'), 'geo', 'h2b')
    os.makedirs(out_dir, exist_ok=True)

REST_SNIPPET = 'if (!match("mixamorig:*", s@name)) removepoint(0, @ptnum);'
ANIM_SNIPPET = ('if (s@fbx_node_type != "Skeleton") removepoint(0, @ptnum);\\n'
                'if (!match("mixamorig:*", s@name)) removepoint(0, @ptnum);')


def _ensure(parent, name, node_type):
    node = parent.node(name)
    if node is not None and node.type().name() != node_type:
        node.destroy()
        node = None
    if node is None:
        node = parent.createNode(node_type, name)
    return node


def _character_name(payload):
    name = os.path.splitext(os.path.basename(payload or ''))[0]
    name = re.sub(r'_v\\d+$', '', name)
    name = re.sub(r'_rig$', '', name)
    return name or 'character'


def _material_info(fbx):
    """Карты FBX-материала: glTF-экспорт теряет roughness/metallic.

    `material_override` на примах скина — JSON от FBX-импорта с путями
    всех четырёх карт (в т.ч. rough_texture и reflect_texture); его
    формат нестрогий (висячие запятые), поэтому чистим перед разбором.
    """
    try:
        _geo = fbx.geometry(0)
        _prims = _geo.prims()
        if not _prims:
            return None
        _prim = _prims[0]
        _raw = _prim.attribValue('material_override') or ''
        if not _raw:
            return None
        try:
            _data = json.loads(_raw)
        except Exception:
            _data = json.loads(_raw.replace(',}}', '}}').replace(',]', ']'))
        return {{
            'name': _prim.attribValue('fbx_material_name') or '',
            'base': _data.get('basecolor_texture') or '',
            'rough': _data.get('rough_texture') or '',
            'metallic': _data.get('reflect_texture') or '',
            'normal': _data.get('baseNormal_texture') or '',
        }}
    except Exception:
        return None


characters = []
for _fbx in hou.node('/obj').allSubChildren():
    try:
        if _fbx.type().name() != 'kinefx::fbxcharacterimport':
            continue
    except Exception:
        continue
    _parent = _fbx.parent()
    try:
        _rest = _ensure(_parent, 'b2h_gltf_rest', 'attribwrangle')
        _anim = _ensure(_parent, 'b2h_gltf_anim', 'attribwrangle')
        _rop = _ensure(_parent, 'b2h_gltf_out',
                       'kinefx::rop_gltfcharacteroutput')
        _rest.parm('snippet').set(REST_SNIPPET)
        _anim.parm('snippet').set(ANIM_SNIPPET)
        _rest.setInput(0, _fbx, 1)
        _anim.setInput(0, _fbx, 2)
        _rop.setInput(0, _fbx, 0)
        _rop.setInput(1, _rest)
        _rop.setInput(2, _anim)
        _rop.parm('exporttype').set('glb')
        _rop.parm('texturesource').set('export')
        _rop.parm('imageformat').set('originalpng')
        _rop.parm('exportmaterials').set(1)
        _rop.parm('exportmeshname').set(1)
        _rop.parm('meshnamesource').set('attribute')
        _rop.parm('meshnameattribute').set('name')
        _rop.parm('exportjointnames').set(1)
        _rop.parm('cliprangemode').set('useattrib')
        _rest.setPosition((_fbx.position()[0] + 2.0, _fbx.position()[1] - 1.0))
        _anim.setPosition((_fbx.position()[0] + 2.0, _fbx.position()[1] - 2.0))
        _rop.setPosition((_fbx.position()[0] + 4.0, _fbx.position()[1] - 1.5))
        _payload = _fbx.parm('fbxfile').eval()
        _name = _character_name(_payload)
        _target = os.path.join(out_dir, _name + '.glb').replace('\\\\', '/')
        _rop.parm('filepath').set(_target)
        _rop.parm('execute').pressButton()
        _errors = [str(e) for e in _rop.errors()]
        _error = _errors[0] if _errors else None
        if not _error and not os.path.isfile(_target):
            _error = 'file not written'
        characters.append({{'name': _name, 'file': _target,
                           'ok': _error is None, 'error': _error,
                           'material': _material_info(_fbx)}})
    except Exception as _exc:
        characters.append({{'name': _fbx.name(), 'file': '', 'ok': False,
                           'error': str(_exc)}})

_manifest = os.path.join(out_dir, 'h2b_gltf.json')
try:
    with open(_manifest, 'w', encoding='utf-8') as _fh:
        json.dump({{'characters': characters, 'time': time.time()}}, _fh)
    _written = True
except Exception:
    _written = False

if not characters:
    _result = 'EMPTY'
elif all(c['ok'] for c in characters) and _written:
    _result = 'OK'
else:
    _result = 'ERR'
'''


def export_script(base_dir):
    """Скрипт для connection.execute(); статус — в последней строке."""
    path = str(base_dir).replace('\\', '/')
    return BASE_SNIPPET.format(base=path)
