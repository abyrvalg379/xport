# -*- coding: utf-8 -*-
"""H2B USD: экспорт displayed LOP из /stage в flattenstage-crate.

Скрипт выполняется на стороне Houdini через hrpyc, поэтому модуль не
импортирует bpy и проверяется статически в headless-смоуке.
"""

EXPORT_SCRIPT = '''
import hou
import os

target = {target!r}
stage = hou.node('/stage')
if stage is None:
    _result = 'NO_STAGE'
else:
    displayed = []
    for _n in stage.children():
        try:
            if hasattr(_n, 'isDisplayFlagSet') and _n.isDisplayFlagSet():
                displayed.append(_n)
        except Exception:
            pass
    if not displayed:
        _result = 'NO_DISPLAY'
    else:
        _src = displayed[0]
        _rop = stage.node('b2h_h2b_usd_rop')
        if _rop is None:
            _rop = stage.createNode('usd_rop', 'b2h_h2b_usd_rop')
        _rop.setInput(0, _src)
        _rop.parm('lopoutput').set(target)
        _rop.parm('savestyle').set('flattenstage')
        try:
            _rop.parm('trange').set(0)
        except Exception:
            pass
        _rop.parm('execute').pressButton()
        _result = 'OK' if os.path.isfile(target) else 'NOT_WRITTEN'
_result
'''


MATERIAL_PATCH = '''
def _b2h_enrich_preview_material(path):
    """Дополняет UsdPreviewSurface картами metallic и normal из Karma-материала.

    Blender читает только UsdPreviewSurface, а H2B пишет в него лишь base
    color и roughness; остальные карты берём из соседнего surfaceshader.
    """
    from pxr import Sdf, Usd, UsdShade
    stage = Usd.Stage.Open(path)
    if stage is None:
        return 0

    def _conn(shader, name):
        sources = shader.GetInput(name).GetConnectedSources()
        if sources and sources[0]:
            return sources[0][0].source.GetPrim().GetPath()
        return None

    def _resolve_file(shader, input_name):
        current = _conn(shader, input_name)
        seen = set()
        while current and current not in seen:
            seen.add(current)
            prim = stage.GetPrimAtPath(current)
            if not prim:
                return None
            node = UsdShade.Shader(prim)
            attr = node.GetInput('file')
            if attr and attr.Get():
                return attr.Get()
            nxt = None
            for inp in node.GetInputs():
                cand = _conn(node, inp.GetBaseName())
                if cand:
                    nxt = cand
                    break
            current = nxt
        return None

    added = 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Shader):
            continue
        preview = UsdShade.Shader(prim)
        if preview.GetShaderId() != 'UsdPreviewSurface':
            continue
        material = prim.GetParent()
        karma = None
        uv_reader = None
        for child in material.GetChildren():
            if not child.IsA(UsdShade.Shader):
                continue
            node = UsdShade.Shader(child)
            shader_id = node.GetShaderId() or ''
            if 'surfaceshader' in shader_id:
                karma = node
            elif shader_id == 'UsdPrimvarReader_float2':
                uv_reader = child
        if karma is None:
            continue
        for target, karma_input, out_name, out_type in (
            ('metallic', 'metalness', 'r', Sdf.ValueTypeNames.Float),
            ('normal', 'normal', 'rgb', Sdf.ValueTypeNames.Float3),
        ):
            existing = preview.GetInput(target)
            if existing and existing.GetConnectedSources():
                continue
            asset = _resolve_file(karma, karma_input)
            if asset is None:
                continue
            tex = UsdShade.Shader.Define(
                stage,
                material.GetPath().AppendChild(prim.GetName() + '_texture_' + target))
            tex.CreateIdAttr('UsdUVTexture')
            tex.CreateInput('file', Sdf.ValueTypeNames.Asset).Set(asset)
            tex.CreateInput('sourceColorSpace', Sdf.ValueTypeNames.Token).Set('raw')
            tex.CreateInput('wrapS', Sdf.ValueTypeNames.Token).Set('repeat')
            tex.CreateInput('wrapT', Sdf.ValueTypeNames.Token).Set('repeat')
            tex.CreateOutput(out_name, out_type)
            if uv_reader is not None:
                tex.CreateInput('st', Sdf.ValueTypeNames.Float2).ConnectToSource(
                    UsdShade.ConnectableAPI(uv_reader), 'result')
            input_type = (Sdf.ValueTypeNames.Normal3f if target == 'normal'
                          else Sdf.ValueTypeNames.Float)
            preview.CreateInput(target, input_type).ConnectToSource(
                tex.ConnectableAPI(), out_name)
            added += 1
    if added:
        stage.GetRootLayer().Save()
    return added

try:
    _b2h_enrich_preview_material(target)
except Exception as _exc:
    print('MAT_PATCH_FAIL', _exc)
'''


def export_script(target):
    """Скрипт для connection.execute(): печатает статус последней строкой."""
    path = str(target).replace('\\', '/')
    return EXPORT_SCRIPT.format(target=path) + MATERIAL_PATCH
