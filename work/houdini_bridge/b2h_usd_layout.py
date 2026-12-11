# Студийный layout ассета: корень .usda + payload/geo/mtl.usdc + textures/
# (фидбэк студии 12.11.2026). МОДУЛЬ ДЛЯ H-SIDE — импортируется ВНУТРИ
# hython (нужен pxr); оператор Blender запускает его сабпроцессом
# (тот же паттерн, что crate-конвертер b2h_usda).
#
# Зачем: H21.0.792 componentoutput на кроуд-деревьях пишет сплит как
# root + <root>_duplicate1/2.usd (слой-брейки без имён) вместо
# payload/geo/mtl.usdc — причём нестабильно (утренняя сессия писала
# чисто, вечерняя — нет; параметры графа ни при чём, бисекция
# 12.11.2026). Пост-обработка делает контракт детерминированным.
#
# fix(root) -> (новый_путь_корня, [warnings]):
#   A. корень ссылается на ./payload.usdc — чистый сплит: только промоция
#      корня до ASCII .usda (переименование + правка идентификатора);
#   B. корень ссылается на ./<имя>_duplicateN.usd — fan-out: классификация
#      слоёв (geo = внутренние ссылки на /ASSET_geo_variant*, иначе mtl),
#      переименование в geo.usdc/mtl.usdc, сборка payload.usdc, переписывание
#      корня в ASCII .usda с payload-аркой (контент prim-спеков копируется
#      Sdf.CopySpec — variantSets/extentsHint сохраняются);
#   C. плоский корень без ссылок (flattenstage): только промоция (crate ->
#      Sdf.Export в .usda).
import os

_USDA_MAGIC = b'#usda'


def _head(path):
    try:
        with open(path, 'rb') as f:
            return f.read(8)
    except OSError:
        return b''


def _classify(dup_path):
    """'geo' | 'mtl' — по внутренним ссылкам на ASSET_geo_variant*."""
    from pxr import Sdf
    lyr = Sdf.Layer.FindOrOpen(dup_path)
    if lyr is None:
        return 'geo'  # не открылся — считаем гео (обычно тяжёлый слой)
    geo_score = 0
    mtl_score = 0
    for pr in lyr.rootPrims:
        if pr.name.startswith('ASSET_geo_variant'):
            geo_score += 1
        if pr.typeName == 'Material' or pr.name in ('Materials', 'Looks'):
            mtl_score += 1
        if pr.HasInfo('references'):
            s = str(pr.GetInfo('references'))
            if 'ASSET_geo_variant' in s:
                geo_score += 2
    try:
        size = os.path.getsize(dup_path)
    except OSError:
        size = 0
    if geo_score == mtl_score:
        return 'geo' if size >= 1024 * 1024 else 'mtl'
    return 'geo' if geo_score > mtl_score else 'mtl'


def _write_payload(dir_, prim_name, mtl_name, geo_name):
    """payload.usdc: def <prim_name> c references [mtl, geo]."""
    from pxr import Sdf
    payload_path = os.path.join(dir_, 'payload.usdc')
    if os.path.exists(payload_path):
        os.remove(payload_path)
    lyr = Sdf.Layer.CreateNew(payload_path, args={'format': 'usdc'})
    if lyr is None:
        raise RuntimeError('cannot create payload layer')
    # ОБЯЗАТЕЛЬНО defaultPrim: арка payload с пустым primPath целит в
    # defaultPrim слоя; без него payload не компоузится (детей нет)
    lyr.defaultPrim = prim_name
    prim_path = Sdf.Path('/' + prim_name)
    prim = Sdf.CreatePrimInLayer(lyr, prim_path)
    prim.specifier = Sdf.SpecifierDef
    prim.typeName = 'Xform'
    refs = Sdf.ReferenceListOp()
    refs.prependedItems = [
        Sdf.Reference('./' + mtl_name),
        Sdf.Reference('./' + geo_name),
    ]
    prim.SetInfo('references', refs)
    lyr.Save()
    return payload_path


def _rewrite_root(root_path, prim_name, asset_name, warnings):
    """Переписывает корень в ASCII .usda с payload-аркой на payload.usdc.

    Контент def-спека копируется из существующего корня (variantSets,
    extentsHint, customData), арки references/payload заменяются.
    """
    from pxr import Sdf
    usda_path = os.path.splitext(root_path)[0] + '.usda'
    src = Sdf.Layer.FindOrOpen(root_path)
    if src is None:
        raise RuntimeError('root layer not openable: %s' % root_path)
    if os.path.exists(usda_path):
        os.remove(usda_path)
    dst = Sdf.Layer.CreateNew(usda_path, args={'format': 'usda'})
    if dst is None:
        raise RuntimeError('cannot create usda root')
    dst.defaultPrim = prim_name

    def _meta(key, default):
        try:
            v = src.GetInfo(key)
        except Exception:
            v = None
        return v if v not in (None, '') else default

    try:
        dst.SetInfo('upAxis', _meta('upAxis', 'Y'))
    except Exception:
        pass
    try:
        dst.SetInfo('metersPerUnit', _meta('metersPerUnit', 1.0))
    except Exception:
        pass
    try:
        dst.SetInfo('framesPerSecond', _meta('framesPerSecond', 24))
        dst.SetInfo('timeCodesPerSecond',
                    _meta('timeCodesPerSecond', 24))
    except Exception:
        pass
    prim_path = Sdf.Path('/' + prim_name)
    if src.GetPrimAtPath(prim_path):
        Sdf.CopySpec(src, prim_path, dst, prim_path)
    prim = dst.GetPrimAtPath(prim_path)
    # как в студийном эталоне: def Xform (typeless def тоже компоузится,
    # но эталон авторит Xform явно)
    prim.typeName = 'Xform'
    # чистим арки, ставим payload
    payload = Sdf.PayloadListOp()
    payload.prependedItems = [Sdf.Payload('./payload.usdc')]
    prim.SetInfo('payload', payload)
    if prim.HasInfo('references'):
        prim.ClearInfo('references')
    # класс __class__ (doclassinherit)
    cls_path = Sdf.Path('/__class__/' + prim_name)
    if src.GetPrimAtPath(cls_path):
        Sdf.CopySpec(src, cls_path, dst, cls_path)
    dst.Save()
    return usda_path


def fix(root):
    """Приводит результат записи componentoutput к студийному layout.

    Возвращает (новый_путь_корня, [warnings]).
    """
    warnings = []
    if not root or not os.path.exists(root):
        return root, ['file not found: %s' % root]
    from pxr import Sdf, Usd
    lyr = Sdf.Layer.FindOrOpen(root)
    if lyr is None:
        return root, ['layer not openable']
    # prim-имя = defaultPrim или первый def
    prim_name = lyr.defaultPrim or (
        list(lyr.rootPrims)[0].name if len(lyr.rootPrims) else None)
    if not prim_name:
        return root, ['no prims in root']
    prim = lyr.GetPrimAtPath(Sdf.Path('/' + str(prim_name)))
    # собираем референсы корневого prim
    ref_paths = []
    if prim is not None and prim.HasInfo('references'):
        lo = prim.GetInfo('references')
        for item in list(lo.GetAppliedItems() or []):
            ref_paths.append(item.assetPath)
    payload_arc = False
    if prim is not None and prim.HasInfo('payload'):
        for item in list(prim.GetInfo('payload').GetAppliedItems() or []):
            payload_arc = True

    if payload_arc and any('payload.usdc' in p for p in ref_paths + ['']):
        pass  # ужеpayload-структура — см. ниже A
    # A: чистый сплит — payload.usdc существует и на него есть payload-арка
    if payload_arc:
        return _promote_ascii(root, warnings)
    # B: fan-out (references на _duplicateN) или чистые geo/mtl refs
    dups = [p for p in ref_paths if '_duplicate' in os.path.basename(p)]
    named = [p for p in ref_paths
             if os.path.basename(p) in ('geo.usdc', 'mtl.usdc')]
    if dups:
        dir_ = os.path.dirname(root)
        cls = {}
        for p in dups:
            full = os.path.normpath(os.path.join(dir_, p))
            if not os.path.exists(full):
                warnings.append('duplicate layer missing: %s' % p)
                continue
            cls.setdefault(_classify(full), full)
        geo_full = cls.get('geo')
        mtl_full = cls.get('mtl')
        if geo_full is None:
            return root, warnings + ['geo layer not identified among dups']
        geo_name, mtl_name = 'geo.usdc', 'mtl.usdc'
        geo_dst = os.path.join(dir_, geo_name)
        os.replace(geo_full, geo_dst)  # поверх устаревшего geo.usdc
        if mtl_full is not None:
            os.replace(mtl_full, os.path.join(dir_, mtl_name))
        _write_payload(dir_, str(prim_name), mtl_name, geo_name)
        usda = _rewrite_root(root, str(prim_name),
                             os.path.splitext(os.path.basename(root))[0],
                             warnings)
        try:
            os.remove(root)
        except OSError as e:
            warnings.append('old root not removed: %s' % e)
        return usda, warnings
    if named:
        # refs уже на geo.usdc/mtl.usdc, но payload нет: соберём payload
        dir_ = os.path.dirname(root)
        mtl_name = 'mtl.usdc'
        geo_name = 'geo.usdc'
        _write_payload(dir_, str(prim_name), mtl_name, geo_name)
        usda = _rewrite_root(root, str(prim_name),
                             os.path.splitext(os.path.basename(root))[0],
                             warnings)
        try:
            os.remove(root)
        except OSError as e:
            warnings.append('old root not removed: %s' % e)
        return usda, warnings
    # C: плоский корень — только промоция до ASCII
    return _promote_ascii(root, warnings)


def _promote_ascii(root, warnings):
    from pxr import Sdf
    usda = os.path.splitext(root)[0] + '.usda'
    if _head(root).startswith(_USDA_MAGIC):
        if root != usda:
            os.replace(root, usda)
    elif os.path.splitext(root)[1].lower() == '.usd':
        lyr = Sdf.Layer.FindOrOpen(root)
        if lyr is None:
            return root, warnings + ['crate layer not openable']
        lyr.Export(usda)
        try:
            os.remove(root)
        except OSError as e:
            warnings.append('crate root not removed: %s' % e)
    else:
        return root, warnings + ['unknown root format']
    # правка само-идентификатора @./name.usd@ -> @./name.usda@
    old = '@./%s@' % os.path.basename(root)
    new = '@./%s@' % os.path.basename(usda)
    try:
        with open(usda, 'r', encoding='utf-8') as f:
            text = f.read()
        if old in text:
            with open(usda, 'w', encoding='utf-8') as f:
                f.write(text.replace(old, new))
    except OSError as e:
        warnings.append('identifier fix failed: %s' % e)
    # variant-обёртки (variants/*.usd, если includeReferencesIncludes с
    # variantlayers=1) ссылаются на корень по СТАРОМУ имени
    # (@../name.usd@) — после промоции ссылки повисают (кроуд,
    # 12.11.2026). Правка общей функцией b2h_usda — той же, что зовёт
    # быстрый путь промоции в операторе (регрессия 17.11.2026).
    import b2h_usda
    try:
        fixed = b2h_usda.fix_variant_wrappers(usda, os.path.basename(root))
        if fixed:
            warnings.append('variants fixed: %d' % fixed)
    except OSError as e:
        warnings.append('variants rewrite failed: %s' % e)
    return usda, warnings


def fix_thumbnail(root):
    """Вырезает thumbnails-блок из assetInfo, если файл, на который он
    ссылается, не существует. cout авторит ссылку @./thumbnail.png@
    всегда, а файл пишет postExport только в статической ветке — в
    анимационной (внутренний rop) ссылка повисает: это ломает
    самодостаточность и валит CreateNewUsdzPackage ('Failed to map
    thumbnail.png', 15.11.2026). Возвращает 1/0 (было ли исправление)."""
    import re
    try:
        with open(root, 'r', encoding='utf-8') as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return 0
    m = re.search(r'@([^@\n]*thumbnail[^@\n]*)@', text, re.IGNORECASE)
    if not m:
        return 0
    tp = os.path.normpath(os.path.join(os.path.dirname(root), m.group(1)))
    if os.path.exists(tp):
        return 0
    new = re.sub(
        r'\n[ \t]*dictionary thumbnails = \{[^{}]*\{[^{}]*\}[^{}]*\}',
        '', text)
    if new == text:
        return 0
    with open(root, 'w', encoding='utf-8') as f:
        f.write(new)
    return 1


def verify(root):
    """Гард самодостаточности папки ассета: все внешние зависимости
    резолвятся ВНУТРИ папки — каталог/файл можно переносить как есть
    (другая машина, другой диск). Проверки: unresolved-депсы
    (UsdUtils.ComputeAllDependencies), депсы вне папки ассета,
    UDIM-атрибуты без тайлов на диске. Возвращает (ok, problems,
    warnings, udim_stats), udim_stats = (атрибутов, тайлов)."""
    import glob
    import re as _re
    from pxr import Usd, UsdUtils
    root = os.path.abspath(root)
    adir = os.path.dirname(root)
    problems = []
    warnings = []
    stage = Usd.Stage.Open(root)
    if stage is None:
        return False, ['cannot open stage: %s' % root], warnings, (0, 0)
    _layers, assets, unresolved = UsdUtils.ComputeAllDependencies(
        stage.GetRootLayer().identifier)
    for u in unresolved:
        problems.append('unresolved: %s' % u)
    # и слои (payload/geo/mtl), и растровые ассеты — всё должно быть
    # внутри папки ассета
    dep_paths = list(assets or [])
    for lyr in (_layers or []):
        rp = getattr(lyr, 'realPath', '') or ''
        if rp and not rp.startswith('<'):
            dep_paths.append(rp)
    for a in dep_paths:
        if '<UDIM>' in a:
            continue  # проверяется ниже по тайлам
        ap = os.path.normcase(os.path.abspath(a))
        rel = os.path.relpath(ap, os.path.normcase(adir))
        if rel.startswith('..'):
            problems.append('external dep: %s' % a)
    n_attrs = 0
    n_tiles = 0
    for prim in stage.Traverse():
        for attr in prim.GetAttributes():
            try:
                v = attr.Get()
            except Exception:
                continue
            vals = v if isinstance(v, list) else [v]
            for item in vals:
                # asset-значения приходят как SdfAssetPath: str() даёт
                # '@path@' — нужен .path (гоча 15.11.2026)
                if hasattr(item, 'path'):
                    s = item.path or ''
                else:
                    s = str(item or '').strip().strip('@')
                if '<UDIM>' not in s:
                    continue
                n_attrs += 1
                base = s if os.path.isabs(s) else os.path.join(adir, s)
                pattern = _re.sub(r'<UDIM>', '*', base)
                tiles = glob.glob(pattern)
                if not tiles:
                    problems.append('UDIM tiles not found: %s' % s)
                else:
                    n_tiles += len(tiles)
    return (not problems), problems, warnings, (n_attrs, n_tiles)


def _variant_max(root):
    """Максимум вариантов по вариант-сетам корневого prim (Sdf-спеки).
    0 — вариант-сетов нет."""
    from pxr import Sdf
    lyr = Sdf.Layer.FindOrOpen(root)
    if lyr is None:
        return 0
    prim = lyr.GetPrimAtPath(Sdf.Path('/' + str(lyr.defaultPrim)))
    if prim is None:
        return 0
    n = 0
    for vset in prim.variantSets.values():
        n = max(n, len(vset.variants))
    return n


def make_flat_usdc(root):
    """Рабочий формат §8: сплющенный <asset>.usdc рядом с корнем
    (текстуры/ уже общие — каталог usdc + textures/ самодостаточен).
    ВНИМАНИЕ: Stage.Export печёт ТОЛЬКО активный вариант — вызывать
    только при <= 1 варианте (гард в postpack)."""
    from pxr import Usd
    out = os.path.splitext(root)[0] + '.usdc'
    st = Usd.Stage.Open(root)
    if st is None:
        raise RuntimeError('cannot open stage: %s' % root)
    st.Export(out)
    return out


def make_usdz(root):
    """Транспортный формат §8: один файл UsdUtils.CreateNewUsdzPackage —
    все слои и текстуры внутри, композиция (в т.ч. geo-варианты)
    сохраняется (проверено 15.11.2026: 12 вариантов, переключение живо,
    0 unresolved). Требует отсутствия битых thumbnail-ссылок —
    вызывать после fix_thumbnail."""
    from pxr import UsdUtils
    out = os.path.splitext(root)[0] + '.usdz'
    if not UsdUtils.CreateNewUsdzPackage(root, out):
        raise RuntimeError('CreateNewUsdzPackage returned False')
    return out


def _addon_version():
    """Версия аддона из bl_info (файл __init__.py рядом с этим модулем)."""
    import ast
    init = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '__init__.py')
    try:
        with open(init, encoding='utf-8') as fh:
            tree = ast.parse(fh.read())
        for node in tree.body:
            if (isinstance(node, ast.Assign)
                    and getattr(node.targets[0], 'id', '') == 'bl_info'):
                for key, val in zip(node.value.keys, node.value.values):
                    if getattr(key, 'value', '') == 'version' and isinstance(val, ast.Tuple):
                        return '.'.join(str(getattr(e, 'value', ''))
                                        for e in val.elts)
    except Exception:
        pass
    return ''


def _stage_check(root):
    """P0: defaultPrim, метрики стадии и ComplianceChecker (pxr).
    Возвращает (problems, warnings); проверки usdchecker — предупреждения."""
    problems, warnings = [], []
    try:
        from pxr import Usd, UsdGeom
    except Exception as exc:
        return [], ['stage check skipped: %s' % exc]
    try:
        stage = Usd.Stage.Open(root)
    except Exception as exc:
        return ['stage: open failed: %s' % exc], []
    if stage is None:
        return ['stage: open failed'], []
    if not stage.GetDefaultPrim():
        problems.append('stage: defaultPrim missing')
    try:
        up = UsdGeom.GetStageUpAxis(stage)
        if up not in ('Y', 'Z'):
            problems.append('stage: upAxis=%r' % up)
        mpu = UsdGeom.GetStageMetersPerUnit(stage)
        if not mpu or mpu <= 0:
            problems.append('stage: metersPerUnit=%r' % mpu)
    except Exception as exc:
        warnings.append('stage metrics: %s' % exc)
    try:
        from pxr import UsdUtils
        checker = UsdUtils.ComplianceChecker(stage)
        for err in list(checker.GetErrors())[:8]:
            warnings.append('usdchecker: %s' % err)
        for warn in list(checker.GetWarnings())[:5]:
            warnings.append('usdchecker warn: %s' % warn)
    except Exception as exc:
        warnings.append('ComplianceChecker skipped: %s' % exc)
    return problems, warnings


def _author_meta(root, warnings):
    """P1: customLayerData xport + assetInfo name/version на defaultPrim."""
    try:
        import datetime
        from pxr import Usd
        stage = Usd.Stage.Open(root)
        layer = stage.GetRootLayer()
        meta = dict(layer.customLayerData or {})
        entry = dict(meta.get('xport') or {})
        entry.update({
            'exporter': 'XPORT',
            'format': 1,
            'addon_version': _addon_version(),
            'exported_at': datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0).isoformat(),
        })
        meta['xport'] = entry
        layer.customLayerData = meta
        default_prim = stage.GetDefaultPrim()
        if default_prim:
            info = dict(default_prim.GetAssetInfo() or {})
            info.setdefault('name', default_prim.GetName())
            version = _addon_version()
            if version:
                info.setdefault('version', version)
            default_prim.SetAssetInfo(info)
        layer.Save()
    except Exception as exc:
        warnings.append('metadata: %s' % exc)

def _write_report(root, problems, warnings):
    """P0: сайдкар <asset>.check.json с итогом проверки стадии."""
    import json
    try:
        out = os.path.splitext(root)[0] + '.check.json'
        data = {'ok': not problems, 'problems': list(problems),
                'warnings': list(warnings)[:50]}
        with open(out, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception as exc:
        warnings.append('check report: %s' % exc)

def _author_previews(root, warnings):
    """P3: previews из файла-превью рядом с ассетом (если он есть)."""
    try:
        from pxr import Usd, Sdf
        base = os.path.splitext(os.path.basename(root))[0]
        for cand in ('preview.png', base + '.png', base + '.jpg'):
            if os.path.isfile(os.path.join(os.path.dirname(root), cand)):
                stage = Usd.Stage.Open(root)
                dp = stage.GetDefaultPrim()
                if not dp:
                    return
                info = dict(dp.GetAssetInfo() or {})
                prev = dict(info.get('previews') or {})
                prev.setdefault('default', Sdf.AssetPath('./' + cand))
                info['previews'] = prev
                dp.SetAssetInfo(info)
                stage.GetRootLayer().Save()
                return
    except Exception as exc:
        warnings.append('previews: %s' % exc)


def _author_time_range(root, warnings):
    """P3: start/end стадии по time samples, если они не заданы."""
    try:
        from pxr import Usd
        stage = Usd.Stage.Open(root)
        if stage.GetStartTimeCode() or stage.GetEndTimeCode():
            return
        lo, hi = None, None
        for prim in stage.Traverse():
            if prim.GetTypeName() != 'Mesh':
                continue
            attr = prim.GetAttribute('points')
            ts = attr.GetTimeSamples() if attr else []
            if not ts:
                continue
            lo = min(ts) if lo is None else min(lo, min(ts))
            hi = max(ts) if hi is None else max(hi, max(ts))
        if lo is not None and hi is not None and hi > lo:
            stage.SetStartTimeCode(lo)
            stage.SetEndTimeCode(hi)
            stage.GetRootLayer().Save()
    except Exception as exc:
        warnings.append('time range: %s' % exc)

def postpack(root, want_usdc=False, want_usdz=False):
    """Точка входа hython-сабпроцесса (после fix/layout): thumbnail-fix,
    гард самодостаточности, опциональные форматы пакета. Печатает
    машиночитаемые строки POSTPACK_* — их парсит оператор Blender.
    Возвращает (ok, problems, warnings, extras)."""
    problems = []
    warnings = []
    extras = []
    ok = False
    n_attrs, n_tiles = 0, 0
    try:
        if fix_thumbnail(root):
            warnings.append('thumbnail ref stripped (file missing — '
                            'postExport does not run on animated ROP)')
        ok, probs, warns, (n_attrs, n_tiles) = verify(root)
        problems.extend(probs)
        warnings.extend(warns)
        sp, sw = _stage_check(root)
        problems.extend(sp)
        warnings.extend(sw)
        if sp:
            ok = False
        if ok:
            _author_meta(root, warnings)
            _author_previews(root, warnings)
            _author_time_range(root, warnings)
            if want_usdc:
                nv = _variant_max(root)
                if nv > 1:
                    warnings.append(
                        'flat usdc SKIPPED: %d geo variants — flatten '
                        'bakes the active variant only (use usdz)'
                        % nv)
                else:
                    try:
                        extras.append(make_flat_usdc(root))
                    except Exception as e:
                        problems.append('flat usdc failed: %s' % e)
            if want_usdz:
                try:
                    extras.append(make_usdz(root))
                except Exception as e:
                    problems.append('usdz failed: %s' % e)
        _write_report(root, problems, warnings)
        print('POSTPACK_OK %s' % ('1' if not problems else '0'))
        print('POSTPACK_UDIM %d %d' % (n_attrs, n_tiles))
        for p in problems:
            print('POSTPACK_PROBLEM %s' % p)
        for w in warnings:
            print('POSTPACK_WARN %s' % w)
        for e in extras:
            print('POSTPACK_EXTRA %s' % e)
        print('POSTPACK_DONE')
    except Exception as e:
        print('POSTPACK_PROBLEM postpack crashed: %s' % e)
        print('POSTPACK_OK 0')
        print('POSTPACK_DONE')
    return ok, problems, warnings, extras


def decimate_usd(path, fstart, stride):
    """v0.9.0: прореживание тайм-сэмплов анимированного geo.usdc.

    Оставляет сэмплы только на кадрах (t - fstart) % stride == 0;
    статичные атрибуты (все сэмплы равны) схлопываются в default.
    Просмотрщики интерполируют между оставшимися сэмплами. Возвращает
    (удалено_сэмплов, предупреждения). Используется опцией
    'Sample every N frames' панели (stride > 1)."""
    from pxr import Sdf

    layer = Sdf.Layer.FindOrOpen(path)
    if layer is None:
        raise RuntimeError('cannot open layer: %s' % path)

    def walk(pr):
        yield pr
        for c in pr.nameChildren.values():
            yield from walk(c)
        for vs in pr.variantSets.values():
            for var in vs.variants.values():
                vps = layer.GetPrimAtPath(Sdf.Path(var.path))
                if vps is not None:
                    yield from walk(vps)

    removed = 0
    warnings = []
    with Sdf.ChangeBlock():
        for prim in walk(layer.pseudoRoot):
            for _, aspec in list(prim.attributes.items()):
                path_attr = aspec.path
                n = layer.GetNumTimeSamplesForPath(path_attr)
                if n <= 1:
                    continue
                ts = sorted(layer.ListTimeSamplesForPath(path_attr))
                keep = [t for t in ts
                        if (float(t) - float(fstart)) % stride == 0]
                if not keep:
                    keep = [ts[0]]
                first = layer.QueryTimeSample(path_attr, keep[0])
                same = all(layer.QueryTimeSample(path_attr, t) == first
                           for t in ts)
                if same:
                    # статичный атрибут: default вместо 29 копий
                    aspec.default = first
                    aspec.ClearInfo('timeSamples')
                    removed += n
                    continue
                if len(keep) == n:
                    continue
                # надёжный путь (обкатан дедуп-прототипом): снимаем все
                # сэмплы через ClearInfo и перезаписываем оставшиеся
                values = {t: layer.QueryTimeSample(path_attr, t)
                          for t in keep}
                aspec.ClearInfo('timeSamples')
                for t, v in values.items():
                    layer.SetTimeSample(path_attr, t, v)
                removed += n - len(keep)
    layer.Export(path)
    return removed, warnings
