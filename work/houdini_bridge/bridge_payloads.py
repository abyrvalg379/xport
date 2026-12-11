# -*- coding: utf-8 -*-
"""Решение «писать ли пейлоад» (без bpy) — тестируется headless-смоуком.

Режим stage-only rebuild: export_changed в Demo пересобирает /stage по всем
персонажам, но существующие файлы не перезаписывает — пишутся только
недостающие (новые версии). Логика вынесена из b2h_export, чтобы её можно
было проверить в hython без Blender.
"""

import hashlib
import os


def write_needed(path, skip_existing):
    """True, если пейлоад нужно записать.

    skip_existing=False — обычный экспорт, пишем всегда.
    skip_existing=True  — stage-only rebuild, пишем только отсутствующие файлы.
    """
    if not skip_existing:
        return True
    return not os.path.isfile(path)


def stamp_for(paths, extra=''):
    """Отпечаток входных пейлоадов: имя + размер + mtime и соль.

    Используется инкрементальным geo.usdc: одинаковый отпечаток = слой
    можно не пересобирать.
    """
    digest = hashlib.sha1()
    digest.update(str(extra).encode('utf-8'))
    for path in sorted(paths):
        try:
            stat = os.stat(path)
        except OSError:
            continue
        digest.update(os.path.basename(path).encode('utf-8'))
        digest.update(str(stat.st_size).encode('ascii'))
        digest.update(str(int(stat.st_mtime)).encode('ascii'))
    return digest.hexdigest()
