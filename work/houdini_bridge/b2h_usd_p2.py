# -*- coding: utf-8 -*-
"""P2: USD-практики для ассетов и сцен XPORT.

1. ``author_collection_binding`` — массовая привязка материала коллекцией на
   скоупе геометрии. Формат снят с эталона Houdini 21 Assign Material
   (Method = Collection based): коллекция ``collection:<name>`` с
   **relationship** ``includes`` (не атрибутом!), ``expansionRule =
   expandPrims`` и apiSchema ``CollectionAPI:<name>``; привязка —
   ``material:binding:collection:<name>`` со списком целей
   ``[<scope>.collection:<name>, <material>]``.

   Прямой ``material:binding`` не удаляется: потребители без CollectionAPI
   продолжают видеть материал.

2. ``author_instancing`` — ``instanceable = True`` на примах, которые
   повторно референсуют один ассет по одному prim path. Прим со своими
   детьми или authored-свойствами (кроме ``xformOp*``) пропускается:
   внутри инстанса оверрайды не композируются.

Запуск вручную:
    hython work/houdini_bridge/b2h_usd_p2.py <asset.usda> [--instancing]
"""
import os
import sys


def _binding_scope(stage):
    """Скоуп с материалом: defaultPrim/geo, иначе defaultPrim."""
    from pxr import UsdGeom

    default_prim = stage.GetDefaultPrim()
    if default_prim is None:
        return None
    geo = default_prim.GetChild('geo')
    if geo and geo.IsA(UsdGeom.Scope):
        return geo
    return default_prim


def _first_material(stage):
    for prim in stage.Traverse():
        if prim.GetTypeName() == 'Material':
            return prim
    return None


def author_collection_binding(root, name='all', warnings=None):
    """Массовая привязка коллекцией. 1 — слой изменён, 0 — уже было."""
    from pxr import Sdf, Usd, UsdShade

    warnings = warnings if warnings is not None else []
    stage = Usd.Stage.Open(root)
    scope = _binding_scope(stage)
    if scope is None:
        warnings.append('collection binding: нет defaultPrim')
        return 0
    material = _first_material(stage)
    if material is None:
        warnings.append('collection binding: материал не найден')
        return 0

    changed = False
    schema = 'CollectionAPI:%s' % name
    if schema not in scope.GetAppliedSchemas():
        scope.AddAppliedSchema(schema)
        changed = True

    inc_name = 'collection:%s:includes' % name
    inc = scope.GetRelationship(inc_name)
    if not inc:
        inc = scope.CreateRelationship(inc_name)
        changed = True
    want = [scope.GetPath()]
    if [str(t) for t in inc.GetTargets()] != [str(p) for p in want]:
        inc.SetTargets(want)
        changed = True

    rule_name = 'collection:%s:expansionRule' % name
    rule = scope.GetAttribute(rule_name)
    if not rule:
        rule = scope.CreateAttribute(rule_name, Sdf.ValueTypeNames.Token,
                                     variability=Sdf.VariabilityUniform)
        changed = True
    if rule.Get() != 'expandPrims':
        rule.Set('expandPrims')
        changed = True

    api = UsdShade.MaterialBindingAPI.Apply(scope)
    rel = api.GetCollectionBindingRel(name)
    coll_target = Sdf.Path('%s.collection:%s' % (scope.GetPath(), name))
    want_targets = [coll_target, material.GetPath()]
    if [str(t) for t in rel.GetTargets()] != [str(p) for p in want_targets]:
        rel.SetTargets(want_targets)
        changed = True
    if rel.GetMetadata('bindMaterialAs') != 'weakerThanDescendants':
        rel.SetMetadata('bindMaterialAs', 'weakerThanDescendants')
        changed = True

    if changed:
        stage.GetRootLayer().Save()
    return 1 if changed else 0


def check_binding_strength(root):
    """Проверки collection-binding. Возвращает (problems, notes)."""
    from pxr import Usd, UsdShade

    problems, notes = [], []
    stage = Usd.Stage.Open(root)
    scope = _binding_scope(stage)
    if scope is None:
        return ['collection binding: нет defaultPrim'], notes
    api = UsdShade.MaterialBindingAPI(scope)
    targets = [r.GetName() for r in scope.GetRelationships()
               if r.GetName().startswith('material:binding:collection:')]
    if not targets:
        return ['collection binding: отношение не найдено'], notes
    for name in targets:
        rel = scope.GetRelationship(name)
        vals = [str(t) for t in rel.GetTargets()]
        if len(vals) != 2:
            problems.append('%s: ожидаются цели [коллекция, материал]' % name)
            continue
        coll = name.replace('material:binding:', '')
        if not vals[0].endswith('.' + coll):
            problems.append('%s: первая цель не коллекция (%s)'
                            % (name, vals[0]))
        if not vals[1].startswith('/') or 'mtl' not in vals[1]:
            problems.append('%s: вторая цель не материал (%s)'
                            % (name, vals[1]))
        notes.append('%s → %s (%s)'
                     % (name, vals,
                        api.GetMaterialBindingStrength(rel)))
        inc = scope.GetRelationship(coll + ':includes')
        if not inc or not inc.GetTargets():
            problems.append('%s: пустые includes' % coll)
        rule = scope.GetAttribute(coll + ':expansionRule')
        if not rule or rule.Get() not in ('expandPrims', 'explicitOnly'):
            problems.append('%s: нет expansionRule' % coll)
    bound = api.ComputeBoundMaterial()[0]
    notes.append('resolved: %s' % (bound.GetPath() if bound else None))
    return problems, notes


def author_instancing(stage_path, warnings=None):
    """instanceable=True для повторных референсов одного ассета."""
    from pxr import Usd

    warnings = warnings if warnings is not None else []
    stage = Usd.Stage.Open(stage_path)
    if stage is None:
        warnings.append('instancing: не открыть %s' % stage_path)
        return 0
    groups = {}
    for prim in stage.Traverse():
        key = _first_reference(prim)
        if key is None:
            continue
        groups.setdefault(key, []).append(prim)
    made = 0
    for key, prims in groups.items():
        if len(prims) < 2:
            continue
        for prim in prims:
            if prim.IsInstanceable():
                continue
            spec0 = prim.GetPrimStack()[0]
            if spec0.nameChildren:
                warnings.append('instancing: %s пропущен (свои дети)'
                                % prim.GetPath())
                continue
            props = [n for n in spec0.attributes.keys()
                     if not n.startswith('xformOp')]
            if props:
                warnings.append('instancing: %s пропущен (свои свойства %s)'
                                % (prim.GetPath(), props))
                continue
            prim.SetInstanceable(True)
            made += 1
    if made:
        stage.GetRootLayer().Save()
    return made


def _first_reference(prim):
    """(assetPath, primPath) первого референса из сильнейшей спеки."""
    stack = prim.GetPrimStack()
    if not stack:
        return None
    for spec in stack:
        refs = spec.referenceList.prependedItems
        if not refs:
            continue
        ref = refs[0]
        if not ref.assetPath:
            continue
        return (str(ref.assetPath), str(ref.primPath or ''))
    return None


def postpack_hook(path, warnings=None):
    """Вызов из postpack: коллекционная привязка ассета или инстансинг сцены."""
    warnings = warnings if warnings is not None else []
    try:
        if _binding_scope(__import__('pxr').Usd.Stage.Open(path)) is not None \
                and _first_material(__import__('pxr').Usd.Stage.Open(path)):
            return {'collection': author_collection_binding(path, warnings=warnings)}
        return {'instances': author_instancing(path, warnings=warnings)}
    except Exception as exc:
        warnings.append('p2 hook: %s' % exc)
        return {}


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        sys.exit('usage: hython b2h_usd_p2.py <asset.usda> [--instancing]')
    target = args[0]
    warns = []
    print('collection changed:', author_collection_binding(target, warnings=warns))
    print('problems/notes:', check_binding_strength(target))
    if '--instancing' in sys.argv:
        print('instances:', author_instancing(target, warnings=warns))
    print('warnings:', warns)
