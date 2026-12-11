# Корень ассета — человекочитаемый .usda (студийный фидбэк 12.11.2026).
#
# Houdini 21.0.792 componentoutput умеет писать сплит payload/geo/mtl.usdc
# ТОЛЬКО при корне .usd: если lopoutput назвать .usda, относительные ссылки
# портятся (./payload.usdca — лишний хвост 'a') и боковые слои не пишутся
# вовсе (проверено 12.11.2026: flattenimplicitlayers/flattenstage, явные
# имена слоёв — поведение одинаковое). Поэтому cout пишет корень .usd, а
# оператор после записи приводит его к .usda:
#   - ASCII-корень (#usda) — переименование + правка само-ссылки;
#   - crate-корень — конвертация через колбэк to_ascii (в операторе это
#     hython-сабпроцесс `Sdf.Layer.FindOrOpen(...).Export(...)`; формат
#     корня в сессии Houdini «плавает» — исторически crate случался и в
#     проде, см. варнинг ветки usd_export).
# В ОБОИХ путях также правятся variant-обёртки (variants/*.usd):
# postExport пишет их ДО промоции со старым именем корня (@../<имя>.usd@),
# после rename ссылки повисают и импорт обёртки молча даёт 0 объектов
# (кроуд: сдали битое, регрессия 17.11.2026 — раньше правка жила только
# в fallback b2h_usd_layout._promote_ascii и на быстром пути не бежала).
# Соседние ссылки (./payload.usdc и т.п.) относительные и не страдают.
#
# Модуль без bpy/pxr — импортируется и из оператора, и из тестов.
import os

_USDA_MAGIC = b'#usda'


def is_ascii_usd(path):
    """True если файл начинается с '#usda' (текстовый слой USD)."""
    try:
        with open(path, 'rb') as f:
            return f.read(8).startswith(_USDA_MAGIC)
    except OSError:
        return False


def _fix_self_reference(usda, old_name):
    """@./<old>.usd@ -> @./<new>.usda@ в тексте корня (id-метаданные).

    Замена по @-токену: подстрока './characters.usd' вложена в
    './characters.usda' — замена подстрокой дала бы 'usdaa'.
    """
    old = '@./%s@' % old_name
    new = '@./%s@' % os.path.basename(usda)
    with open(usda, 'r', encoding='utf-8') as f:
        text = f.read()
    if old in text:
        with open(usda, 'w', encoding='utf-8') as f:
            f.write(text.replace(old, new))


def fix_variant_wrappers(usda, old_name):
    """Вариант-обёртки (variants/*.usd) приводятся в порядок после
    промоции корня. postExport (saveAssetVariantLayers) пишет их ДО
    промоции, поэтому:
      1. ссылка на корень @../<old>.usd@ переписывается на новое имя;
      2. ссылки на отсутствующие thumbnail-файлы вырезаются вместе с
         блоком (самодостаточность; файл postExport пишет только в
         статической ветке).
    Возвращает число изменённых файлов. Идемпотентно: old_name уже
    равен новому имени — замены не находится, no-op.
    """
    import re
    vdir = os.path.join(os.path.dirname(usda), 'variants')
    if not os.path.isdir(vdir):
        return 0
    old = '@../%s@' % old_name
    new = '@../%s@' % os.path.basename(usda)
    fixed = 0
    for fn in os.listdir(vdir):
        if not fn.lower().endswith(('.usd', '.usda')):
            continue
        fp = os.path.join(vdir, fn)
        with open(fp, 'r', encoding='utf-8') as f:
            txt = f.read()
        out = txt.replace(old, new) if old != new and old in txt else txt
        m = re.search(r'@([^@\n]*thumbnail[^@\n]*)@', out, re.IGNORECASE)
        if m:
            tp = os.path.normpath(os.path.join(vdir, m.group(1)))
            if not os.path.exists(tp):
                out2 = re.sub(
                    r'\n[ \t]*dictionary thumbnails = '
                    r'\{[^{}]*\{[^{}]*\}[^{}]*\}', '', out)
                if out2 != out:
                    out = out2
        if out != txt:
            with open(fp, 'w', encoding='utf-8') as f:
                f.write(out)
            fixed += 1
    return fixed


def promote_root_to_usda(target, to_ascii=None):
    """Приводит корень ассета .usd к .usda (rename или конвертация).

    to_ascii(src, dst) — необязательный колбэк конвертации crate->usda
    ( должен бросить исключение / вернуть False при неудаче).
    Возвращает (новый_путь, заметка). Заметка None при успехе; при отказе
    путь не меняется и заметка объясняет причину (корень остаётся .usd).
    Идемпотентно: повторный вызов на .usda — no-op.
    """
    if not target or os.path.splitext(target)[1].lower() != '.usd':
        return target, 'не .usd — пропущено'
    if not os.path.exists(target):
        return target, 'файл не найден'
    usda = os.path.splitext(target)[0] + '.usda'
    if is_ascii_usd(target):
        # fan-out H21 (ссылки на _duplicateN) нельзя лечить переименованием:
        # корень станет .usda, но останется с висячими ссылками — нужен
        # hython-постпроцессор b2h_usd_layout (оператор вызовет его сам)
        try:
            with open(target, 'r', encoding='utf-8') as f:
                if '_duplicate' in f.read(1 << 20):
                    return target, 'fan-out refs — нужен layout-постпроцессор'
        except OSError:
            pass
        try:
            if os.path.exists(usda):
                os.remove(usda)
            os.replace(target, usda)
        except OSError as e:
            return target, 'rename failed: %s' % e
        try:
            _fix_self_reference(usda, os.path.basename(target))
        except OSError as e:
            return usda, 'файл переименован, правка ссылки не удалась: %s' % e
        try:
            fix_variant_wrappers(usda, os.path.basename(target))
        except OSError as e:
            return usda, 'variants-обёртки не поправлены: %s' % e
        return usda, None
    if to_ascii is None:
        return target, 'корень не ASCII (crate) — .usd оставлен'
    try:
        ok = to_ascii(target, usda)
    except Exception as e:
        return target, 'crate -> usda не удался: %s' % e
    if not ok or not os.path.exists(usda) or not is_ascii_usd(usda):
        return target, 'crate -> usda не удался (файл не записан/не ASCII)'
    try:
        _fix_self_reference(usda, os.path.basename(target))
        os.remove(target)
    except OSError as e:
        return usda, 'конвертация ок, правка/чистка не удалась: %s' % e
    try:
        fix_variant_wrappers(usda, os.path.basename(target))
    except OSError as e:
        return usda, 'variants-обёртки не поправлены: %s' % e
    return usda, None
