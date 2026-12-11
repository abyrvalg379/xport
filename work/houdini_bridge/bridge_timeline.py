# -*- coding: utf-8 -*-
"""Синхронизация плейбара Houdini (без bpy) — тестируется headless-смоуком.

Одно правило для авто-таймлайна: диапазон (playbackRange + frameRange) и
Real Time включаются вместе, иначе вьюпорт играет «по кадрам» независимо от
диапазона. Функция принимает playbar-подобный объект, поэтому проверяется
на стабе без GUI.
"""


def sync_playbar(playbar, f_start, f_end):
    """Выставить диапазон и включить Real Time. Возвращает строки лога."""
    log = []
    first = float(f_start)
    last = float(f_end)
    if tuple(playbar.playbackRange()) != (first, last):
        playbar.setPlaybackRange(first, last)
        playbar.setFrameRange(first, last)
        log.append('timeline: %d-%d' % (first, last))

    try:
        already = bool(playbar.isRealTime())
    except Exception:
        already = False
    if not already:
        try:
            playbar.setRealTime(True)
            log.append('timeline: real time on')
        except Exception as exc:
            log.append('WARN: real time: %s' % exc)
    return log
