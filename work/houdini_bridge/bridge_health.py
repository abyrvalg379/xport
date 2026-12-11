# -*- coding: utf-8 -*-
"""Health checks for the Blender-Houdini bridge.

Pure helpers: no bpy, no hou import at module level. The caller passes the
connected ``hou`` module (real or hrpyc proxy), so the same code runs in
Blender and in a headless smoke.
"""

HEADLESS_WARNING = (
    "Подключено к headless hython: hou.ui недоступен — sync viewport, "
    "раскладка /stage и frameAll не работают. Поднимите hrpyc в GUI Houdini "
    "(456.py) и переподключитесь."
)


def ui_warning(hou_module):
    """Return a warning for a UI-less Houdini, or None when UI is available.

    A missing ``isUIAvailable`` (older hou builds) is treated as unknown and
    stays silent; a raising call means the connection is not a usable GUI
    session, so the warning is shown.
    """
    try:
        has_ui = bool(hou_module.isUIAvailable())
    except AttributeError:
        return None
    except Exception:
        return HEADLESS_WARNING
    return None if has_ui else HEADLESS_WARNING
