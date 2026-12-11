# -*- coding: utf-8 -*-
"""Ветка проигрывания пресета Component Demo (Houdini-side, без bpy).

Пресет «Component Demo» = дерево COMPONENT + хвост проигрывания:
  [финал цепи] -> b2h_playback_expand (Explore Variants: все geo-варианты
  разложены рядом) -> b2h_playback_bake (usd_rop, запечённый USD)
  -> b2h_playback_display (sublayer печёного файла, display-флаг).

Зачем: componentgeometryvariants сворачивает N персонажей в варианты ОДНОГО
прима (виден только активный), а живая цепь пере-авторит USD каждый кадр
(~0,1 с/кадр на персонажа при бюджете 0,041 с на 24 fps) — слайдшоу.
Печёный файл читается за 0,002 с/кадр.

Гочи explorevariants: раскладка по умолчанию — At Origin (все копии в одной
точке), Justify = Center топит копии по Y. Нужны Side by Side (XZ) + Y Min.
savestyle=flattenstage обязателен: без него usd_rop пишет тонкий слой с дугой
на $HIP-файл, которого нет при несохранённом hip.

Модуль держит три операции, которые проверяет work/tests/smoke_rev7.py:
  build_demo_branch  — идемпотентная сборка/пересборка ветки и запечка;
  remove_demo_branch — уборка ветки при возврате на пресет Component;
  show_baked         — display-флаг только при существующем файле запечки.
"""

import os
import time

ROLES = ('playback_expand', 'playback_bake', 'playback_display')
BOX_NAME = 'b2h_playback'


# Автофокус вьюпорта после запечки. Вызывать frameAll сразу после перезаписи
# USD нельзя: вьюпорт ещё держит старый состав (один активный вариант) и
# зумится на первого. Нужны ПОСЛЕДУЮЩИЕ обороты цикла событий — колбэк
# оформлен строкой на стороне Houdini (нетреф-колбэк из фонового потока
# Blender в Houdini не ходит); одного оборота мало, печёный файл вьюпорт
# подхватывает позже, поэтому фокус повторяется на 3-м/25-м/100-м.
# Состояние держим в замыкании фабрики, а не в глобальном словаре: повторный
# exec в том же namespace не должен перетирать данные прошлой регистрации,
# иначе старый колбэк снимает чужой (проверено smoke-тестом 3).
_PB_FRAME_REMOTE = """
import time
import hou


def _b2h_make_frame_cb():
    state = {'n': 0, 't0': time.time(), 'cb': None}

    def _tick():
        try:
            state['n'] += 1
            if state['n'] in (3, 25, 100):
                viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
                if viewer is not None and viewer.curViewport() is not None:
                    viewer.curViewport().frameAll()
            if state['n'] >= 100 or time.time() - state['t0'] > 5.0:
                hou.ui.removeEventLoopCallback(state['cb'])
        except Exception:
            try:
                hou.ui.removeEventLoopCallback(state['cb'])
            except Exception:
                pass

    state['cb'] = _tick
    return _tick


hou.ui.addEventLoopCallback(_b2h_make_frame_cb())
"""


def remove_demo_branch(stage):
    """Убрать ветку проигрывания и её рамку. Возвращает имена удалённых."""
    removed = []
    if stage is None:
        return removed
    for child in list(stage.children()):
        try:
            if child.userData('b2h_role') in ROLES:
                removed.append(child.name())
                child.destroy()
        except Exception:
            pass
    for box in list(stage.networkBoxes()):
        try:
            if box.name() == BOX_NAME:
                removed.append(BOX_NAME)
                box.destroy()
        except Exception:
            pass
    return removed


def show_baked(stage, path, node_name='b2h_playback_display'):
    """Показать запечённый файл. False, если файла нет — display не трогаем."""
    if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
        return False
    node = stage.node(node_name) if stage is not None else None
    if node is None:
        return False
    try:
        parm = node.parm('filepath1')
        if parm is not None:
            parm.set(path.replace('\\', '/'))
    except Exception:
        pass
    node.setDisplayFlag(True)
    try:
        node.cook(force=True)
    except Exception:
        pass
    return True


def build_demo_branch(hou, stage, folder_path, anim_range, cout,
                      n_variants, cx, top_y, row_dy, connection=None,
                      prim_pattern='/characters'):
    """Собрать/пересобрать ветку проигрывания и запечь её. Строки лога."""
    log = []
    x = cx + 4.55          # колонка справа от ствола (под библиотекой)
    out = os.path.join(folder_path, 'baked_playback.usd').replace('\\', '/')
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
    except OSError:
        pass

    # кадры запечки = диапазон активной анимации; без анимации — один кадр
    f1 = f2 = None
    if anim_range and anim_range[1] >= anim_range[0]:
        f1, f2 = int(anim_range[0]), int(anim_range[1])

    def _find(_type, _name, _role):
        # наша нода по тегу → по имени → создать; лишние свои дубли убрать.
        # Тип сверяем по префиксу: createNode('explorevariants') даёт ноду
        # типа 'explorevariants::2.0' — точная сверка её не узнавала и на
        # ре-экспорте плодила дубль (поймано 10.12 повторным прогоном).
        def _same(_tn):
            return _tn == _type or _tn.startswith(_type + '::')
        mine = []
        for child in stage.children():
            try:
                if (_same(child.type().name())
                        and child.userData('b2h_role') == _role):
                    mine.append(child)
            except Exception:
                pass
        if mine:
            for extra in mine[1:]:
                try:
                    extra.destroy()
                except Exception:
                    pass
            return mine[0]
        node = stage.node(_name)
        if node is not None and _same(node.type().name()):
            return node
        node = stage.createNode(_type, _name)
        try:
            node.setUserData('b2h_role', _role)
            node.setUserData('b2h', '1')
        except Exception:
            pass
        return node

    # источник — финал цепи: merge (если живой) иначе cout
    tail = cout
    merge = stage.node('b2h_stage_merge')
    if merge is not None:
        try:
            if [c for conns in merge.inputConnectors()
                    for c in conns if c.inputNode()]:
                tail = merge
        except Exception:
            pass
    if tail is None:
        log.append('WARN: playback: нет финала цепи — пропущено')
        return log

    bake = _find('usd_rop', 'b2h_playback_bake', 'playback_bake')
    disp = _find('sublayer', 'b2h_playback_display', 'playback_display')

    # раскройка вариантов — только когда вариантов больше одного
    expand = None
    if n_variants > 1:
        expand = _find('explorevariants', 'b2h_playback_expand',
                       'playback_expand')
    else:
        for child in stage.children():    # остался от прошлого экспорта
            try:
                if (child.type().name().split('::')[0] == 'explorevariants'
                        and child.userData('b2h_role') == 'playback_expand'):
                    child.destroy()
            except Exception:
                pass

    src = tail
    row = 3                  # ряд cout
    if expand is not None:
        expand.setInput(0, tail)
        for pname, pvalue in (('primpattern', prim_pattern),
                              ('variantsetfilter', 'geo'),
                              ('mode', 0),               # Duplicate Variants
                              ('duplicate_layout', 2),   # Side by Side (XZ)
                              ('justify', 2),            # Y Min — на земле
                              ('usebounds', 1),
                              ('useextentshint', 1),
                              ('spacing', 0.6)):         # чистый промежуток, м
            try:
                parm = expand.parm(pname)
                if parm is not None:
                    parm.set(pvalue)
            except Exception:
                pass
        expand.setPosition((x, top_y - row_dy * row))
        src = expand
        row += 1

    bake.setInput(0, src)
    try:
        bake.parm('trange').set(1 if f1 is not None else 0)
        if f1 is not None:
            bake.parm('f1').set(f1)
            bake.parm('f2').set(f2)
        bake.parm('lopoutput').set(out)
        bake.parm('savestyle').set('flattenstage')
    except Exception as exc:
        log.append('WARN: playback bake parms: %s' % exc)
    bake.setPosition((x, top_y - row_dy * row))
    row += 1

    t0 = time.time()
    try:
        bake.parm('execute').pressButton()
    except Exception as exc:
        log.append('WARN: playback bake execute: %s' % exc)
    size_mb = os.path.getsize(out) / 1e6 if os.path.isfile(out) else 0.0
    log.append('playback: variants=%d expand=%s bake=%s (%.1fs, %.1f MB)'
               % (n_variants, 'yes' if expand is not None else 'no',
                  ('%d-%d' % (f1, f2)) if f1 is not None else 'static',
                  time.time() - t0, size_mb))
    try:
        errs = bake.errors()
        if errs:
            log.append('WARN: playback bake errors: %s' % (errs,))
    except Exception:
        pass

    disp.setPosition((x, top_y - row_dy * row))
    if show_baked(stage, out, node_name=disp.name()):
        log.append('playback display=%s' % disp.path())
    else:
        log.append('WARN: playback display: запечка не появилась на диске '
                   '(%s) — display не переключён' % out)

    try:
        box = None
        for item in stage.networkBoxes():
            if item.name() == BOX_NAME:
                box = item
        if box is None:
            box = stage.createNetworkBox(BOX_NAME)
            box.setColor(hou.Color((0.20, 0.42, 0.75)))
        for node in (expand, bake, disp):
            if node is not None and node not in box.nodes():
                box.addNode(node)
        box.fitAroundContents()
    except Exception:
        pass

    # показать всех целиком — отложенно (см. _PB_FRAME_REMOTE)
    if connection is not None:
        try:
            connection.execute(_PB_FRAME_REMOTE)
        except Exception as exc:
            log.append('WARN: playback frame: %s' % exc)
    return log
