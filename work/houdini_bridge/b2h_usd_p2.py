# -*- coding: utf-8 -*-
"""P2: USD-практики для сцен XPORT.

``author_instancing`` ставит ``instanceable = True`` на примы, которые
повторно референсуют один и тот же ассет по одному и тому же prim path —
это и есть инстансинг толпы: одна геометрия, много трансформов.

Прим с собственными детьми или authored-свойствами (кроме ``xformOp*``)
не инстансится: внутри инстанса оверрайды не композируются, и правки
потерялись бы.

Ограничение, проверенное на Houdini 21.0.792 (USD 25.05): ``usdexport``
сам нативные инстансы для паков не пишет (копии схлопываются в один
mesh), поэтому инстансинг авторится после экспорта на слое сцены.

Запуск вручную:
    hython work/houdini_bridge/b2h_usd_p2.py <scene.usda>
"""
import os
import sys


def _first_reference(prim):
    """Первый референс прима: (assetPath, primPath) | None.

    Берём сильнейшую спецификацию (stack[0]) — именно в ней живёт
    reference, которым прим подключён к сцене; слабые спеки приходят
    из самого ассета и к инстансингу отношения не имеют.
    """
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


def author_instancing(stage_path, warnings=None):
    """instanceable=True для повторных референсов одного ассета.

    Возвращает число примов, у которых флаг выставлен этим вызовом.
    """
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


def postpack_hook(stage_path, warnings=None):
    """Вызов из postpack: инстансинг повторных референсов сцены."""
    warnings = warnings if warnings is not None else []
    try:
        return author_instancing(stage_path, warnings=warnings)
    except Exception as exc:
        warnings.append('instancing: %s' % exc)
        return 0


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        sys.exit('usage: hython b2h_usd_p2.py <scene.usda>')
    warns = []
    print('instances:', author_instancing(args[0], warnings=warns))
    print('warnings:', warns)
