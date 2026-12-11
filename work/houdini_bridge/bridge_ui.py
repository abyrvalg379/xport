# -*- coding: utf-8 -*-
"""Bridge panel — v0.7 UI (концепция Grok-редизайна, реализация 2026-11-08).

Структура: CONNECTION (статус+версия+hip) → SELECTION (инспектор + Select
in Houdini) → EXPORT (режимы | большая кнопка | статус | frame range) →
ALTERNATIVE (Export Asset USD) → PIPELINE TOOLS (импорт) → сворачиваемые
Preferences.

Правила реализации (уроки раундов GPT/Grok, см. DEV_MANUAL §3):
- только стандартный UILayout; никаких RNA-записей в draw (краш), никаких
  несуществующих иконок (краш draw целиком); цвет — через alert/icon.
- Операторы и пропсы не менялись (кроме ADDитивного houdini_hippath);
  логика в b2h_export/b2h_op не тронута.
РЕЗЫ из ТЗ Grok (не реализовано осознанно):
- чекбокс «Ready to export» — дублирует статус-область под кнопкой (IDLE);
- «Sync Selection» = «Select in Houdini» (одна кнопка bridge.push_selection);
- Push Materials / Sync Attributes / Create LOP Network — бэкенда нет,
  кнопки-пустышки не добавляем;
- «Full Pipeline Mode» — не существует.
"""

import bpy
from mathutils import Vector

from . import b2h_export
from .b2h_export import get_objects_by_type, safe_houdini_name
from . import brand

# версия в заголовке панели — ДОЛЖНА совпадать с bl_info["version"]
# (0.6.1-фикс: раньше тут висело "0.7.0" — панель врала относительно мануала;
# 0.7.0 по роадмапу — будущий релиз H21)
_VERSION = "0.9.7"


class BRIDGE_OT_connection_label(bpy.types.Operator):
    bl_idname = "bridge.connection_label"
    bl_label = ""
    bl_options = {'INTERNAL'}

    tooltip: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, properties):
        return properties.tooltip if properties.tooltip else ""

    def execute(self, context):
        return {'FINISHED'}


class BRIDGE_OT_push_selection(bpy.types.Operator):
    """Select the matching /obj nodes in Houdini for the Blender selection"""
    bl_idname = "bridge.push_selection"
    bl_label = "Select in Houdini"
    bl_description = "Select the corresponding /obj nodes in Houdini " \
                     "(match by name; export first if none)"

    @classmethod
    def poll(cls, context):
        if not context.scene.bridge.houdini_connected:
            cls.poll_message_set("Houdini not connected")
            return False
        if context.mode != 'OBJECT':
            cls.poll_message_set("Invalid mode")
            return False
        if not context.selected_objects:
            cls.poll_message_set("No objects selected")
            return False
        return True

    def execute(self, context):
        connection = hou = None
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()
        except Exception:
            self.report({'ERROR'}, "Failed to connect to Houdini")
            return {'CANCELLED'}
        try:
            names = [safe_houdini_name(o.name) for o in context.selected_objects]
            net = hou.node('/obj')
            found = []
            if net is not None:
                first = True
                for nm in names:
                    nd = net.node(nm)
                    if nd is None:
                        continue
                    nd.setSelected(True, clear_others=first)
                    first = False
                    found.append(nm)
            try:
                if found:
                    ne = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
                    if ne is not None:
                        ne.cd('/obj')
                        ne.homeToSelection()
            except Exception:
                pass
            if found:
                self.report({'INFO'},
                            "Selected in Houdini: %s" % ', '.join(found))
            else:
                self.report({'WARNING'},
                            "No matching /obj nodes — export first")
            return {'FINISHED'}
        finally:
            if connection:
                del connection
            if hou:
                del hou


# ── хелперы представления ────────────────────────────────────────────────

def _section_head(layout, text, badge=""):
    """Заголовок секции: маленький caps-текст + бейдж справа."""
    head = layout.row(align=True)
    head.scale_y = 0.6
    head.label(text=text)
    if badge:
        b = head.row()
        b.alignment = 'RIGHT'
        b.label(text=badge)
    return head


def _export_blockers(bl, context, selected_objcets):
    """Первый блокер bridge-экспорта или None."""
    if not bl.houdini_connected:
        return ("Connect Houdini — кнопка в CONNECTION", 'UNLINKED')
    if context.mode != 'OBJECT':
        return ("Switch to Object Mode", 'OBJECT_DATAMODE')
    if not selected_objcets:
        return ("Select grp / rig / geo", 'RESTRICT_SELECT_OFF')
    return None


def _draw_connection(layout, bl, context):
    """CONNECTION: цветной статус, версия, hip-путь, refresh."""
    connected = bl.houdini_connected
    _section_head(layout, "CONNECTION",
                  "LINKED" if connected else "DISCONNECTED")

    box = layout.box()
    box.alert = not connected

    row = box.row(align=True)
    if connected:
        row.label(text="LINKED · Houdini %s" % bl.houdini_version,
                  icon='LINKED')
        row.operator("bridge.reconnect", text="", icon='FILE_REFRESH')
        if bl.houdini_hippath:
            hip = box.row()
            hip.scale_y = 0.7
            _p = bl.houdini_hippath.replace('\\', '/')
            hip.label(text="hip: " + _p)
    else:
        row.label(text="Houdini не подключен", icon='UNLINKED')
        row.operator("bridge.reconnect", text="Connect")
    # Контекст импорта виден ВСЕГДА (фидбэк 14.11.2026: переключатель
    # пропадал при отсутствии подключения). Две кнопки-тумблера рядом:
    # toggle=True для enum рисует каждый item кнопкой, активная — синяя.
    ctx = box.row(align=True)
    ctx.scale_y = 0.9
    ctx.prop(bl, "export_context", toggle=True)
    # compat (0.6.1): пресет = какое дерево нод строится в /stage
    # (пока только Component; см. export_preset в bridge_props)
    if bl.export_context == 'STAGE':
        prst = box.row()
        prst.scale_y = 0.9
        prst.prop(bl, "export_preset", text="Preset")
        # BAKED (0.7.0): формат пейлоада запечённой анимации —
        # виден только при выбранном пресете Baked
        if bl.export_preset == 'BAKED':
            fmt = box.row()
            fmt.scale_y = 0.9
            fmt.prop(bl, "baked_format", text="Format")
        # Component Demo: прим, под которым лежат geo-варианты
        # (Explore Variants раскладывает их рядом)
        if bl.export_preset == 'COMPONENT_DEMO':
            root = box.row()
            root.scale_y = 0.9
            root.prop(bl, "playback_primpattern", text="Playback root prim")


def _draw_selection(layout, bl, context, selected_objcets):
    """SELECTION: инспектор по типам + total verts + Select in Houdini."""
    verts = 0
    for ob in selected_objcets:
        try:
            if ob.type == 'MESH':
                verts += len(ob.data.vertices)
        except Exception:
            pass
    _section_head(layout, "SELECTION",
                  "%d OBJ · %s VERTS" % (len(selected_objcets),
                                         ("%d" % verts) if verts else "—"))

    box = layout.box()

    if bl.is_exporting:
        box.progress(factor=bl.export_progress, type="BAR",
                     text=bl.export_message)
        return

    if not selected_objcets:
        box.label(text="Awaiting selection.", icon='GHOST_ENABLED')
        return

    groups = get_objects_by_type(selected_objcets)

    # ── RIG + MESHES (группы арматур) ───────────────────────────────────
    arm_groups = groups.get('ARMATURE', [])
    if arm_groups:
        total = sum(1 + len(gr['meshes']) for gr in arm_groups)
        head = box.row(align=True)
        head.prop(bl, "ui_open_rig", text="RIG + MESHES", toggle=True,
                  icon='ARMATURE_DATA', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(total))
        if bl.ui_open_rig:
            body = box.box()
            for gr in arm_groups:
                arm = gr['armature']
                r = body.row(align=True)
                r.label(text=arm.name, icon='OUTLINER_OB_ARMATURE')
                # v0.8.7: версия пейлоада + бамп. Бамп = «этот персонаж
                # изменён» — 'Export changed only' перегонит только его
                r.label(text='v%03d' % (arm.get('b2h_v') or 1))
                r.scale_x = 0.9
                op = r.operator('b2h.bump_version', text='',
                                icon='LOOP_BACK')
                op.armature = arm.name
                for m in gr['meshes']:
                    r = body.row()
                    r.label(text="    " + m.name, icon='OBJECT_DATAMODE')
            # легаси SOP-раскладка (/obj): на студийный /stage-маршрут не
            # влияет (cgeo читает пейлоады с диска, а не /obj-ноды) —
            # в STAGE-контексте не показываем (фидбэк 14.11.2026: панель
            # не должна показывать функционал, неактивный для контекста)
            if bl.export_context == 'OBJ':
                body.prop(bl, "mesh_type", text="Group: meshes as")

    # ── EMPTY ───────────────────────────────────────────────────────────
    empties = groups.get('EMPTY', [])
    if empties:
        head = box.row(align=True)
        head.prop(bl, "ui_open_empty", text="EMPTY", toggle=True,
                  icon='EMPTY_DATA', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(len(empties)))
        if bl.ui_open_empty:
            body = box.box()
            for ob in empties:
                body.row().label(text=ob.name, icon='EMPTY_DATA')
            body.prop(bl, "empty_type", text="Group: empties as")

    # ── CURVES ──────────────────────────────────────────────────────────
    curves = groups.get('CURVE', []) + groups.get('CURVES', [])
    if curves:
        head = box.row(align=True)
        head.prop(bl, "ui_open_curve", text="CURVES", toggle=True,
                  icon='CURVE_BEZCURVE', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(len(curves)))
        if bl.ui_open_curve:
            body = box.box()
            for ob in curves:
                body.row().label(text=ob.name, icon='CURVE_BEZCURVE')
            # легаси SOP-раскладка — см. комментарий у mesh_type выше
            if bl.export_context == 'OBJ':
                body.prop(bl, "curve_type", text="Group: curves as")

    # ── LIGHTS ──────────────────────────────────────────────────────────
    lights = groups.get('LIGHT', [])
    if lights:
        head = box.row(align=True)
        head.prop(bl, "ui_open_light", text="LIGHTS", toggle=True,
                  icon='LIGHT', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(len(lights)))
        if bl.ui_open_light:
            body = box.box()
            for ob in lights:
                body.row().label(text=ob.name, icon='LIGHT')

    # ── CAMERAS ─────────────────────────────────────────────────────────
    cams = groups.get('CAMERA', [])
    if cams:
        head = box.row(align=True)
        head.prop(bl, "ui_open_cam", text="CAMERAS", toggle=True,
                  icon='CAMERA_DATA', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(len(cams)))
        if bl.ui_open_cam:
            body = box.box()
            for ob in cams:
                body.row().label(text=ob.name, icon='CAMERA_DATA')

    # ── MESH вне ригов + неподдержанные типы ────────────────────────────
    stray = groups.get('MESH', [])
    if stray:
        head = box.row(align=True)
        head.prop(bl, "ui_open_mesh", text="MESH", toggle=True,
                  icon='OBJECT_DATAMODE', emboss=False)
        cnt = head.row()
        cnt.alignment = 'RIGHT'
        cnt.label(text=str(len(stray)))
        if bl.ui_open_mesh:
            body = box.box()
            for ob in stray:
                body.row().label(text=ob.name, icon='OBJECT_DATAMODE')
            # легаси SOP-раскладка (/obj): на студийный /stage-маршрут не
            # влияет (cgeo читает пейлоады с диска, а не /obj-ноды) —
            # в STAGE-контексте не показываем (фидбэк 14.11.2026: панель
            # не должна показывать функционал, неактивный для контекста)
            if bl.export_context == 'OBJ':
                body.prop(bl, "mesh_type", text="Group: meshes as")

    for obj_type, objects_list in groups.items():
        if obj_type in ('MESH', 'CURVE', 'CURVES', 'EMPTY', 'EMPTY_IMAGE',
                        'CAMERA', 'LIGHT', 'ARMATURE'):
            continue
        icon = b2h_export.OBJECT_TYPE_ICONS.get(obj_type, 'NONE')
        box.alert = True
        box.label(text="%d %s — Not supported yet" % (len(objects_list), obj_type),
                  icon=icon)
        box.alert = False

    # ── Select in Houdini ───────────────────────────────────────────────
    push = box.row()
    push.operator("bridge.push_selection", text="Select in Houdini")


def _draw_export_route(layout, bl, context, selected_objcets):
    """EXPORT: режимы → большая кнопка → статус → frame range."""
    blocker = _export_blockers(bl, context, selected_objcets)
    _section_head(layout, "EXPORT",
                  "LINKED" if bl.houdini_connected else "OFFLINE")

    box = layout.box()

    # режимы поверх кнопки (Grok: активная подсвечивается — toggle и так
    # подсвечивается; Rest Pose гасит Animation — семантика п.6)
    grid = box.row(align=True)
    grid.scale_y = 1.1
    grid.prop(bl, "export_live_rig", text="Rest Pose", toggle=True)
    col_anim = grid.column(align=True)
    col_anim.enabled = not bl.export_live_rig
    col_anim.prop(bl, "export_animation", text="Animation", toggle=True)

    btn = box.row()
    btn.scale_y = 1.7
    btn.operator("b2h.export_selected", text='EXPORT TO HOUDINI')
    btn.enabled = blocker is None and not bl.is_exporting

    # v0.8.7: перегон только изменённых (версия пейлоада hip vs диск)
    if (bl.export_context == 'STAGE'
            and bl.export_preset in ('COMPONENT', 'COMPONENT_DEMO')):
        ch = box.row()
        ch.scale_y = 0.9
        ch.operator("b2h.export_changed", text="Export changed only",
                    icon='FILE_REFRESH')
        ch.enabled = (blocker is None and not bl.is_exporting
                      and bl.houdini_connected)

    # ── статус маршрута: постоянная область, три состояния ──────────────
    # IDLE (Ready/блокер) · RUNNING (шкала) · COMPLETED (держится до
    # следующего запуска — в сообщении зашит тип маршрута)
    msg = bl.export_message or ""
    if bl.is_exporting:
        run = box.row()
        run.label(text=msg or "Sending assets to Houdini...", icon='SORT_ASC')
        prog = box.row()
        prog.progress(factor=bl.export_progress, type="BAR",
                      text="%d%%" % int((bl.export_progress or 0) * 100))
    elif "COMPLETE" in msg:
        done = box.row()
        done.label(text=msg, icon='CHECKMARK')
    elif blocker is not None:
        blk = box.row()
        blk.alert = True
        blk.label(text=blocker[0], icon=blocker[1])
    else:
        box.label(text="Ready to export", icon='CHECKMARK')

    # ── мета-строка ─────────────────────────────────────────────────────
    meta = box.row()
    meta.scale_y = 0.7
    sc = context.scene
    meta.label(text="Frame Range %d–%d · %d fps"
               % (sc.frame_start, sc.frame_end, sc.render.fps))


def _draw_usd_route(layout, bl):
    """ALTERNATIVE: самодостаточный USD-ассет (кнопка на cout/usd rop)
    + экспорт запечённой анимации в файлы (0.7.0, по аналогии)."""
    _section_head(layout, "ALTERNATIVE")
    box = layout.box()
    row = box.row()
    row.scale_y = 1.25
    row.operator("b2h.export_asset_usd", text="Export Asset USD",
                 icon='PACKAGE')
    row.enabled = bl.houdini_connected and not bl.is_exporting
    # фидбэк 12.11.2026 («пиздец как неочевидно»): механизм кнопки должен
    # быть виден прямо в панели — USD пишет ваш Houdini, кнопка лишь
    # программно жмёт Save ноды cout (/stage) по диапазону кадров
    hint = box.row()
    hint.scale_y = 0.72
    hint.label(text="USD собирает ваш Houdini:", icon='INFO')
    hint = box.row()
    hint.scale_y = 0.72
    hint.label(text="кнопка жмёт Save ноды cout (/stage)")
    hint = box.row()
    hint.scale_y = 0.72
    hint.label(text="по диапазону кадров, корень → .usda")
    row = box.row(align=True)
    row.prop(bl, "asset_binary", text="Binary (.usdc)")
    row.prop(bl, "asset_usdz", text="Transport (.usdz)")
    # v0.9.0: stride тайм-сэмплов — 1 = каждый кадр (студийный дефолт),
    # 2+ = прореживание после записи (вес и время доставки ↓)
    box.prop(bl, "usd_stride")
    # запечённая анимация в файлы (0.7.0): FBX / Alembic кеши пишутся
    # в geo/b2h/bake/ БЕЗ Houdini (тот же пейлоад, что ест пресет BAKED)
    row = box.row(align=True)
    row.scale_y = 1.1
    op = row.operator("b2h.export_baked_files", text="Baked FBX",
                      icon='ANIM_DATA')
    op.format = 'FBX'
    op = row.operator("b2h.export_baked_files", text="Baked ABC",
                      icon='ANIM_DATA')
    op.format = 'ALEMBIC'


def _draw_pipeline_tools(layout):
    """PIPELINE TOOLS: реальные мостовые операции."""
    _section_head(layout, "PIPELINE TOOLS")
    box = layout.box()
    col = box.column(align=True)
    col.scale_y = 1.1
    col.operator("h2b.pull_selected", text="Import from Houdini")
    col.operator("h2b.import_usd", text="Import USD (displayed stage)")
    col.operator("h2b.import_gltf", text="Import Animated (glTF)")
    col.operator("h2b.import_json", text="Import JSON (manual)")


def _draw_preferences(layout, bl):
    box = layout.box()
    row = box.row(align=True)
    row.prop(bl, "switch_to_houdini", toggle=True)
    row.prop(bl, "sync_viewport", toggle=True)
    row = box.row(align=True)
    row.prop(bl, "set_frame_range", toggle=True)
    row.prop(bl, "export_materials", toggle=True)
    row = box.row(align=True)
    row.prop(bl, "use_job_build", toggle=True)
    box.operator("bridge.install",
                 text="Install Houdini bridge", icon='LINKED')


class BridgePanel(bpy.types.Panel):
    bl_label = f"{brand.BRAND_NAME} v{_VERSION}"
    bl_idname = "VIEW3D_PT_BridgePanel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = brand.BRAND_TAB

    def draw(self, context):
        layout = self.layout
        bl = context.scene.bridge
        selected_objcets = context.selected_objects
        _draw_connection(layout, bl, context)
        _draw_selection(layout, bl, context, selected_objcets)
        _draw_export_route(layout, bl, context, selected_objcets)
        _draw_usd_route(layout, bl)
        _draw_pipeline_tools(layout)


class Settings_Export_Panel(bpy.types.Panel):
    bl_label = "Preferences"
    bl_idname = "VIEW3D_PT_SettingsExport"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = brand.BRAND_TAB
    bl_parent_id = "VIEW3D_PT_BridgePanel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw_header(self, context):
        self.layout.label(text="", icon='TOOL_SETTINGS')

    def draw(self, context):
        layout = self.layout
        bl = context.scene.bridge
        _draw_preferences(layout, bl)


class ExplodedView_Panel(bpy.types.Panel):
    bl_label = "Exploded View"
    bl_idname = "VIEW3D_PT_ExplodedView"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = brand.BRAND_TAB
    bl_parent_id = "VIEW3D_PT_BridgePanel"

    def draw_header(self, context):
        self.layout.label(text="", icon='FULLSCREEN_ENTER')

    @classmethod
    def poll(cls, context):
        for obj in context.selected_objects:
            if "packed_id" in obj:
                return True
        col = context.collection
        if col and "packed_id" in col:
            return True
        return False

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        col = box.column()
        col.prop(context.scene.bridge, "exploded_scale")


def update_exploded_scale(self, context):
    scale_value = self.exploded_scale

    # Get the first packed_id from selected objects or collection
    packed_id = None

    for obj in context.selected_objects:
        if "packed_id" in obj:
            packed_id = obj["packed_id"]
            break

    if not packed_id:
        col = context.collection
        if col and "packed_id" in col:
            packed_id = col["packed_id"]

    if not packed_id:
        return

    # Get all matching objects
    matching_objects = [obj for obj in context.scene.objects
                        if "packed_id" in obj and obj["packed_id"] == packed_id and "pivot" in obj]

    # Update positions
    for obj in matching_objects:
        if 'pivot' in obj:
            pivot = Vector(obj['pivot'])
            direction = (pivot).normalized()
            obj.location = pivot + direction * scale_value


def ShowMessageBox(message="", title=brand.BRAND_NAME + " Houdini Import", icon='ERROR'):
    def draw(self, context):
        self.layout.label(text=message)
    bpy.context.window_manager.popup_menu(draw, title=title, icon=icon)


def selected_text_panel(grouped):

    texts = []

    for obj_type, objects_list in grouped.items():

        # Armatures are stored as dicts, handle separately
        if obj_type == 'ARMATURE':
            for group in objects_list:
                arm_name = group['armature'].name
                meshes = group['meshes']
                if len(meshes) == 1:
                    text = f"{arm_name} + {meshes[0].name} Mesh"
                elif len(meshes) > 1:
                    text = f"{arm_name} + {len(meshes)} Meshes"
                else:
                    text = arm_name
                icon = b2h_export.OBJECT_TYPE_ICONS.get('ARMATURE', 'NONE')
                texts.append({'text': text, 'type': 'ARMATURE', 'icon': icon})
            continue

        if len(objects_list) == 1:
            text = f"{objects_list[0].name}"
        else:
            if obj_type == 'EMPTY':
                plural = "Empties"
            elif obj_type == 'MESH':
                plural = "Meshes"
            else:
                plural = f"{obj_type.capitalize()}s"

            text = f"{len(objects_list)} {plural}"

        icon = b2h_export.OBJECT_TYPE_ICONS.get(obj_type, "NONE")
        texts.append({'text': text, 'type': obj_type, 'icon': icon})

    return texts


# ── Защита таба от CleanPanels (extensions/user_default/CleanPanels) ────────
# Внешнее расширение CleanPanels переименовывает табы аддонов по своей
# таблице (`preferences().addon_info_for_renaming[...].tab_name`) и
# применяет это ПОСЛЕ нашей регистрации; плюс умеет патчить строку
# `bl_category = …` прямо в исходнике (regex ^\s*bl_category\s*=).
# Защита (а): присвоение ПОСЛЕ тела класса — паттерн исходникового патчера
# его не ловит, а выполняется оно последним при импорте.
BridgePanel.bl_category = brand.BRAND_TAB
Settings_Export_Panel.bl_category = brand.BRAND_TAB
ExplodedView_Panel.bl_category = brand.BRAND_TAB

# Защита (б): CleanPanels применяет свой таб ещё ПОЗЖЕ (при своей загрузке /
# смене активной категории) — одноразовый таймер возвращает таб к бренду,
# если он был переименован. Имена прежних установок хранятся В ДАННЫХ
# МАШИНЫ (префы CleanPanels), в коде продукта их нет; набор пуст —
# механизм оставлен на случай будущих переименований.
_STALE_TABS = set()
_PANELS = (BridgePanel, Settings_Export_Panel, ExplodedView_Panel)


def _enforce_brand_tab():
    """Периодическая (10 с) проверка: вернуть таб только из _STALE_TABS.

    Первый запуск через 2 с после загрузки — как раз когда CleanPanels
    успевает применить своё сохранённое переименование. Повтор нужен:
    он может пере-применить таб и позже (смена категорий в его UI).
    Работа — 3 сравнения строки, при выключенном аддоне пропускается.
    """
    try:
        if 'houdini_bridge' in bpy.context.preferences.addons:
            changed = False
            for cls in _PANELS:
                try:
                    if (cls.bl_category in _STALE_TABS
                            and cls.bl_category != brand.BRAND_TAB):
                        cls.bl_category = brand.BRAND_TAB
                        changed = True
                except Exception:
                    pass
            if changed:
                for cls in reversed(_PANELS):
                    try:
                        bpy.utils.unregister_class(cls)
                    except Exception:
                        pass
                for cls in _PANELS:
                    try:
                        bpy.utils.register_class(cls)
                    except Exception:
                        pass
                print("BRIDGE: stale tab name restored ->",
                      brand.BRAND_TAB)
    except Exception as e:
        # таймер с исключением снимается с регистрации — этого нельзя
        # допускать (рецидив «таб снова переименован» 10.11.2026)
        print("BRIDGE _enforce_brand_tab error:", e)
    return 10.0


if not bpy.app.timers.is_registered(_enforce_brand_tab):
    # persistent=True ОБЯЗАТЕЛЕН: без него Load .blend сбрасывает таймер
    # (рецидив 10.11.2026: таб снова перекрасился после загрузки файла —
    # таймер должен переживать загрузку, как и autoconnect_tick)
    bpy.app.timers.register(_enforce_brand_tab, first_interval=2.0,
                            persistent=True)
