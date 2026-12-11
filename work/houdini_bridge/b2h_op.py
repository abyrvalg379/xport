import bpy
import sys
import json
import math
import os
import re
import shutil
import time
import subprocess
import traceback





from bpy.types import Operator
from . import b2h_export, bridge_connection, h2b_import, h2b_pull
from . import brand
from . import playback
from . import bridge_timeline
from . import bridge_payloads
from . import bridge_h2b_usd
from . import bridge_h2b_gltf
from . import bridge_job
from . import bridge_health




_PHASE_B_DEBUG = []  # v0.8.6 отладка poll-таймера (traceback падений)


class _AsyncBridge(object):
    """Чтение настроек из снапшота: bpy вне main thread недоступен,
    а фаза B (сборка /stage) идёт в фоновом потоке (v0.8.6)."""

    def __init__(self, snap):
        self._s = snap

    def __getattr__(self, k):
        try:
            return self._s[k]
        except KeyError:
            raise AttributeError(k)


class _AsyncScene(object):
    def __init__(self, snap):
        self.bridge = _AsyncBridge(snap)
        self._s = snap

    @property
    def frame_start(self):
        return self._s['frame_start']

    @property
    def frame_end(self):
        return self._s['frame_end']


class _AsyncCtx(object):
    """Прокси context для _process_export_tail в потоке."""

    def __init__(self, snap):
        self.scene = _AsyncScene(snap)


# Ветка проигрывания пресета Component Demo живёт в playback.py:
# сборка/запечка, уборка ветки и display-флаг (см. smoke_rev7).


class B2H_OT_export_selected(Operator):
    """Export selected objects to Houdini"""
    bl_idname = "b2h.export_selected"
    bl_label = "Export to Houdini"
    bl_description = "Exporting to Houdini supports: Meshes, Curves, Cameras and Empties."


    combine_nulls: bpy.props.BoolProperty(
        name="Group Empties together",
        description="Adds all Empties inside a subnet instead of placing them directly on Object level",
        default=False
    )
    
    dialog_type: bpy.props.EnumProperty(
        items=[
            ('NONE', "None", ""),
            ('EMPTIES', "Empties Dialog", ""),
            ('MESHES', "Meshes Dialog", ""),
        ],
        default='NONE'
    )

    def execute(self, context):
        
        connection = hou = None 
        
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()
        except Exception as first_error:
            print(f"First attempt failed, trying to reconnect:\n{first_error}")

            try:
                bpy.ops.bridge.reconnect()
                # compat (0.6.1): reconnect добавляет lib-путь в sys.path,
                # но первый `import hrpyc` уже упал → имя hrpyc в этой
                # функции локальное и НЕ привязано (UnboundLocalError на
                # следующей строке). Импорт нужно ПОВТОРИТЬ после реконнекта.
                import hrpyc
                connection, hou = hrpyc.import_remote_module()
            except Exception as e:
                print(f"Second time failed:\n{e}")
                self.report({'ERROR'}, "Failed to connect to Houdini")
                return {'CANCELLED'}
            
            
        
        # v0.8.6: STAGE+COMPONENT — асинхронно. Фаза A (bpy: пейлоады)
        # синхронно на main thread, фаза B (сборка /stage, чистый hrpyc) —
        # в фоновом потоке со СВОИМ состоянием (bpy из потока недоступен).
        # SOP-путь и пресет BAKED остаются синхронными (там bpy внутри).
        _async = (context.scene.bridge.export_context == 'STAGE'
                  and context.scene.bridge.export_preset
                  in ('COMPONENT', 'COMPONENT_DEMO'))
        env = None
        if _async:
            _bl = context.scene.bridge
            _bl.is_exporting = True
            _bl.export_message = "Export: writing payloads..."
            env = {'async': True,
                   'state': {'msg': '', 'error': None, 'done': False},
                   'snap': {
                       'export_context': _bl.export_context,
                       'export_preset': _bl.export_preset,
                       'playback_primpattern': _bl.playback_primpattern,
                       'new_version': _bl.new_version,
                       'use_job_build': _bl.use_job_build,
                       'camera_type': _bl.camera_type,
                       'switch_to_houdini': _bl.switch_to_houdini,
                       'frame_start': context.scene.frame_start,
                       'frame_end': context.scene.frame_end,
                   },
                   'selected_objects_bpy': list(context.selected_objects)}

        try:
            # CONNECTION SUCCESFUL
            # захарднить kinefx Rig Pose onExit ДО любых destroy'ов (п.20/30)
            b2h_export.ensure_rigpose_patch(connection)
            success = self.process_export(context, connection, hou, env)
            if _async and success == 'PHASE_A_DONE':
                # фаза B уходит в поток; финализация — в poll-таймере
                self._spawn_phase_b(env, connection, hou)
                return {'FINISHED'}
            # compat (0.5.4): панель показывает тип завершённого маршрута
            context.scene.bridge.export_message = "BRIDGE EXPORT COMPLETE"
            return {'FINISHED'}
        except Exception as e:

            error_trace = traceback.format_exc()
            print(f"Export failed:\n{error_trace}")

            # Delay popup to ensure UI context is available
            def show_error():
                error_message = f"{error_trace}"
                bpy.ops.h2b.show_import_error('INVOKE_DEFAULT', title=brand.BRAND_NAME + ' Export Failed!', error_message=error_message)
                return None  # Don't repeat timer

            bpy.app.timers.register(show_error, first_interval=0.5)

            return {'CANCELLED'}
        finally:
            if connection:
                del connection
            if hou:
                del hou

            # Reset progress — НО не для запущенной async-фазы B: её
            # статусы живут до конца poll-таймера
            if not (env and env['state'].get('spawned')):
                context.scene.bridge.is_exporting = False
                context.scene.bridge.export_progress = 0.0
                context.scene.bridge.export_message = ""
    def invoke(self, context, event):
        
        # # Extra dialog before exporting
        # objects = b2h_export.get_objects_by_type(context.selected_objects)
        # empties = objects.get('EMPTY')
        
        # if empties and len(empties) > 4 and context.scene.bridge.empty_type == 'NULLS':
        #     self.dialog_type = 'EMPTIES'
        #     self.combine_nulls = True
        #     return context.window_manager.invoke_props_dialog(self, title=f"{len(empties)} Empties as Object Nulls", confirm_text="Proceed")            
        
        return self.execute(context)
    
    
    def draw(self, context):
        layout = self.layout
        
        if self.dialog_type == 'EMPTIES':
            col = layout.column()
            col.label(text="Do you want to combine them in a subnet?")

            row = col.row()
            row.prop(self, "combine_nulls", text="Combine")
        else:
            layout.label('HOW?')
    
       
    @classmethod
    def poll(cls, context):
        
        if not context.scene.bridge.houdini_connected:
            cls.poll_message_set("Houdini not connected")
            return False
        
        if context.mode not in {'OBJECT'}:
            cls.poll_message_set("Invalid mode")
            return False
        
        # if not context.selected_objects:
        #     cls.poll_message_set("No objects selected")
        #     return False
            
            
        return True
    
    
    def progress(self, context, factor, message):
        context.scene.bridge.export_progress = factor
        context.scene.bridge.export_message = message
        try:
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        except Exception:
            # background/headless mode has no window to redraw
            pass
        
    
    def _spawn_phase_b(self, env, connection, hou):
        """Фаза B в фоновом потоке (v0.8.6): сборка /stage через
        _process_export_tail; финализация (bpy) — в poll-таймере."""
        state = env['state']
        state['spawned'] = True

        def worker():
            try:
                ctx = _AsyncCtx(env['snap'])
                self._process_export_tail(ctx, connection, hou, env)
                if env.get('error'):
                    state['error'] = env['error']
            except Exception:
                import traceback as _tb
                state['error'] = _tb.format_exc()
            finally:
                state['done'] = True

        import threading
        threading.Thread(target=worker, daemon=True).start()

        def poll():
            try:
                if not state['done']:
                    if state['msg']:
                        bpy.context.scene.bridge.export_message = \
                            state['msg']
                    return 0.5
                bl = bpy.context.scene.bridge
                bl.is_exporting = False
                if state['error']:
                    print("BRIDGE: async export failed:")
                    print(state['error'])
                    bl.export_message = "EXPORT FAILED (см. консоль)"
                    try:
                        bpy.ops.h2b.show_import_error(
                            'INVOKE_DEFAULT',
                            title=brand.BRAND_NAME + ' Export Failed!',
                            error_message=state['error'])
                    except Exception:
                        pass
                    return None
                # ВНИМАНИЕ: self (оператор-инстанс) мёртв после выхода из
                # execute — StructRNA removed (14.11.2026). Только bpy-пропы.
                bl.export_progress = 1.0
                bl.export_message = "BRIDGE EXPORT COMPLETE"
                try:
                    bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP',
                                            iterations=1)
                except Exception:
                    pass
                if env['snap'].get('switch_to_houdini'):
                    bridge_connection.jump_to_houdini()
                for obj in env.get('selected_objects_bpy', []):
                    try:
                        obj.select_set(True)
                    except Exception:
                        pass
                if env.get('selected_objects_bpy'):
                    try:
                        bpy.context.view_layer.objects.active = \
                            env['selected_objects_bpy'][0]
                    except Exception:
                        pass
                return None
            except Exception:
                import traceback as _tb
                _PHASE_B_DEBUG.append(_tb.format_exc())
                raise

        if not bpy.app.timers.is_registered(poll):
            bpy.app.timers.register(poll, first_interval=0.5)

    def process_export(self, context, connection, hou, env=None):
        env = env if env is not None else {}
        
        
        selected_objects = context.selected_objects

        # if len(selected_objects) == 0:
        #     return True
        

        # Start progress
        context.scene.bridge.is_exporting = True

        # Fresh diagnostic log per export (everything else appends, so
        # markers written during the export survive to the end)
        try:
            with open(os.path.join(os.path.expanduser('~'),
                                   'b2h_log.txt'), 'w') as _f:
                _f.write('--- export begin ---\n')
        except Exception:
            pass
                    
        
        objects = b2h_export.get_objects_by_type(selected_objects)
        print(objects)
        
        network_editor = b2h_export.getNetworkEditor(hou)
        
        # Deselect all, will select each one when exporting
        bpy.ops.object.select_all(action='DESELECT')
        
        
        # Create the main export folder
        blend_path = bpy.data.filepath
        if blend_path: # Unsaved blender file, let's export to Desktop
            folder_path = os.path.join(os.path.dirname(blend_path), "geo", "b2h")
        else:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            folder_path = os.path.join(desktop, "geo", "b2h") 
        os.makedirs(folder_path, exist_ok=True)
        
        
        if context.scene.bridge.sync_viewport:
            b2h_export.sync_viewport(context, hou, connection)
            
        if context.scene.bridge.set_frame_range:
            f_start = context.scene.frame_start
            f_end = context.scene.frame_end
            hou.playbar.setFrameRange(f_start, f_end)

        
        if int(hou.fps()) != int(context.scene.render.fps) and context.scene.bridge.export_animation:
            message = f"Frame rates don't match!\nBlender: {int(context.scene.render.fps)}\nHoudini: {int(hou.fps())}"
            h2b_import.ShowMessageBox(message, title="Exporting", icon="INFO")

            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)

            #hou.setFps(context.scene.render.fps)

        
        
            
                
            
        with hou.undos.group(brand.BRAND_NAME): # TODO special undo name depending on types


            

            

            #Set /obj level when exporting
            if len(selected_objects) > 0:
                network_editor.cd('/obj')

            hou.clearAllSelected()

            # snapshot /obj children for STAGE export diff
            _obj_before = None
            if context.scene.bridge.export_context == 'STAGE':
                _obj_level = hou.node('/obj')
                _obj_before = set(n.name() for n in _obj_level.children()) if _obj_level else set()

            # import time
            # time.sleep(0.2)
            
            # BAKED (0.7.0): стандартные пейлоады (FBX / Mesh_*.usd + /obj)
            # этому пресету не нужны — в его ветке свои кеш-пейлоады
            # (b2h_export.export_baked_payloads, папка bake/). Единственное
            # осознанное отступление от «пейлоады от пресета не зависят».
            _skip_payloads = (
                context.scene.bridge.export_context == 'STAGE'
                and context.scene.bridge.export_preset == 'BAKED')

            if not _skip_payloads and 'MESH' in objects:
                b2h_export.export_meshes(hou, objects['MESH'], folder_path)

            if not _skip_payloads and 'CURVE' in objects:
                b2h_export.export_curves(hou, objects['CURVE'], folder_path)

            if not _skip_payloads and 'CURVES' in objects:
                b2h_export.export_curves(hou, objects['CURVES'], folder_path)

            if not _skip_payloads and 'CAMERA' in objects:
                b2h_export.export_cameras(hou, objects['CAMERA'])

            if not _skip_payloads and 'EMPTY' in objects:
                as_nulls = context.scene.bridge.empty_type == 'NULLS'
                b2h_export.export_empties(hou, objects['EMPTY'], as_nulls=as_nulls, combine_nulls=self.combine_nulls)

            if not _skip_payloads and 'EMPTY_IMAGE' in objects:
                b2h_export.export_empty_images(hou, objects['EMPTY_IMAGE'])

            if not _skip_payloads and 'LIGHT' in objects:
                b2h_export.export_lights(hou, objects['LIGHT'])

            if not _skip_payloads and 'ARMATURE' in objects:
                b2h_export.export_armatures(hou, objects['ARMATURE'], folder_path)

            # Диапазон АКТИВНОЙ анимации экспортируемых объектов — по
            # реальным экшнам, а не по рамке сцены (рамка часто остаётся
            # дефолтной 1–250). Считается здесь, в фазе A, где живёт bpy:
            # фаза B идёт в потоке и bpy трогать не может. None = анимации
            # нет → таймлайн Houdini не трогаем.
            try:
                _alo = _ahi = None
                for _o in selected_objects:
                    _ad = getattr(_o, 'animation_data', None)
                    _act = getattr(_ad, 'action', None) if _ad else None
                    if _act is None:
                        continue
                    _r = _act.frame_range
                    _alo = _r[0] if _alo is None else min(_alo, _r[0])
                    _ahi = _r[1] if _ahi is None else max(_ahi, _r[1])
                env['anim_range'] = ((int(math.floor(_alo)),
                                      int(math.ceil(_ahi)))
                                     if _alo is not None else None)
            except Exception:
                env['anim_range'] = None

            # ASYNC (v0.8.6): bpy-часть (пейлоады) готова — окружение
            # фазы B в env; при async возврат: хвост продолжится в потоке
            # (_process_export_tail), при sync — сразу ниже.
            env.update(objects=objects, folder_path=folder_path,
                       selected_objects=selected_objects,
                       network_editor=network_editor,
                       _obj_before=_obj_before,
                       job_base=os.path.dirname(os.path.dirname(folder_path)))
            if env.get('async'):
                return 'PHASE_A_DONE'

    def _process_export_tail(self, context, connection, hou, env):
        """Фаза B (v0.8.6): сборка /stage — чистый hrpyc + минимум чтений
        настроек (sync = реальный context, async = _AsyncCtx от снапшота).
        Выделена из process_export при разрезе фаз; в async вызывается
        из фонового потока _spawn_phase_b."""
        objects = env['objects']
        folder_path = env['folder_path']
        selected_objects = env['selected_objects']
        network_editor = env['network_editor']
        _obj_before = env.get('_obj_before') or set()
        _async = env.get('async', False)
        state = env.get('state')
        if _async and state is not None:
            state['msg'] = 'Export: building /stage...'
        with hou.undos.group(brand.BRAND_NAME):
            # ── пресеты экспорта (0.6.1) ──────────────────────────────
            # Пресет (scene.bridge.export_preset) выбирает, КАКОЕ дерево
            # нод строится в /stage. COMPONENT — компонентный билдер ниже
            # (единственный реализованный). Новый пресет = новая ветка ЗДЕСЬ
            # со СВОИМ деревом; тело COMPONENT не трогать (гоча: в файле
            # несколько `if ... == 'STAGE':` — правки сплайсом только с
            # якорем). Пейлоады (FBX / Mesh_*.usd в /obj) от пресета НЕ
            # зависят — строятся всегда, пресет меняет только /stage.
            if (context.scene.bridge.export_context == 'STAGE'
                    and context.scene.bridge.export_preset
                    not in ('COMPONENT', 'COMPONENT_DEMO', 'BAKED')):
                print("BRIDGE preset %s: не реализован — /stage не собран"
                      % context.scene.bridge.export_preset)

            # ── BAKED (0.7.0): запечённая анимация ──────────────────────
            # Свои кеш-пейлоады (bake/<label>.fbx|.abc) + своё дерево
            # компонент-билдера: cgeo с File-кешем вместо kinefx/usdimport.
            # Тело COMPONENT не трогаем (рецепт §1.7) — вся механика в
            # b2h_export.export_baked_payloads / build_baked_stage.
            if (context.scene.bridge.export_context == 'STAGE'
                    and context.scene.bridge.export_preset == 'BAKED'):
                _fmt = context.scene.bridge.baked_format
                _stage = hou.node('/stage')
                if _stage is None:
                    _stage = hou.node('/').createNode('stage', 'stage')
                _bbranches = b2h_export.collect_baked_branches(objects)
                _blog = []
                for _skipped in ('CURVE', 'CURVES', 'CAMERA', 'LIGHT',
                                 'EMPTY', 'EMPTY_IMAGE'):
                    if _skipped in objects:
                        _blog.append('NOTE: %s не входит в BAKED-кеш'
                                     % _skipped)
                _blog += b2h_export.export_baked_payloads(
                    _bbranches, folder_path, _fmt)
                _bhip = os.path.dirname(hou.hipFile.path())
                _blog += b2h_export.build_baked_stage(
                    hou, _stage, _bbranches, _fmt, _bhip)
                try:
                    _dbg = ['B2H STAGE(baked %s):' % _fmt]
                    _dbg += _blog
                    for _n in _stage.children():
                        try:
                            _dbg.append('%s (%s) errors=%s warnings=%s'
                                        % (_n.name(), _n.type().name(),
                                           _n.errors(), _n.warnings()))
                        except Exception:
                            pass
                    try:
                        _dbg.append('display=%s' % [
                            n.name() for n in _stage.children()
                            if n.isDisplayFlagSet()])
                    except BaseException:
                        pass
                    with open(os.path.join(os.path.expanduser('~'),
                                           'b2h_log.txt'), 'a') as _f:
                        _f.write('\n'.join(_dbg))
                except BaseException:
                    pass
                if network_editor:
                    network_editor.cd('/stage')

            # COMPONENT_DEMO (10.12) — то же дерево + ветка проигрывания
            # в хвосте (playback.build_demo_branch).
            if (context.scene.bridge.export_context == 'STAGE'
                    and context.scene.bridge.export_preset
                    in ('COMPONENT', 'COMPONENT_DEMO')):
                _obj_level = hou.node('/obj')
                if _obj_level is not None:
                    _new_geos = [n for n in _obj_level.children()
                                 if n.type().name() == 'geo' and n.name() not in _obj_before]
                    _stage = hou.node('/stage')
                    if _stage is None:
                        _stage = hou.node('/').createNode('stage', 'stage')
                    # ----------------------------------------------------------
                    # USD Component Builder (2026-11-08).
                    # Эталон — компонентный граф кроуда (см. DEV_MANUAL §1.6):
                    # per-персонаж: cgeo (File на пейлоад + PolyReduce 25% proxy)
                    # + editmaterialproperties-заглушка + componentmaterial
                    # (geo in0, materials in1) -> cgv -> componentoutput.
                    # Граф создаётся ОДИН раз; ре-экспорт перезаписывает
                    # пейлоад-файл, который читает File в cgeo — ноды не
                    # пересоздаются, проводка не ломается (фикс №3 legacy-эры
                    # здесь не нужен: уничтожать нечего).
                    # ----------------------------------------------------------
                    _hip_dir = os.path.dirname(hou.hipFile.path())

                    def _rel_to_hip(_fp):
                        if (not hou.hipFile.isNewFile()
                                and b2h_export.is_descendant(_hip_dir, _fp)):
                            return "$HIP/" + os.path.relpath(_fp, _hip_dir)
                        return _fp

                    def _latest_payload(_pat):
                        import glob as _glob
                        _c = _glob.glob(os.path.join(folder_path, _pat))
                        return max(_c, key=os.path.getmtime) if _c else None

                    # ветки: (label, payload) — label = имя персонажа без _rig
                    _branches = []
                    for _grp in objects.get('ARMATURE', []):
                        _arm = _grp['armature']
                        _nm = _arm.name
                        _label = b2h_export.safe_houdini_name(
                            _nm[:-4] if _nm.lower().endswith('_rig') else _nm)
                        if context.scene.bridge.new_version:
                            _payload = _latest_payload('%s.*.fbx' % _nm)
                        else:
                            _payload = os.path.join(
                                folder_path,
                                b2h_export.armature_payload_name(_arm))
                            # v0.8.7: мусор старых версий — в список; удаление
                            # в фазе B, ПОСЛЕ перевода cgeo на новый файл
                            import glob as _gl
                            _np = os.path.abspath(_payload)
                            for _old in (_gl.glob(os.path.join(
                                    folder_path, _nm + '_v*.fbx'))
                                    + _gl.glob(os.path.join(folder_path,
                                                            _nm + '.fbx'))):
                                _op = os.path.abspath(_old)
                                if _op != _np and _op not in \
                                        env.setdefault('stale_payloads', []):
                                    env['stale_payloads'].append(_op)
                        if _payload:
                            _branches.append((_label, _rel_to_hip(_payload)))
                    for _mesh in objects.get('MESH', []):
                        _label = b2h_export.safe_houdini_name(_mesh.name)
                        if context.scene.bridge.new_version:
                            _payload = _latest_payload('%s.*.usd' % _mesh.name)
                        else:
                            _uuid = int(b2h_export.b2h_uid(_mesh))
                            _payload = os.path.join(folder_path,
                                                    'Mesh_%d.usd' % _uuid)
                        if _payload:
                            _branches.append((_label, _rel_to_hip(_payload)))
                    # Порядок веток детерминирован — не зависит от порядка
                    # выделения: слева-направо в ряду cgeo и в вариантах
                    # всегда 01, 02, 03 (иначе порядок вариантов плавает)
                    _branches.sort(key=lambda _b: _b[0])
                    if objects.get('CURVE') or objects.get('CURVES'):
                        _log_lines = ['NOTE: curves are not wired into the '
                                      'component graph (component scheme '
                                      'covers ARMATURE/MESH branches)']
                    else:
                        _log_lines = []

                    def _stage_children():
                        return list(_stage.children())

                    # Наш граф = поддерево СВОЕГО cout (rootprim=/characters).
                    # Скоупинг обязателен (10.11.2026): в сцене может жить
                    # РУЧНОЕ дерево юзера с чужим cgv/componentgeometry-
                    # variants1 (напр. /crowds с 12 cgeo) — глобальный поиск
                    # подхватывал его и портил оба графа.
                    _our_cout = None
                    for _n in _stage_children():
                        if _n.type().name() != 'componentoutput':
                            continue
                        try:
                            if _n.parm('rootprim').eval() == '/characters':
                                _our_cout = _n
                                break
                        except Exception:
                            continue
                    _our_cgv = None
                    if _our_cout is not None:
                        # cgv ищем ЧЕРЕЗ ЦЕПЬ: cout <- cm <- cgv (схема A)
                        # или cout <- cgv (схема B). Прямой input(0) не
                        # годится: в схеме A там characters_cm, и поиск
                        # «только cgv» каждый ре-экспорт создавал ДУБЛЬ
                        # componentgeometryvariants2 (поймано 10.12 на
                        # втором прогоне демо — 9 нод вместо 8).
                        _hop = _our_cout.input(0)
                        for _ in range(3):
                            if _hop is None:
                                break
                            if _hop.type().name() == 'componentgeometryvariants':
                                _our_cgv = _hop
                                break
                            _hop = _hop.input(0)

                    def _our_cgeo_paths():
                        # cgeo только из нашего подграфа. Входы cgv бывают
                        # ДВУХ видов (канон PDF): cgeo напрямую (схема A,
                        # общий материал) или cm (схема B, свой материал на
                        # вариант). Обрабатываем оба — иначе при схеме A
                        # множество пустое и скоупинг не работает.
                        _paths = set()
                        if _our_cgv is not None:
                            for _i in _our_cgv.inputs():
                                if _i is None:
                                    continue
                                _tn = _i.type().name()
                                if _tn == 'componentgeometry':
                                    _paths.add(_i.path())      # схема A
                                elif _tn == 'componentmaterial':  # схема B
                                    _g = _i.input(0)
                                    if (_g is not None
                                            and _g.type().name()
                                            == 'componentgeometry'):
                                        _paths.add(_g.path())
                        return _paths

                    _our_cgeo_set = _our_cgeo_paths()

                    def _find_cgeo(_variant):
                        # 1) наш подграф; 2) adoption — любой cgeo по
                        # geovariantname (ручное дерево юзера, 10.11.2026)
                        def _scan(_only_ours):
                            for _n in _stage_children():
                                if _n.type().name() != 'componentgeometry':
                                    continue
                                if (_only_ours and _our_cgeo_set
                                        and _n.path() not in _our_cgeo_set):
                                    continue
                                try:
                                    if (_n.parm('geovariantname').eval()
                                            == _variant):
                                        return _n
                                except Exception:
                                    continue
                            return None
                        return ((_scan(True) if _our_cgeo_set else None)
                                or _scan(False))

                    def _cgv_consumers(_cgeo):
                        # cgv, куда cgeo входит ГЕО-вариантом (схема ручного
                        # дерева юзера: cgv принимает cgeo напрямую)
                        _res = []
                        try:
                            _cp = _cgeo.path()
                        except Exception:
                            return _res
                        for _n in _stage_children():
                            if _n.type().name() != 'componentgeometryvariants':
                                continue
                            try:
                                for _i in _n.inputs():
                                    if _i is not None and _i.path() == _cp:
                                        _res.append(_n)
                                        break
                            except Exception:
                                continue
                        return _res

                    # текстуры материалов per-ветка (для mtlx-шейдеров
                    # в b2h_materials): {label: [{'name': mat, 'files': {}}]}
                    _char_tex = {}

                    def _collect_mats(_meshes):
                        # делегировано в общий сбор (b2h_export, 10.11.2026):
                        # правила текстур (включая UDIM) живут в ОДНОМ месте
                        return b2h_export.collect_material_specs(_meshes)

                    for _grp in objects.get('ARMATURE', []):
                        _anm = _grp['armature'].name
                        _alabel = b2h_export.safe_houdini_name(
                            _anm[:-4] if _anm.lower().endswith('_rig')
                            else _anm)
                        _char_tex[_alabel] = _collect_mats(_grp['meshes'])
                    for _mesh in objects.get('MESH', []):
                        _char_tex[b2h_export.safe_houdini_name(
                            _mesh.name)] = _collect_mats([_mesh])

                    # раскладка (п.10/21 — аккуратные веера, юзер сам задаёт
                    # референс-раскладки): новые ветки — колонками ВЛЕВО от
                    # существующих нод, в рядах существующих веток:
                    #   cgeo в ряд cgeo (максимальный y среди componentgeometry),
                    #   cm на 2 юита ниже, библ. материалов — левее всех.
                    # layoutChildren НЕ зовём — ручную раскладку юзера
                    # не трогаем (п.36).
                    # (раскладка считается НИЖЕ по ЯКОРЮ — старые
                    # _min_x/_base_x удалены: они дрейфовали на каждом
                    # ре-экспорте, см. блок «ЯКОРЬ РАСКЛАДКИ»)

                    _cms = []  # cm-ноды ЭТОГО экспорта (добавляются в cgv)
                    _adopted_cgv = None  # cgv ручного дерева (geo-варианты)

                    # --- ЯКОРЬ РАСКЛАДКИ ---------------------------------
                    # Позиции cgeo выставляются ТОЛЬКО при создании, поэтому
                    # пересчёт _min_x по живым cgeo на каждом экспорте давал
                    # дрейф: pass1 (cgeo ещё нет) -> base_x=-7, pass2 (cgeo на
                    # -7..-21) -> base_x=-28, вся цепь уезжает влево и граф
                    # «расползается». Якорь фиксируется один раз и хранится в
                    # userData на cgv: раскладка стабильна на всех экспортах.
                    _anchor = None
                    _anchor_node = (_our_cgv if _our_cgv is not None else None)
                    if _anchor_node is not None:
                        try:
                            _raw = _anchor_node.userData('b2h_anchor')
                            if _raw:
                                _ax, _ay = [float(v) for v in _raw.split(',')]
                                _anchor = (_ax, _ay)
                        except Exception:
                            _anchor = None
                    if _anchor is None:
                        _xs = []
                        _ys = []
                        for _n in _stage.children():
                            if _n.type().name() != 'componentgeometry':
                                continue
                            try:
                                _p = _n.position()
                            except Exception:
                                continue
                            _xs.append(_p[0])
                            _ys.append(_p[1])
                        _anchor = ((min(_xs) if _xs else 0.0),
                                   (max(_ys) if _ys else 0.0))
                    _base_x, _top_y = _anchor
                    # СЕТКА ВЕРТИКАЛЬНОГО ДЕРЕВА (эталон юзера 10.12: цепь
                    # строго сверху вниз, ряд cgeo сверху, lib справа от
                    # цепи; все ноды нашего графа переставляются на КАЖДЫЙ
                    # экспорт — иначе старые позиции дают наложения).
                    #   y=top      cgeo_01  cgeo_02  cgeo_03
                    #   y=top-2.5        cgv        [lib]
                    #   y=top-5.0             cm
                    #   y=top-7.5            cout
                    #   y=top-10.0        exporter
                    _COL_DX = 3.5   # шаг ряда cgeo
                    _ROW_DY = 2.5   # шаг вертикальной цепи
                    _cx = _base_x + (max(1, len(_branches))
                                     - 1) * _COL_DX / 2.0
                    # ЯКОРЬ переживёт экспорт, только если он записан на
                    # ЖИВУЮ ноду. На первом проходе cgv ещё не создан —
                    # сохраняем позже, сразу после его создания (иначе
                    # второй проход пересчитывает якорь от уже сдвинутых
                    # cgeo и весь граф уезжает влево — поймано 10.12).
                    if _anchor_node is not None:
                        try:
                            _anchor_node.setUserData(
                                'b2h_anchor', '%r,%r' % (_base_x, _top_y))
                        except Exception:
                            pass
                    # --- решение о схеме материалов (канон PDF Solaris
                    # Market, Part Two). Если у ВСЕХ веток один и тот же
                    # набор материалов (типичный случай: один общий
                    # bomjvalera_mat на всех персонажей) — схема A:
                    #   cgeo×N → cgv → ОДНА materiallibrary → cm → cout
                    # (7 нод на 3 персонажа, стр.9 PDF «барабан»).
                    # Если материалы РАЗНЫЕ — схема B (стр.12 PDF «книги»):
                    #   cgeo → cm(свой) → cgv → cout
                    # Иначе два разных материала не уживаются в одном
                    # скоупе варианта.
                    _all_mat_names = set()
                    for _lb, _pl in _branches:
                        for _s0 in (_char_tex.get(_lb)
                                    or [{'name': _lb + '_mat'}]):
                            _all_mat_names.add(_s0['name'])
                    _shared_mat = len(_all_mat_names) <= 1
                    _log_lines.append('mat scheme: %s (%d уникальных)'
                                      % ('A/shared' if _shared_mat else 'B/per-branch',
                                         len(_all_mat_names)))
                    _branch_mats = []  # (label, cgeo, lib, bind_mat, specs)

                    # ── job-сборка каркаса (этап 1 миграции) ──────────────
                    # Feature-flag: каркас cgeo/cgv/cout собирает нода
                    # h2b::exporter::2.0 (action build) вместо этого блока.
                    # Внутренности cgeo (пейлоад, юниты, reduce) и материалы
                    # по-прежнему строит аддон ниже — нода только каркас.
                    # По умолчанию выключено; любая ошибка/не-ok = откат на
                    # старую сборку (логируется в b2h_log).
                    _job_st = None
                    if (env.get('use_job_build')
                            if 'use_job_build' in env
                            else getattr(context.scene.bridge,
                                         'use_job_build', False)):
                        # Нода обновляет и существующие cgeo (внутренности
                        # идемпотентны), поэтому передаём все ветки, а не
                        # только отсутствующие: сборка графа всё больше
                        # уезжает из аддона в ноду.
                        _targets = [lb for lb, _pl in _branches]
                        if _targets:
                            # Ноде передаём и пейлоад: она собирает внутренности
                            # cgeo (File/usdimport + юниты + reduce) сама.
                            _pay = {}
                            for _lb, _pl in _branches:
                                _abs = _pl
                                if _abs.startswith('$HIP'):
                                    _rel = _abs[5:].lstrip('/\\')
                                    _abs = os.path.join(_hip_dir, _rel)
                                _pay[_lb] = _abs
                            # Материалы: нода собирает схему A (общая library
                            # + cm) или B (своя library и cm на ветку) по
                            # именам веток; текстуры и mtlx докручивает аддон ниже.
                            _mats = []
                            _mats_by = {}
                            _seen = set()
                            for _lb, _pl in _branches:
                                _ln = []
                                for _sp in (_char_tex.get(_lb)
                                            or [{'name': _lb + '_mat'}]):
                                    _mn = _sp.get('name')
                                    if _mn and _mn not in _ln:
                                        _ln.append(_mn)
                                    if _mn and _mn not in _seen:
                                        _seen.add(_mn)
                                        _mats.append({'name': _mn})
                                _mats_by[_lb] = _ln
                            try:
                                _job_p = bridge_job.write_job(
                                    env.get('job_base') or _hip_dir, 'build',
                                    pointer=False,
                                    objects=[{'name': lb, 'sop': '',
                                              'payload': _pay.get(lb, ''),
                                              'mats': _mats_by.get(lb) or []}
                                             for lb in _targets],
                                    materials=_mats,
                                    options={'rootprim': '/characters'})
                                _job_st = bridge_job.run(connection, _job_p,
                                                         timeout=120.0)
                                if _job_st and _job_st.get('ok'):
                                    _log_lines.append(
                                        'job build: каркас нодой (%d)'
                                        % len(_targets))
                                else:
                                    _log_lines.append(
                                        'job build: откат на аддон %s'
                                        % ((_job_st or {}).get('errors'),))
                            except Exception as _je:
                                    _log_lines.append(
                                        'job build: откат на аддон (%s)' % _je)
                    # Нода собрала граф и внутренности cgeo (включая KineFX-
                    # цепь) — дублирующую сборку аддон пропускает.
                    _node_ok = bool(_job_st and _job_st.get('ok'))

                    for _label, _payload in _branches:
                        _mat = _label + '_mat'

                        # --- cgeo: reuse по geovariantname, иначе создать ---
                        _cgeo = _find_cgeo(_label)
                        _fresh_cgeo = _cgeo is None
                        if _cgeo is None:
                            _cgeo = _stage.createNode('componentgeometry',
                                                      _label)
                            for _pn, _pv in (('sourceinput', 0),
                                             ('geovariantname', _label),
                                             ('bindmaterials', 'nobind'),
                                             ('topologyhandling', 'animated'),
                                             ('authortimesamples', 'auto'),
                                             ('enforcemodelkind', 1),
                                             ('attribs', '* ^__* ^usd*')):
                                try:
                                    _cgeo.parm(_pn).set(_pv)
                                except Exception:
                                    pass
                        else:
                            # adoption: если cgeo входит в чужой cgeo-
                            # вариант (ручное дерево) — запомнить его cgv
                            for _cg in _cgv_consumers(_cgeo):
                                _adopted_cgv = _cg
                                break
                        # свежая ветка при adoption → новый geo-вариант
                        # в cgv ручного дерева (общий материал достанется
                        # автоматом: его cm биндит /ASSET/geo)
                        if _fresh_cgeo and _adopted_cgv is not None:
                            try:
                                _ni = len([i for i in _adopted_cgv.inputs()
                                           if i])
                                _adopted_cgv.setInput(_ni, _cgeo)
                                _log_lines.append(
                                    'branch %s: +вариант в %s'
                                    % (_label, _adopted_cgv.name()))
                            except Exception as _e:
                                _log_lines.append(
                                    'branch %s: не подключился к %s (%s)'
                                    % (_label, _adopted_cgv.name(), _e))
                        # compat (0.6.1): authortimesamples + topologyhandling
                        # — на КАЖДЫЙ экспорт (раньше ставились только при
                        # создании → старые cgeo не мигрировали).
                        #  * 'auto': тайм-сэмплы при сохранении; для статики
                        #    даёт тот же результат (0 сэмплов).
                        #  * 'animated': proxy/simproxy переконструируются
                        #    polyreduce на КАЖДОМ кадре → топология ПЛАВАЕТ
                        #    (счёт точек 4647…4666), а 'static' писал
                        #    faceVertexCounts одним дефолтом → индексы не
                        #    бились с points = битый proxy в ассете.
                        #  * УРОК 14.11.2026: 'static' означает «сварить
                        #    SOP ОДИН раз» — в стейдже один сэмпл точек,
                        #    персонаж заморожен в бинд-позе (проверено
                        #    live: render-прим points samples=1 на кадре
                        #    кука). Рычага «топология один раз, точки
                        #    едут» на cgeo НЕТ (menu: animated/static/none).
                        #    Всегда 'animated'.
                        try:
                            _cgeo.parm('authortimesamples').set('auto')
                            _cgeo.parm('topologyhandling').set('animated')
                        except Exception:
                            pass
                        # Внутренности cgeo (File/usdimport, юниты, reduce,
                        # выходы default/proxy/simproxy) и KineFX-цепь
                        # строит нода в action build — аддон их не дублирует.
                        if not _node_ok:
                            _log_lines.append(
                                'cgeo %s: нода не собрала внутренности '
                                '(см. job build)' % _label)
                        # --- материалы: ИНДИВИДУАЛЬНАЯ materiallibrary
                        # per-ветку (запрос юзера 2026-11-08: «ноду
                        # material library можно сделать индивидуальной для
                        # каждого компонента») + mtlx из текстур Blender
                        # (п.32: materiallibrary на cm in1 работает; пустая
                        # emp-заглушка без quick-material UI строк не даёт,
                        # шейдер не создаёт — материал должен существовать и
                        # рендериться сразу). Либа ветки = `b2h_mat_<label>`,
                        # справа от cgeo; удаление ветки уносит её материалы.
                        _specs = _char_tex.get(_label) or []
                        if not _specs:
                            _specs = [{'name': _mat, 'files': {}}]
                        # adoption: ищем общую библиотеку среди ВСЕХ
                        # материалов ветки; приоритет — та, что потребляется
                        # существующим cm (сигнал ручного дерева юзера).
                        # Слоты персонажей часто содержат легаси-материалы
                        # (woman06_mat и т.п.) — правило «по первому» махалось.
                        _adopt_lib = None
                        for _sp in _specs:
                            _cand = b2h_export.find_stage_lib(
                                _stage, _sp['name'])
                            if _cand is None:
                                continue
                            if b2h_export.find_cm_for_lib(
                                    _stage, _cand) is not None:
                                _adopt_lib = _cand
                                break
                            if _adopt_lib is None:
                                _adopt_lib = _cand
                        if _adopt_lib is not None:
                            _lib = _adopt_lib
                            # в чужую либу кладём ТОЛЬКО её материал;
                            # легаси-материалы ветки пропускаем с логом
                            _kept = [_sp for _sp in _specs
                                     if _sp['name'] == _adopt_lib.name()]
                            for _sp in _specs:
                                if _sp['name'] != _adopt_lib.name():
                                    _log_lines.append(
                                        'branch %s: материал %s не в '
                                        'дереве — пропущен'
                                        % (_label, _sp['name']))
                            _specs = _kept or _specs
                        else:
                            # Схема A: ОДНА общая библиотека на все ветки
                            # (канон PDF: в «барабане» одна materiallibrary,
                            # 7 нод на 3 персонажа вместо паутины). Схема B:
                            # своя библиотека на ветку (у книги свой материал).
                            _lib_name = ('b2h_mat_shared' if _shared_mat
                                         else 'b2h_mat_' + _label)
                            _lib = None
                            for _n in _stage_children():
                                if (_n.type().name() == 'materiallibrary'
                                        and _n.name() == _lib_name):
                                    _lib = _n
                                    break
                            if _lib is None:
                                _lib = _stage.createNode('materiallibrary',
                                                         _lib_name)
                                try:
                                    _lib.parm('matpathprefix').set(
                                        '/ASSET/mtl/')
                                except Exception:
                                    pass
                        _in_names = {'diffuseColor': 'base_color',
                                     'metallic': 'metalness',
                                     'roughness': 'specular_roughness',
                                     'normal': 'normal'}
                        for _spec in _specs:
                            _mn = _spec['name']
                            # ре-экспорт: пересоздаём ТОЛЬКО ноды этого
                            # материала (шейдер + карты + normalmap +
                            # автопревью — всё в неймспейсе '<mn>[_...]'),
                            # чужие материалы не трогаем (анти-«каша»).
                            # adoption: ПОВЕРХНОСТЬ чужого материала
                            # сохраняем (ручные твики юзера), освежаем
                            # только текстурные ноды <mn>_<slot>
                            _sf = None
                            if _adopt_lib is not None:
                                _sf = _lib.node(_mn)
                            for _ch in list(_lib.children()):
                                try:
                                    _cn = _ch.name()
                                except Exception:
                                    continue
                                if (_cn == _mn
                                        or _cn.startswith(_mn + '_')) \
                                        and _ch != _sf:
                                    _ch.destroy()
                            if _sf is None:
                                _sf = _lib.createNode(
                                    'mtlxstandard_surface', _mn)
                            for _key, _fp in _spec['files'].items():
                                if _key not in _in_names:
                                    continue
                                _tx = _lib.createNode(
                                    'mtlximage', '%s_%s' % (_mn, _key))
                                _tx.parm('file').set(_fp)
                                if _key == 'diffuseColor':
                                    pass  # color3 — базовый цвет
                                elif _key == 'normal':
                                    # классическая цепочка: image(vector3) →
                                    # mtlxnormalmap → surface.normal
                                    # (баг юзера 2026-11-08: color3 читал
                                    # нормаль как цвет; ND_normalmap_float
                                    # ждёт vector3 на входе 'in')
                                    try:
                                        _tx.parm('signature').set('vector3')
                                    except Exception:
                                        pass
                                    _nm2 = _lib.createNode(
                                        'mtlxnormalmap',
                                        '%s_%smap' % (_mn, _key))
                                    try:
                                        _nm2.setInput(
                                            _nm2.inputIndex('in'), _tx)
                                        _sf.setInput(
                                            _sf.inputIndex(
                                                _in_names[_key]), _nm2)
                                    except Exception:
                                        pass
                                    continue
                                else:
                                    # metallic/roughness — float-карты
                                    try:
                                        _tx.parm('signature').set('float')
                                    except Exception:
                                        pass
                                try:
                                    _sf.setInput(
                                        _sf.inputIndex(_in_names[_key]), _tx)
                                except Exception:
                                    pass
                            if not _spec['files']:
                                # нет текстур — видимый серый, строки для
                                # правки в Material editor появляются сразу
                                try:
                                    _sf.parmTuple('base_color').set(
                                        (0.5, 0.5, 0.5))
                                except Exception:
                                    pass
                        if _adopt_lib is None:
                            # ручная раскладка чужой либы неприкосновенна
                            try:
                                _lib.layoutChildren()
                            except Exception:
                                pass

                        # adoption: материал уже под общей cm (руками юзера)
                        # — чужую структуру не трогаем
                        _adopt_cm = (b2h_export.find_cm_for_lib(_stage, _lib)
                                     if _adopt_lib is not None else None)

                        # Схема A (общий материал): cm ещё не трогаем —
                        # ветка копит (cgeo, lib, bind_mat) в _branch_mats,
                        # один cm строится ПОСЛЕ цикла (канон PDF стр.9).
                        if _shared_mat and _adopt_cm is None:
                            _branch_mats.append((_label, _cgeo, _lib,
                                                 _specs[0]['name']))
                            _log_lines.append('branch %s: cgeo=%s payload=%s '
                                              '(shared-mat, cm после цикла)'
                                              % (_label, _cgeo.path(), _payload))
                            continue

                        if _adopt_cm is not None:
                            _log_lines.append(
                                'branch %s: adopted cm=%s lib=%s (общий '
                                'материал — cm не создаём)'
                                % (_label, _adopt_cm.name(), _lib.name()))
                            _log_lines.append('branch %s: cgeo=%s payload=%s'
                                              % (_label, _cgeo.path(),
                                                 _payload))
                            continue

                        # --- componentmaterial: geo in0, materials in1 ---
                        # путь материала в композе НЕ фиксирован: cm
                        # ре-руutит /materials библиотеки под rootprim, и
                        # фактическое место (/ASSET/materials или
                        # /ASSET/mtl) зависит от containerpath — биндинг на
                        # несуществующий прим = «нет текстур». Поэтому ниже
                        # matspecpath1 РЕЗОЛВИТСЯ по факту из cooked-стейга.
                        _bind_mat = _specs[0]['name']
                        _cm = None
                        for _n in _stage_children():
                            if _n.type().name() != 'componentmaterial':
                                continue
                            if _n.name() == _label + '_cm':
                                _cm = _n
                                break
                        if _cm is None:
                            _cm = _stage.createNode('componentmaterial',
                                                    _label + '_cm')
                        try:
                            # стартовая гипотеза пути; резолв ниже поправит
                            _cm.parm('matspecpath1').set(
                                '/ASSET/materials/%s' % _bind_mat)
                        except Exception:
                            pass
                        if not _cm.inputs():
                            try:
                                _cm.parm('variantset').set('mtl')
                                _cm.parm('nummaterials').set(1)
                                _cm.parm('primpattern1').set('/ASSET/geo')
                                _cm.parm('matspecpath1').set(
                                    '/ASSET/materials/%s' % _bind_mat)
                            except Exception:
                                pass
                        # проводку держим здоровой на каждый экспорт
                        _cm.setInput(0, _cgeo)
                        _cm.setInput(1, _lib)
                        # --- резолв РЕАЛЬНОГО пути материала из композа ---
                        # кукуем cm и ищем Material-прим по имени: биндинг
                        # на несуществующий прим = «нет текстур»
                        try:
                            _cm.cook(force=True)
                            _mst = _cm.stage()
                            _real = None
                            for _p in _mst.Traverse():
                                if (_p.GetTypeName() == 'Material'
                                        and _p.GetName() == _bind_mat):
                                    _real = str(_p.GetPath())
                                    break
                            if (_real
                                    and _cm.parm('matspecpath1').eval()
                                    != _real):
                                _cm.parm('matspecpath1').set(_real)
                                _cm.cook(force=True)
                                _log_lines.append('mat path resolved: %s'
                                                  % _real)
                        except Exception:
                            pass
                        _cms.append(_cm)
                        _log_lines.append('branch %s: cgeo=%s payload=%s'
                                          % (_label, _cgeo.path(), _payload))

                    # ------------------------------------------------------------------
                    # СБОРКА КАНОННОЙ ЦЕПИ (PDF Solaris Market, Part Two).
                    # Схема A (общий материал, дефолт XPORT):
                    #     cgeo×N → cgv → cm(1) → cout
                    #   cgv получает CGEO-выходы (не cm!) — стр.9 PDF:
                    #   «Add a Component Geometry Variants node after the
                    #   lid node». variantcount НЕ выставляем: нода сама
                    #   считает варианты по числу входов (проверено в
                    #   hython 21.0.792: count=1 молча отсекал варианты).
                    # Схема B (свой материал на вариант, стр.12 PDF):
                    #     cgeo → cm(свой) → cgv → cout
                    # Общее: cgv/ cout — НАШИ ноды (скоупинг), позиции
                    # выставляются НА КАЖДЫЙ экспорт (adoption их не трогает),
                    # биндинг ставится на СКОУП /characters/geo абсолютным
                    # путём материала из cooked-стейджа — относительный
                    # путь молча даёт пустой material:binding.
                    # ------------------------------------------------------------------
                    _source_heads = []   # что подаём в cgv (cgeo или cm)
                    _shared_lib = None   # библиотека для схемы A

                    if _shared_mat and _branch_mats:
                        # --- схема A: один cm на всё ---
                        _shared_lib = _branch_mats[0][2]
                        _bind_mat = _branch_mats[0][3]
                        _cm = None
                        for _n in _stage_children():
                            if (_n.type().name() == 'componentmaterial'
                                    and _n.name() == 'characters_cm'):
                                _cm = _n
                                break
                        if _cm is None:
                            _cm = _stage.createNode('componentmaterial',
                                                    'characters_cm')
                        # позиции — на КАЖДЫЙ экспорт
                        try:
                            _cm.parm('variantset').set('mtl')
                            _cm.parm('nummaterials').set(
                                len(set(b[3] for b in _branch_mats)))
                        except Exception:
                            pass
                        _source_heads = [b[1] for b in _branch_mats]
                        _cms = [_cm]
                        _log_lines.append('scheme A: %d cgeo -> cgv -> %s'
                                          % (len(_source_heads), _cm.path()))
                    elif _cms:
                        # --- схема B: в cgv идут cm-выходы (стр.12 PDF) ---
                        _source_heads = list(_cms)
                        _log_lines.append('scheme B: %d cm -> cgv'
                                          % len(_source_heads))

                    if _cms:
                        # --- cgv: участвует в ОБЕИХ схемах ---
                        _cgv = _our_cgv
                        if _cgv is None:
                            _cgv = _stage.createNode(
                                'componentgeometryvariants',
                                'componentgeometryvariants1')
                        # якорь — на живую ноду сразу (первый проход: cgv
                        # только что создан, выше сохранять было некуда)
                        try:
                            _cgv.setUserData('b2h_anchor',
                                             '%r,%r' % (_base_x, _top_y))
                        except Exception:
                            pass
                        try:
                            _cgv.parm('variantset').set('geo')
                            _cgv.parm('variantsource').set(0)
                            _cgv.parm('variantnamesrc').set(0)
                        except Exception:
                            pass
                        # входы — пересобираем на каждый экспорт, чтобы
                        # повторный запуск не оставлял мёртвых веток
                        try:
                            for _i in range(len(_cgv.inputs())):
                                _cgv.setInput(_i, None)
                        except Exception:
                            pass
                        _n_in = 0
                        for _head in _source_heads:
                            try:
                                _cgv.setInput(_n_in, _head)
                                _n_in += 1
                            except Exception:
                                pass
                        _log_lines.append('cgv: %d inputs (%s)'
                                          % (_n_in, _cgv.path()))

                        # имя первого варианта пригодится ниже: активный
                        # вариант выставляется на cout ПОСЛЕ его создания
                        _first_var = None
                        for _h in _source_heads:
                            try:
                                _gv = _h.parm('geovariantname')
                                _first_var = (_gv.eval() if _gv
                                              else _h.name())
                            except Exception:
                                _first_var = None
                            if _first_var:
                                break

                        # --- componentoutput ---
                        _cout = None
                        for _n in _stage_children():
                            if _n.type().name() != 'componentoutput':
                                continue
                            try:
                                if _n.parm('rootprim').eval() == '/characters':
                                    _cout = _n
                                    break
                            except Exception:
                                continue
                        if _cout is None:
                            _cout = _stage.createNode('componentoutput',
                                                      'characters')
                            # пармы — до makedirs (hip может быть в
                            # защищённой папке — см. §2.1 фикс №4/гочи)
                            _usd_dir = os.path.join(_hip_dir, 'usd',
                                                    'assets', 'characters')
                            _usd_path = os.path.join(_usd_dir,
                                                     'characters.usd')
                            try:
                                _cout.parm('rootprim').set('/characters')
                                _cout.parm('kind').set('component')
                                _cout.parm('setassetname').set(1)
                                _cout.parm('assetname').set('characters')
                                _cout.parm('setassetidentifier').set(1)
                                _cout.parm('assetidentifier').set(_usd_path)
                                _cout.parm('lopoutput').set(_usd_path)
                                _cout.parm('savestyle').set(
                                    'flattenimplicitlayers')
                                _cout.parm('localize').set(1)
                                _cout.parm('variantlayers').set(0)
                                _cout.parm('mode').set(0)
                                _cout.setDisplayFlag(True)
                            except Exception:
                                pass
                            try:
                                os.makedirs(_usd_dir, exist_ok=True)
                            except Exception as _e:
                                _log_lines.append(
                                    'WARN: не могу создать %s (%s) — hip в '
                                    'защищённой папке? сохраните hip в '
                                    'рабочее место' % (_usd_dir, _e))
                        # позиция — на КАЖДЫЙ экспорт, РЯДОМ с cgv, не в
                        # той же точке (баг «output и variants в одной
                        # точке»: раньше обе ноды писались в один (x,y))

                        # --- биндинг материала: канон = скоуп /ASSET/geo
                        # АБСОЛЮТНЫМ путём материала (проверено hython:
                        # относительный '/materials/x' даёт пустой
                        # material:binding; полный '/ASSET/materials/x'
                        # биндится на скоуп). Путь резолвим из cooked-стейджа
                        # cm — финальное место зависит от rootprim/cout.
                        # ВАЖНО: cm кукается ДО подключения cout — иначе
                        # мatspecpath резолвится в другой системе координат
                        # (/characters вместо /ASSET) и биндинг не встаёт.
                        if _shared_mat and _cms:
                            try:
                                _cm0 = _cms[0]
                                _cm0.setInput(0, _cgv)
                                _cm0.setInput(1, _shared_lib)
                                _cm0.cook(force=True)
                                _real = None
                                for _p in _cm0.stage().Traverse():
                                    if (_p.GetTypeName() == 'Material'
                                            and _p.GetName() == _bind_mat):
                                        _real = str(_p.GetPath())
                                        break
                                if _real:
                                    _cm0.parm('nummaterials').set(1)
                                    _cm0.parm('primpattern1').set('/ASSET/geo')
                                    _cm0.parm('matspecpath1').set(_real)
                                    _cm0.cook(force=True)
                                    _log_lines.append(
                                        'bind: /ASSET/geo -> %s' % _real)
                            except Exception as _e:
                                _log_lines.append('bind FAILED: %s' % _e)

                        # --- подключение cout: по СХЕМЕ ---------------
                        # A: cgeo -> cgv -> cm -> cout  (материал в цепи!)
                        # B: cgeo -> cm  -> cgv -> cout
                        # Подключаем ПОСЛЕ биндинга: cm уже скукан с
                        # абсолютным matspecpath, cout наследует готовый
                        # стейдж (проверено hython: stage()==file).
                        try:
                            _head = (_cms[0] if _shared_mat else _cgv)
                            _cout.setInput(0, _head)
                            _log_lines.append('cout<-%s (scheme %s)'
                                              % (_head.name(),
                                                 'A' if _shared_mat else 'B'))
                        except Exception:
                            pass

                        # --- активный вариант (PDF стр.9 «Set Default
                        # Variants»). Без этого вариант-сет объявлен, но
                        # стейдж открывается с ПОСЛЕДНИМ вариантом.
                        # ГОЧА (проверено в Houdini 21.0.792): выбор живёт
                        # на COMPONENTOUTPUT — setdefaultvariants(1) +
                        # variantdefaultgeo='<имя>'. Пармы cgv
                        # (setcurrentselection / variantname1) селекшн НЕ
                        # меняют: variantname1 — имя варианта, не выбор.
                        if _first_var:
                            try:
                                _cout.parm('setdefaultvariants').set(1)
                                _cout.parm('variantdefaultgeo').set(
                                    _first_var)
                                _log_lines.append('cout default variant: %s'
                                                  % _first_var)
                            except Exception as _e:
                                _log_lines.append(
                                    'default variant FAILED: %s' % _e)
                        _cout_for_lights = _cout

                        # ==================================================
                        # ЕДИНАЯ РАСКЛАДКА ДЕРЕВА — ВЕРТИКАЛЬНАЯ ЛОГИКА
                        # (эталон — скрин юзера 10.12: цепь строго сверху
                        # вниз по центру, ряд cgeo сверху, lib справа от
                        # цепи, провода сходятся симметрично). До этого
                        # позиции ставились точечно при создании ноды и
                        # накладывались при ре-экспорте.
                        #
                        #   y=top      cgeo_01  cgeo_02  cgeo_03
                        #   y=top-2.5        cgv        [lib]
                        #   y=top-5.0             cm
                        #   y=top-7.5            cout
                        #   y=top-10.0        exporter
                        # Все ноды НАШЕГО графа переставляются на КАЖДЫЙ
                        # экспорт — ни одна не остаётся на старом месте.
                        try:
                            # 1) cgeo: ряд слева-направо в порядке веток
                            #    (_01 слева — средний строго над cgv,
                            #    провода не перекрещиваются)
                            for _i, _bm in enumerate(_branch_mats):
                                _bm[1].setPosition(
                                    (_base_x + _i * _COL_DX, _top_y))
                            # 2) библиотека материалов — справа от цепи,
                            #    на строке cgv (связь с cm — диагональю)
                            if _shared_lib is not None:
                                _shared_lib.setPosition(
                                    (_cx + _COL_DX * 1.3,
                                     _top_y - _ROW_DY))
                            elif _branch_mats:
                                for _i, _bm in enumerate(_branch_mats):
                                    _bm[2].setPosition(
                                        (_cx + _COL_DX * 1.3,
                                         _top_y - _ROW_DY
                                         - _i * 1.2))
                            # 3) cgv и cm: схема A — cgv сверху, cm под ним
                            #    (вертикальный ствол); схема B — cm в ряд
                            #    под cgeo, cgv ниже ряда
                            if _shared_mat:
                                _cgv.setPosition(
                                    (_cx, _top_y - _ROW_DY))
                                for _cmn in _cms:
                                    _cmn.setPosition(
                                        (_cx, _top_y - _ROW_DY * 2))
                            else:
                                for _ci, _cmn in enumerate(_cms):
                                    _cmn.setPosition(
                                        (_base_x + _ci * _COL_DX,
                                         _top_y - _ROW_DY))
                                _cgv.setPosition(
                                    (_cx, _top_y - _ROW_DY * 2))
                            # 4) cout — ниже ствола (exporter допишет себя
                            #    ещё ниже в блоке автоподключения)
                            _cout.setPosition(
                                (_cx, _top_y - _ROW_DY * 3))
                            _log_lines.append(
                                'layout: vertical tree, cx=%.1f'
                                % _cx)
                        except Exception as _e:
                            _log_lines.append('layout FAILED: %s' % _e)
                    else:
                        _cout_for_lights = None

                    # drop addon-owned sopimports whose SOP is gone
                    # (stale imports of legacy scenes)
                    try:
                        for _n in list(_stage.children()):
                            if (_n.type().name() == 'sopimport'
                                    and _n.userData('b2h') == '1'):
                                try:
                                    _sp = _n.parm('soppath').eval()
                                except Exception:
                                    _sp = None
                                if not _sp or not hou.node(_sp):
                                    _n.destroy()
                    except Exception:
                        pass

                    # Camera: an /obj cam is invisible to Solaris, so
                    # when the export builds /stage the camera is ALSO
                    # mirrored as a camera LOP (parity with the lights).
                    if ('CAMERA' in objects and context.scene.bridge
                            .camera_type == 'OBJ'):
                        b2h_export.export_cameras(
                            hou, objects['CAMERA'], stage_mirror=True)

                    # Lights: mirror selected Blender lights as light::2.0
                    # LOPs in /stage (server-side via one connection.execute()).
                    if 'LIGHT' in objects:
                        b2h_export.export_lights_stage(
                            connection, objects['LIGHT'])
                    _light_lops = [_s for _s in _stage.children()
                                   if _s.type().name() == 'light::2.0'
                                   and _s.userData('b2h') == '1']
                    _cam_lops = [_s for _s in _stage.children()
                                 if _s.type().name() == 'camera'
                                 and _s.parm('b2hId') is not None]

                    # Свет/камеры — stage-уровень, вне компонента: если они
                    # есть в этом экспорте, собираем display-цепь
                    # merge(cout + light/cam LOPs).
                    if _light_lops or _cam_lops:
                        _tails = (([_cout_for_lights]
                                   if _cout_for_lights is not None else [])
                                  + _light_lops + _cam_lops)
                        if len(_tails) > 1:
                            _mg = _stage.node('b2h_stage_merge')
                            if not _mg:
                                _mg = _stage.createNode('merge',
                                                        'b2h_stage_merge')
                            # позиция — на КАЖДЫЙ экспорт (ряд ниже cout)
                            _mg.setPosition((_cx, _top_y - _ROW_DY * 4))
                            for _i, _ in enumerate(list(_mg.inputs())):
                                _mg.setInput(_i, None)
                            for _i, _t in enumerate(_tails):
                                _mg.setInput(_i, _t)
                            _mg.setDisplayFlag(True)

                    # ==================================================
                    # EXPORTER — обязательное условие XPORT (требование
                    # юзера 10.12: «нода экспортер должна создаваться по
                    # дефолту сразу»). Источник — merge при свете/камерах,
                    # иначе cout (финал канонной цепи cgv → cm → cout:
                    # на cgv варианты БЕЗ материалов, H→B потерял бы
                    # текстуры). Повторный экспорт переиспользует ноду;
                    # позиция — на КАЖДЫЙ экспорт, вправо от cout.
                    try:
                        _exp_tail = _stage.node('b2h_stage_merge')
                        if _exp_tail is not None and not [
                                _c for _conns in _exp_tail.inputConnectors()
                                for _c in _conns if _c.inputNode()]:
                            _exp_tail = None       # протухший merge
                        if _exp_tail is None and _cout_for_lights is not None:
                            _exp_tail = _cout_for_lights
                        if _exp_tail is not None:
                            _exp = None
                            for _n in _stage.children():
                                if _n.type().name() == 'h2b::exporter::2.0':
                                    _exp = _n
                                    break
                            if _exp is None:
                                _exp = _stage.createNode(
                                    'h2b::exporter::2.0', 'h2b_exporter1')
                            _exp.setInput(0, _exp_tail)
                            _p = _exp_tail.position()
                            # вертикальный ствол: exporter строго ПОД
                            # своим входом (cout или merge) — не сбоку
                            _exp.setPosition((_p[0], _p[1] - _ROW_DY))
                            _exp.setDisplayFlag(True)
                            _log_lines.append('exporter=%s <- %s'
                                              % (_exp.path(),
                                                 _exp_tail.path()))
                    except Exception as _e:
                        _log_lines.append('WARN: exporter auto-connect: %s'
                                          % _e)

                    # ==================================================
                    # ТАЙМЛАЙН ПО АКТИВНОЙ АНИМАЦИИ (запрос юзера 10.12:
                    # «30 кадров, а стоит 240»). Диапазон — env['anim_range']
                    # (реальные экшны экспортированных объектов, считается
                    # в фазе A). Статичный экспорт диапазона не даёт —
                    # таймлайн Houdini остаётся как был.
                    # Одно правило — три места, иначе расходятся:
                    #   1) playbackRange — ползунок;
                    #   2) frameRange    — границы ($F не ходит за клип);
                    #   3) f1/f2 Exporter — в HDA они literal 1–240
                    #      (создаются при дефолтном диапазоне Houdini);
                    #      без правки Start Export увез бы 240 кадров.
                    try:
                        _ar = env.get('anim_range')
                        if _ar and _ar[1] >= _ar[0]:
                            _fs, _fe = int(_ar[0]), int(_ar[1])
                            _log_lines += bridge_timeline.sync_playbar(
                                hou.playbar, _fs, _fe)
                            for _n in _stage.children():
                                if _n.type().name() != 'h2b::exporter::2.0':
                                    continue
                                try:
                                    if (_n.parm('f1').eval() != _fs
                                            or _n.parm('f2').eval() != _fe):
                                        _n.parm('f1').set(_fs)
                                        _n.parm('f2').set(_fe)
                                        _log_lines.append(
                                            'exporter range: %d-%d'
                                            % (_fs, _fe))
                                except Exception:
                                    pass
                    except Exception as _e:
                        _log_lines.append('WARN: timeline: %s' % _e)

                    # ==================================================
                    # COMPONENT DEMO (запрос юзера 10.12: «добавь в
                    # пресеты аддона как Component Demo, чтобы всё
                    # сработало автоматом»). Ветка проигрывания: все
                    # geo-варианты видимы разом + запечённый USD вместо
                    # живой цепи (см. playback.build_demo_branch).
                    if context.scene.bridge.export_preset == 'COMPONENT_DEMO':
                        _state = env.get('state')
                        if _state is not None:
                            _state['msg'] = 'Export: baking playback...'
                        try:
                            _nv = len(_branches)
                            if _our_cgv is not None:
                                _nv = len([_i for _i in _our_cgv.inputs()
                                           if _i is not None])
                            _log_lines += playback.build_demo_branch(
                                hou, _stage, folder_path,
                                env.get('anim_range'), _cout_for_lights,
                                _nv, _cx, _top_y, _ROW_DY,
                                connection=connection,
                                prim_pattern=context.scene.bridge
                                .playback_primpattern)
                        except Exception as _e:
                            _log_lines.append('WARN: playback: %s' % _e)
                    elif context.scene.bridge.export_preset == 'COMPONENT':
                        # возврат на Component: ветка проигрывания — мусор
                        try:
                            _gone = playback.remove_demo_branch(_stage)
                            if _gone:
                                _log_lines.append(
                                    'playback: ветка убрана (%d)'
                                    % len(_gone))
                        except Exception as _e:
                            _log_lines.append(
                                'WARN: playback cleanup: %s' % _e)

                    try:
                        _dbg = ['B2H STAGE(component): new_geos=%s'
                                % [g.name() for g in _new_geos]]
                        _dbg += _log_lines
                        for _n in _stage.children():
                            try:
                                _dbg.append('%s (%s) errors=%s warnings=%s'
                                            % (_n.name(), _n.type().name(),
                                               _n.errors(), _n.warnings()))
                            except Exception:
                                pass
                        try:
                            _dbg.append('display=%s' % [
                                n.name() for n in _stage.children()
                                if n.isDisplayFlagSet()])
                        except BaseException:
                            pass
                        with open(os.path.join(os.path.expanduser('~'),
                                               'b2h_log.txt'), 'a') as _f:
                            _f.write('\n'.join(_dbg))
                    except BaseException:
                        pass
                    if network_editor:
                        network_editor.cd('/stage')
            
            if _async:
                env['do_jump'] = context.scene.bridge.switch_to_houdini
            elif context.scene.bridge.switch_to_houdini:
                bridge_connection.jump_to_houdini()
            
            
        # v0.8.7/v0.9.0: чистка старых версий пейлоадов — cgeo уже
        # переведены на актуальные файлы. ПЕРЕНОС в _stale/ вместо
        # удаления: сохранённый hip может ссылаться на старый файл
        # (adoption в сессии не спасает после перезагрузки гипа с диска)
        for _stale in env.get('stale_payloads', []):
            try:
                if os.path.isfile(_stale):
                    _trash = os.path.join(os.path.dirname(_stale), '_stale')
                    os.makedirs(_trash, exist_ok=True)
                    _dst = os.path.join(_trash, os.path.basename(_stale))
                    if os.path.exists(_dst):
                        os.remove(_dst)
                    os.replace(_stale, _dst)
                    print('BRIDGE: stale payload ->', _dst)
            except OSError as _e:
                print('BRIDGE: stale cleanup failed', _stale, _e)

        if _async:
            # финализация (bpy: выделение, прогресс, прыжок в Houdini) —
            # на main thread в poll-таймере _spawn_phase_b
            return True


        if network_editor and context.scene.bridge.export_context != 'STAGE':
            network_editor.homeToSelection()
            selectedItems = hou.selectedItems()
            if len(selectedItems) == 1 and selectedItems[0].type().name() == 'geo':
                network_editor.cd(selectedItems[0].path())

                innerItems = hou.selectedItems()
                if innerItems:
                    network_editor.homeToSelection()
             
            
        context.scene.bridge.is_exporting = False
        self.progress(context, 1.0, "Finished")
        
        # Restore selected objects
        if len(selected_objects) > 0:
            for obj in selected_objects:
                obj.select_set(True)

            bpy.context.view_layer.objects.active = selected_objects[0]
        
        return True


class B2H_OT_export_asset_usd(Operator):
    """Saves the imported asset as a self-contained USD.

    Static: the componentoutput 'characters' writes the packed asset
    (savestyle flattenimplicitlayers, localize=1 textures). Animated (0.6.1): the component
    output cannot save a frame range, so a USD ROP cooks the same LOP
    over the Blender frame range and authors timeSamples.
    BAKED (0.7.0): packs the 'b2h_baked' componentoutput (rootprim=/baked)
    — always via the frame-range USD ROP (the cache is per-frame).
    """
    bl_idname = "b2h.export_asset_usd"
    bl_label = "Export Asset USD"

    @classmethod
    def poll(cls, context):
        return context.scene.bridge.houdini_connected

    @staticmethod
    def _localize(usd_path):
        """Copy referenced textures next to the file and rewrite
        asset paths to relative ./textures/<name>.
        Returns the number of localized textures, or -1 if the file
        is not ASCII USD (binary crate cannot be edited as text)."""
        import re
        import shutil
        with open(usd_path, 'rb') as f:
            head = f.read(16)
        if not head.startswith(b'#usda'):
            return -1
        base = os.path.dirname(usd_path)
        texdir = os.path.join(base, 'textures')
        with open(usd_path, 'r', encoding='utf-8') as f:
            text = f.read()
        pattern = re.compile(
            r'@([^@\n]+?\.(?:png|exr|jpg|jpeg|tif|tiff|rat))@',
            re.IGNORECASE)
        seen = {}
        count = 0

        def repl(m):
            nonlocal count
            src = m.group(1).replace('\\', '/')
            key = src.lower()
            if key in seen:
                return '@%s@' % seen[key]
            if '<UDIM>' in src:
                # UDIM (10.11.2026): копируем ВСЕ тайлы, имя сохраняем
                # с <UDIM>-токеном — Karma резолвит ./textures/<имя>.<UDIM>.*
                import glob as _gl
                tiles = sorted(_gl.glob(src.replace('<UDIM>', '*')))
                if not tiles:
                    return m.group(0)
                os.makedirs(texdir, exist_ok=True)
                for _t in tiles:
                    _dst = os.path.join(texdir, os.path.basename(_t))
                    try:
                        if (not os.path.exists(_dst)
                                or os.path.getsize(_dst)
                                != os.path.getsize(_t)):
                            shutil.copyfile(_t, _dst)
                    except Exception:
                        return m.group(0)
                rel = './textures/%s' % os.path.basename(src)
                seen[key] = rel
                count += len(tiles)
                return '@%s@' % rel
            if not os.path.isabs(src) and not os.path.exists(src):
                return m.group(0)
            os.makedirs(texdir, exist_ok=True)
            dst = os.path.join(texdir, os.path.basename(src))
            try:
                if os.path.exists(src) and (
                        not os.path.exists(dst)
                        or os.path.getsize(dst) != os.path.getsize(src)):
                    shutil.copyfile(src, dst)
            except Exception:
                return m.group(0)
            rel = './textures/%s' % os.path.basename(src)
            seen[key] = rel
            count += 1
            return '@%s@' % rel

            new_text = pattern.sub(repl, text)
            if new_text != text:
                with open(usd_path, 'w', encoding='utf-8') as f:
                    f.write(new_text)
            return count

    @staticmethod
    def _postpack(hython, target, want_usdc, want_usdz):
        """hython-сабпроцесс: thumbnail-fix + гард самодостаточности +
        опциональные форматы пакета (b2h_usd_layout.postpack, §8).
        Возвращает (ok, [части сообщения], [warnings])."""
        startupinfo = None
        if sys.platform == 'win32':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        addon_dir = os.path.dirname(os.path.abspath(__file__))
        script = ('import sys; sys.path.insert(0, r%r); '
                  'import b2h_usd_layout; '
                  'b2h_usd_layout.postpack(r%r, %r, %r)'
                  % (addon_dir, target, bool(want_usdc), bool(want_usdz)))
        parts = []
        warns = []
        ok = False
        try:
            proc = subprocess.run(
                [hython, '-c', script], timeout=1800,
                capture_output=True, text=True, startupinfo=startupinfo)
            for line in (proc.stdout or '').splitlines():
                if line.startswith('POSTPACK_OK'):
                    ok = line.split(None, 1)[1].strip() == '1'
                elif line.startswith('POSTPACK_UDIM'):
                    t = line.split()
                    if len(t) == 3 and int(t[1]):
                        parts.append('self-sufficient PASS (%d UDIM '
                                     'attrs, %d tiles)'
                                     % (int(t[1]), int(t[2])))
                    else:
                        parts.append('self-sufficient PASS (no external deps)')
                elif line.startswith('POSTPACK_PROBLEM'):
                    parts.append('SELF-SUFFICIENT FAIL: '
                                 + line.split(None, 1)[1])
                    ok = False
                elif line.startswith('POSTPACK_WARN'):
                    warns.append(line.split(None, 1)[1])
                elif line.startswith('POSTPACK_EXTRA'):
                    parts.append('packaged: '
                                 + os.path.basename(line.split(None, 1)[1]))
            if not ok and not any('FAIL' in p for p in parts):
                parts.append('self-sufficiency check did not run '
                             '(hython stderr: %s)'
                             % (proc.stderr or '')[-200:])
        except Exception as e:
            warns.append(f'postpack failed: {e}')
            ok = False
        return ok, parts, warns

    def execute(self, context):
        # v0.8.5: АСИНХРОННО — тяжёлое тело (hrpyc, ~2.25 мин на кроуде)
        # уходит в фоновый поток со СВОИМ соединением, UI Blender живой.
        # bpy в потоке трогать нельзя: настройки снимаются в snap на
        # main thread, статусы гонятся через plain-dict + поллер-таймер.
        bl = context.scene.bridge
        if bl.is_exporting:
            rep('WARNING', "Export already running")
            return 'CANCELLED'
        bl.is_exporting = True
        bl.export_message = "USD export: connecting..."
        snap = {
            'baked': bl.export_preset == 'BAKED',
            'anim': bool(bl.export_animation),
            'live_rig': bool(bl.export_live_rig),
            'frame_start': context.scene.frame_start,
            'frame_end': context.scene.frame_end,
            'binary': bool(bl.asset_binary),
            'usdz': bool(bl.asset_usdz),
            'stride': int(getattr(bl, 'usd_stride', 1) or 1),
            'hython_exepath': bl.houdini_exepath or '',
            'payload_dir': (os.path.join(os.path.dirname(
                bpy.data.filepath), 'geo', 'b2h')
                if bpy.data.filepath else ''),
        }
        state = {'msg': '', 'error': None, 'warn': [], 'done': False}
        import threading
        th = threading.Thread(target=B2H_OT_export_asset_usd._run_impl, args=(snap, state),
                              daemon=True)
        th.start()

        def poll():
            if not state['done']:
                if state['msg']:
                    bpy.context.scene.bridge.export_message = state['msg']
                return 0.5
            bpy.context.scene.bridge.is_exporting = False
            if state['error']:
                bpy.context.scene.bridge.export_message =                     "USD EXPORT FAILED: %s" % state['error']
                print("BRIDGE: USD export FAILED:", state['error'])
            else:
                bpy.context.scene.bridge.export_message =                     state.get('msg') or "USD EXPORT COMPLETE"
                for w in state['warn']:
                    print("BRIDGE [WARNING]:", w)
                print("BRIDGE: async USD export finished")
            return None

        if not bpy.app.timers.is_registered(poll):
            bpy.app.timers.register(poll, first_interval=0.5)
        return {'FINISHED'}

    @staticmethod
    def _run_impl(snap, state):
        try:
            B2H_OT_export_asset_usd._execute_impl(snap, state)
        except Exception as e:
            import traceback
            traceback.print_exc()
            state['error'] = traceback.format_exc()[-600:]
        finally:
            state['done'] = True

    @staticmethod
    def _execute_impl(snap, state):
        def rep(level, msg):
            print('BRIDGE [%s]:' % level, msg)
            if level == 'ERROR':
                state['error'] = msg
            elif level == 'WARNING':
                state['warn'].append(msg)

        connection = hou = None
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()
        except Exception:
            # Фоновый поток не может звать bpy.ops.bridge.reconnect()
            # (bpy вне main thread) — восстанавливаем sys.path сами:
            # python-папки от exe Houdini (как reconnect, 14.11.2026),
            # затем повторяем импорт.
            try:
                import glob as _gl
                _exe = snap.get('hython_exepath') or ''
                _base = os.path.dirname(os.path.dirname(_exe)) if _exe else ''
                if _base:
                    for _pat in (os.path.join(_base, 'houdini', 'python3.*libs'),
                                 os.path.join(_base, 'python3*',
                                              'lib', 'site-packages')):
                        for _d in _gl.glob(_pat):
                            if os.path.isdir(_d) and _d not in sys.path:
                                sys.path.append(_d)
                import hrpyc
                connection, hou = hrpyc.import_remote_module()
            except Exception as e:
                state['error'] = "Failed to connect to Houdini: %s" % e
                return 'CANCELLED'
        try:
            stage = hou.node('/stage')
            # Component Builder path (2026-11-08): the componentoutput IS the
            # button — it writes the packed asset (savestyle
            # flattenimplicitlayers, localize=1 textures). Prefer it over the
            # legacy usd_export ROP.
            # BAKED (0.7.0, §1.7 п.4): свой cout (rootprim=/baked), упаковка
            # ВСЕГДА через ROP USD с диапазоном — кеш покадровый по определению
            _baked = snap['baked']
            _rootprim = '/baked' if _baked else '/characters'
            cout = None
            if stage:
                for n in stage.children():
                    if n.type().name() != 'componentoutput':
                        continue
                    try:
                        if n.parm('rootprim').eval() == _rootprim:
                            cout = n
                            break
                    except Exception:
                        continue
                if cout is None:
                    # фолбэк на ЧУЖОЕ дерево юзера (rootprim не наш,
                    # напр. /crowds — дерево 10.11.2026): берём
                    # componentoutput под дисплей-флагом, иначе одиночный
                    _couts = [n for n in stage.children()
                              if n.type().name() == 'componentoutput']
                    for n in _couts:
                        try:
                            if n.isDisplayFlagSet():
                                cout = n
                                break
                        except Exception:
                            continue
                    if cout is None and len(_couts) == 1:
                        cout = _couts[0]
            if cout is not None:
                target = cout.parm('lopoutput').eval()
                outdir = os.path.dirname(target)
                try:
                    os.makedirs(outdir, exist_ok=True)
                except OSError as e:
                    rep('ERROR',
                                f"Не могу записать {outdir}: {e}. "
                                f"Похоже, hip лежит в защищённой папке "
                                f"(Program Files?) — сохраните hip в "
                                f"рабочее место и повторите")
                    return 'CANCELLED'
                import time
                # v0.8.4: тайминги фаз (диагностика «тяжёлого прогона»,
                # 14.11.2026) — в ~/b2h_log.txt как у обычного экспорта
                _t0_all = time.time()
                _phases = []

                def _mark(name):
                    _phases.append((name, time.time() - _t0_all))

                def _dump_timings():
                    try:
                        with open(os.path.join(os.path.expanduser('~'),
                                               'b2h_log.txt'), 'a',
                                  encoding='utf-8') as _tf:
                            _prev = 0.0
                            for _pn, _pt in _phases:
                                _tf.write(
                                    'USD export timing: %-26s %8.1fs '
                                    '(+%0.1fs)\n'
                                    % (_pn, _pt, _pt - _prev))
                                _prev = _pt
                            _tf.write('USD export timing: %-26s %8.1fs\n'
                                      % ('TOTAL', time.time() - _t0_all))
                    except Exception:
                        pass
                # compat (0.6.1): упаковка анимации. componentoutput
                # диапазона кадров не умеет — пишет ОДИН кадр, ассет
                # приезжал статичным. При включённой анимации (и
                # выключенном Rest Pose Rig) пакует ROP USD: он играет
                # глобальный диапазон ($FSTART/$FEND = playbar, его
                # синхронизирует set_frame_range) и пишет тайм-сэмплы
                # (проверено 2026-11-09: 26 сэмплов против 0). Статика —
                # как раньше, через cout.
                _anim = bool(_baked or (snap['anim'] and not snap['live_rig']))
                _before = None
                try:
                    _before = os.path.getmtime(target)
                except OSError:
                    _before = None
                _writer = cout
                # v0.9.7: инкрементальный geo.usdc. Если пейлоады, диапазон
                # и stride не менялись с прошлой сборки, тяжёлый слой не
                # пересобираем — переиспользуем существующий geo.usdc.
                _asset_dir = os.path.dirname(target)
                _geo_layer = os.path.join(_asset_dir, 'geo.usdc')
                _stamp_file = os.path.join(_asset_dir, 'geo.usdc.stamp')
                _skip_names = {'geo.usdc', 'mtl.usdc', 'payload.usdc',
                               'payload.usda', 'crowds.usd', 'crowds.usda',
                               'crowds.usdc'}
                _payload_files = []
                _stamp_dir = snap.get('payload_dir') or _asset_dir
                try:
                    for _root, _, _files in os.walk(_stamp_dir):
                        for _fn in _files:
                            if _fn.lower() in _skip_names:
                                continue
                            if _fn.lower().endswith(('.fbx', '.usd', '.usdc')):
                                _payload_files.append(os.path.join(_root, _fn))
                except Exception:
                    pass
                _stamp_salt = '%d-%d-%s' % (
                    snap['frame_start'], snap['frame_end'],
                    snap.get('stride') or 1)
                _stamp = bridge_payloads.stamp_for(_payload_files, _stamp_salt)
                _skip_write = False
                try:
                    if (os.path.isfile(_stamp_file)
                            and os.path.isfile(_geo_layer)):
                        _old_stamp = open(_stamp_file,
                                          encoding='utf-8').read().strip()
                        _skip_write = (_old_stamp == _stamp)
                except Exception:
                    _skip_write = False
                # скип валиден только если готовый корень ассета на месте
                _root_base = os.path.splitext(target)[0]
                _root_exists = any(os.path.isfile(_p) for _p in (
                    target, _root_base + '.usda', _root_base + '.usdc'))
                if _skip_write and not _root_exists:
                    _skip_write = False
                if _skip_write:
                    state['msg'] = ('USD export: unchanged — reuse %s'
                                    % os.path.basename(_root_base))
                    print('BRIDGE: geo.usdc reused (stamp match)')
                    return
                # filename ОБЯЗАН быть basename(lopoutput) в ОБОИХ ветках:
                # внутренние сплит-пути cout считаются strreplace(lopoutput,
                # filename, geolayer) — рассинхрон = все слои метят в корень
                # = fan-out _duplicateN (12.11.2026).
                try:
                    cout.parm('filename').set(os.path.basename(target))
                except Exception:
                    pass
                if _anim:
                    # Анимированный продукт = СТУДИЙНАЯ СТРУКТУРА
                    # (crowds.usda + geo.usdc с тайм-сэмплами + mtl/payload),
                    # а не один crate: гоняем ВНУТРЕННИЙ rop cout по
                    # диапазону — он пишет сплит покадрово (кроуд,
                    # 12.11.2026). Внешний /out ROP не подходит: flattenstage
                    # давал один flat-crate без сплита, зеркальный
                    # savestyle — fan-out _duplicateN.
                    _irop = None
                    for _n in cout.children():
                        if _n.type().name() == 'usd_rop':
                            _irop = _n
                            break
                    if _irop is None:
                        rep('ERROR',
                                    "internal usd_rop not found in cout")
                        return 'CANCELLED'
                    try:
                        # cout — locked HDA: без разлочки внутренние пармы
                        # не редактируются
                        cout.allowEditingOfContents(True)
                        _irop.parm('trange').set(1)  # normal = $FSTART..$FEND
                        # f1/f2 — выражения $FSTART/$FEND: их локальный
                        # set() не берётся (set(2) → eval остался $FSTART),
                        # переставляем явно на всякий случай
                        try:
                            _irop.parm('f1').setExpression('$FSTART')
                            _irop.parm('f2').setExpression('$FEND')
                        except Exception:
                            pass
                        # глобальный диапазон = диапазон Blender на время
                        # сохранения (set_frame_range может быть выключен)
                        _saved_range = hou.playbar.playbackRange()
                        try:
                            state['msg'] = (
                                "USD export: writing frames %d–%d "
                                "(geo.usdc, ~2 min)..."
                                % (snap['frame_start'], snap['frame_end']))
                            hou.playbar.setFrameRange(
                                snap['frame_start'],
                                snap['frame_end'])
                            if not _skip_write:
                                _irop.parm('execute').pressButton()
                                _mark('irop pressed (async)')
                            else:
                                _mark('geo.usdc reused (stamp match)')
                        finally:
                            hou.playbar.setFrameRange(_saved_range[0],
                                                      _saved_range[1])
                        _writer = cout
                    except Exception as e:
                        rep('ERROR',
                                    f"Animated USD save failed: {e}")
                        return 'CANCELLED'
                else:
                    # Статика: жмём cout сами. Раньше «кнопкой» считался
                    # сам componentoutput в Houdini UI — оператор молча
                    # выжидал 120 с и падал «USD was not written», если
                    # юзер не нажал Save (раскрыто 12.11.2026 на кроуде).
                    if _skip_write:
                        state['msg'] = "USD export: unchanged — reuse geo.usdc"
                        _mark('geo.usdc reused (stamp match)')
                    else:
                        state['msg'] = "USD export: writing asset..."
                        cout.parm('execute').pressButton()
                        _mark('cout pressed (async)')
                # mtime-пейл: файл мог уже существовать от прошлой
                # упаковки — ждём именно ОБНОВЛЕНИЯ, иначе старый файл
                # дал бы ложный успех
                ok = bool(_skip_write)
                t0 = time.time()
                while not ok and time.time() - t0 < 120.0:
                    try:
                        m = os.path.getmtime(target)
                    except OSError:
                        m = None
                    if m is not None and (_before is None or m > _before):
                        ok = True
                        break
                    time.sleep(0.5)
                _mark('write done (mtime poll)')
                if not ok:
                    _dump_timings()
                    rep('ERROR',
                                f"USD was not written: {target}. "
                                f"Errors: {_writer.errors()}")
                    return 'CANCELLED'
                if not _skip_write:
                    try:
                        with open(_stamp_file, 'w',
                                  encoding='utf-8') as _sf:
                            _sf.write(_stamp)
                    except OSError:
                        pass
                # докат: hrpyc-press не блокирует — cout дописывает корень
                # последним и через ~минуту мог перезаписать уже
                # промоутированный файл («сторонний» crowds.usd, 12.11.2026).
                # Ждём 10 с тишины по mtime (окно 60 с), потом приводим
                # layout.
                _last_m = os.path.getmtime(target)
                _idle = 0.0
                _settle_t0 = time.time()
                while time.time() - _settle_t0 < 60.0:
                    time.sleep(2.0)
                    try:
                        m = os.path.getmtime(target)
                    except OSError:
                        continue
                    if m != _last_m:
                        _last_m = m
                    else:
                        _idle += 2.0
                        if _idle >= 10.0:
                            break
                _mark('settle')

                # v0.9.0: stride тайм-сэмплов (галка 'Sample every N
                # frames', default 1 = каждый кадр). Прореживание geo.usdc
                # ПОСЛЕ записи: pxr доступен только в hython — subprocess
                # (тот же паттерн, что у layout-фикса). Промоция корня
                # ниже не затрагивает geo.usdc — порядок не важен.
                _stride = int(snap.get('stride') or 1)
                if _anim and _stride > 1:
                    _geo_path = os.path.join(os.path.dirname(target),
                                             'geo.usdc')
                    _hython_dir = os.path.dirname(
                        snap.get('hython_exepath') or '')
                    _hython = os.path.join(
                        _hython_dir,
                        'hython.exe' if sys.platform == 'win32'
                        else 'hython') if _hython_dir else None
                    if not os.path.isfile(_geo_path):
                        rep('WARNING',
                            'stride: geo.usdc not found at %s' % _geo_path)
                    elif not _hython:
                        rep('WARNING', 'stride: hython path unknown — skip')
                    else:
                        _startupinfo = None
                        if sys.platform == 'win32':
                            _startupinfo = subprocess.STARTUPINFO()
                            _startupinfo.dwFlags |= \
                                subprocess.STARTF_USESHOWWINDOW
                        _addon_dir = os.path.dirname(
                            os.path.abspath(__file__))
                        try:
                            _proc = subprocess.run(
                                [_hython, '-c',
                                 'import sys; '
                                 'sys.path.insert(0, r%r); '
                                 'import b2h_usd_layout; '
                                 'n, w = b2h_usd_layout.decimate_usd('
                                 'r%r, %d, %d); '
                                 'print("DECIMATE_REMOVED", n); '
                                 '[print("DECIMATE_WARN", x) for x in w]'
                                 % (_addon_dir, _geo_path,
                                    snap['frame_start'], _stride)],
                                timeout=900, capture_output=True,
                                text=True, startupinfo=_startupinfo)
                            for _line in (_proc.stdout or '').splitlines():
                                if _line.startswith('DECIMATE_REMOVED'):
                                    print('BRIDGE:', _line)
                                elif _line.startswith('DECIMATE_WARN'):
                                    rep('WARNING',
                                        _line.split(None, 1)[1])
                            if _proc.returncode != 0 or _proc.stderr:
                                rep('WARNING',
                                    'stride decimate stderr: '
                                    + (_proc.stderr or '')[-400:])
                            _mark('decimate (stride=%d)' % _stride)
                        except Exception as _e:
                            rep('WARNING',
                                'stride decimate failed: %s' % _e)
                # Студийный контракт (фидбэк 12.11.2026): результат пакета
                # приводится к layout'у  <asset>.usda + payload/geo/mtl.usdc
                # + textures/ — В ОБОИХ ветках (статика и анимация:
                # анимационный корень от внутреннего rop тоже текстовый
                # .usd с payload-аркой). Быстрый путь — ASCII-корень чистого
                # сплита (переименование). Всё остальное (crate, fan-out
                # _duplicateN от H21, чистые geo/mtl без payload) — через
                # hython-постпроцессор b2h_usd_layout (Sdf-хирургия слоёв).
                from . import b2h_usda
                target, _warn = b2h_usda.promote_root_to_usda(target)
                _mark('promote usda')
                _hython_dir = os.path.dirname(
                    snap['hython_exepath'])
                _hython = os.path.join(
                    _hython_dir,
                    'hython.exe' if sys.platform == 'win32'
                    else 'hython') if _hython_dir else None
                if _warn is not None:
                    if not _hython:
                        rep('WARNING',
                                    f"Root stayed .usd: {_warn}; "
                                    f"hython path unknown")
                    else:
                        _startupinfo = None
                        if sys.platform == 'win32':
                            _startupinfo = subprocess.STARTUPINFO()
                            _startupinfo.dwFlags |= \
                                subprocess.STARTF_USESHOWWINDOW
                        _addon_dir = os.path.dirname(
                            os.path.abspath(__file__))
                        try:
                            _proc = subprocess.run(
                                [_hython, '-c',
                                 'import sys; '
                                 'sys.path.insert(0, r%r); '
                                 'import b2h_usd_layout; '
                                 'new, warns = b2h_usd_layout.fix(r%r); '
                                 'print("LAYOUT_RESULT", new); '
                                 '[print("LAYOUT_WARN", w) '
                                 'for w in warns]'
                                 % (_addon_dir, target)],
                                timeout=600, capture_output=True,
                                text=True, startupinfo=_startupinfo)
                            for _line in (_proc.stdout or '')\
                                    .splitlines():
                                if _line.startswith('LAYOUT_RESULT'):
                                    _new = _line.split(None, 1)[1]\
                                        .strip()
                                    if os.path.exists(_new):
                                        target = _new
                                elif _line.startswith('LAYOUT_WARN'):
                                    rep('WARNING',
                                        'Layout: '
                                        + _line.split(None, 1)[1])
                        except Exception as _e:
                            rep('WARNING',
                                        f"Layout fix failed: {_e} "
                                        f"— root left as is")
                _mark('layout')
                # Самодостаточность и форматы пакета (§8, 15.11.2026):
                # thumbnail-fix + гард внешних зависимостей/UDIM-тайлов —
                # всегда; flat .usdc (рабочий формат usdc+textures/) и
                # транспортный .usdz — по галкам. Усмиряющий гард: flatten
                # печёт ТОЛЬКО активный geo-вариант (проверено на кроуде
                # 15.11 — 12 вариантов умирали молча), postpack скипает.
                _pack_parts = []
                _pack_warns = []
                if os.path.splitext(target)[1].lower() == '.usda' \
                        and _hython:
                    _, _parts, _pack_warns = B2H_OT_export_asset_usd._postpack(
                        _hython, target, snap['binary'], snap['usdz'])
                    _pack_parts = _parts
                    for _w in _pack_warns:
                        rep('WARNING', 'Pack: ' + _w)
                _mark('postpack')
                _dump_timings()
                state['msg'] = "USD EXPORT COMPLETE"
                msg = (f"Asset saved: {target} "
                       f"({'animated range' if _anim else 'component output'})")
                if _pack_parts:
                    msg += " — " + "; ".join(_pack_parts)
                rep('INFO', msg)
                print("BRIDGE:", msg)
                return 'FINISHED'
            rop = stage.node('usd_export') if stage else None
            if rop is None:
                rep('ERROR',
                            "no componentoutput %s and no "
                            "usd_export node — export objects first"
                            % _rootprim)
                return 'CANCELLED'
            # force ASCII .usda: old nodes may still point to a binary
            # asset.usd (crate), which cannot be texture-localized
            target = rop.parm('lopoutput').eval()
            root, ext = os.path.splitext(target)
            if ext.lower() != '.usda':
                target = root + '.usda'
                rop.parm('lopoutput').set(target)
            outdir = os.path.dirname(target)
            os.makedirs(outdir, exist_ok=True)
            rop.parm('execute').pressButton()
            import time
            ok = os.path.exists(target)
            t0 = time.time()
            while not ok and time.time() - t0 < 5.0:
                time.sleep(0.25)
                ok = os.path.exists(target)
            if not ok:
                rep('ERROR',
                            f"USD was not written: {target}. "
                            f"ROP errors: {rop.errors()}")
                return 'CANCELLED'
            count = self._localize(target)
            if count < 0:
                rep('WARNING',
                            f"Asset saved: {target} — but it is binary "
                            f"(crate), textures were NOT localized. "
                            f"Press the button again after re-export.")
                return 'FINISHED'
            msg = (f"Asset saved: {target} "
                   f"({count} textures localized)")
            # compat (0.5.4): статус маршрута для панели
            state['msg'] = "USD EXPORT COMPLETE"
            # optional binary crate twin (Sdf-level: keeps the relative
            # ./textures/ paths authored in the localized .usda)
            if snap['binary']:
                usd_bin = os.path.splitext(target)[0] + '.usd'
                hython_dir = os.path.dirname(
                    snap['hython_exepath'])
                hython = os.path.join(
                    hython_dir,
                    'hython.exe' if sys.platform == 'win32' else 'hython')
                startupinfo = None
                if sys.platform == 'win32':
                    startupinfo = subprocess.STARTUPINFO()
                    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                try:
                    subprocess.run(
                        [hython, '-c',
                         'from pxr import Sdf; '
                         'Sdf.Layer.FindOrOpen(%r).Export(%r)'
                         % (target, usd_bin)],
                        timeout=180, check=True,
                        startupinfo=startupinfo)
                    msg += f" + binary: {usd_bin}"
                except Exception as e:
                    rep('WARNING',
                                f"Binary conversion failed: {e}")
            rep('INFO', msg)
            print("BRIDGE:", msg)
            return 'FINISHED'
        finally:
            if connection:
                del connection
            if hou:
                del hou


class B2H_OT_export_baked_files(Operator):
    """Write baked animation files (FBX / Alembic) for the selection.

    Payload-only export (0.7.0, ALTERNATIVE-кнопки по аналогии с
    Export Asset USD): НЕ требует Houdini — пишет те же файлы, что
    пресет BAKED скармливает /stage: <blend>/geo/b2h/bake/<label>.<ext>
    (без blend-файла — ~/Desktop/geo/b2h/bake/). Ветки — как в BAKED:
    ARMATURE-группа = один файл (arm + skinned-меши), MESH — по объекту.
    """
    bl_idname = "b2h.export_baked_files"
    bl_label = "Export Baked Files"

    format: bpy.props.EnumProperty(
        name="Format",
        items=[
            ('FBX', "FBX",
             "Скелет с запечёнными ключами; деформ-анимация не-скелетных "
             "мешей не переносится (для неё — Alembic)"),
            ('ALEMBIC', "Alembic",
             "Кеш геометрии по кадрам: скин, модификаторы и трансформы "
             "запечены в точки"),
        ],
        default='ALEMBIC',
    )

    @classmethod
    def poll(cls, context):
        return (context.mode == 'OBJECT'
                and bool(context.selected_objects))

    def execute(self, context):
        selected = list(context.selected_objects)
        objects = b2h_export.get_objects_by_type(selected)
        branches = b2h_export.collect_baked_branches(objects)
        if not branches:
            self.report({'WARNING'},
                        "Нечего запекать: выберите меши или риги с мешами")
            return {'CANCELLED'}
        blend_path = bpy.data.filepath
        if blend_path:
            folder_path = os.path.join(os.path.dirname(blend_path),
                                       "geo", "b2h")
        else:
            folder_path = os.path.join(os.path.expanduser("~"), "Desktop",
                                       "geo", "b2h")
        context.scene.bridge.is_exporting = True
        try:
            log = b2h_export.export_baked_payloads(branches, folder_path,
                                                   self.format)
        finally:
            context.scene.bridge.is_exporting = False
        for line in log:
            print(line)
        ok = sum(1 for br in branches if br.get('payload'))
        bake_dir = os.path.join(folder_path, 'bake').replace('\\', '/')
        msg = "Baked %s: %d/%d → %s" % (self.format, ok, len(branches),
                                        bake_dir)
        self.report({'INFO'} if ok else {'WARNING'}, msg)
        print("BRIDGE:", msg)
        # восстановить выделение (export_baked_payloads его переставляет)
        try:
            bpy.ops.object.select_all(action='DESELECT')
            for ob in selected:
                ob.select_set(True)
            context.view_layer.objects.active = selected[0]
        except Exception:
            pass
        return {'FINISHED'} if ok else {'CANCELLED'}


class BRIDGE_OT_install(Operator):
    """Installs all Houdini-side bridge files into the newest
    Documents/houdiniXX.X prefs: hrpyc auto-start (456.py), fail-soft
    texture localization (husdplugins) and the H2B Exporter HDA (otls)"""
    bl_idname = "bridge.install"
    bl_label = "Install Houdini bridge"

    @classmethod
    def poll(cls, context):
        return True

    @staticmethod
    def _prefs_dirs(context):
        import glob
        docs = os.path.join(os.path.expanduser('~'), 'Documents')
        ver = context.scene.bridge.houdini_version  # e.g. '20.5'
        dirs = []
        if ver:
            pref = os.path.join(docs, 'houdini%s' % ver)
            if os.path.isdir(pref):
                dirs.append(pref)
        cands = sorted(
            glob.glob(os.path.join(docs, 'houdini[0-9]*.[0-9]*')),
            key=os.path.getmtime, reverse=True)
        for c in cands:
            if c not in dirs:
                dirs.append(c)
        return dirs

    def _install_456(self, target_dir):
        scripts = os.path.join(target_dir, 'scripts')
        os.makedirs(scripts, exist_ok=True)
        p456 = os.path.join(scripts, '456.py')
        snippet = (
            "\n# BRIDGE HRPC: auto-start hrpyc for the bridge\n"
            "import socket as _socket\n"
            "_s = _socket.socket()\n"
            "_busy = _s.connect_ex((\"127.0.0.1\", 18811)) == 0\n"
            "_s.close()\n"
            "if not _busy:\n"
            "    try:\n"
            "        import hrpyc\n"
            "        hrpyc.start_server()\n"
            "    except Exception as e:\n"
            "        print('hrpyc autostart failed:', e)\n")
        existing = ''
        if os.path.exists(p456):
            with open(p456, 'r', encoding='utf-8') as f:
                existing = f.read()
        if 'BRIDGE HRPC' in existing:
            return '456.py: already installed'
        with open(p456, 'a', encoding='utf-8') as f:
            f.write(snippet)
        return '456.py: ok'

    def _install_data_file(self, target_dir, bundled, rel_dst, label):
        """Copy a file bundled in the addon (houdini_bridge/hda_data/)
        into the Houdini prefs. Always overwrites — bundled copy is
        authoritative and refreshes on addon upgrade."""
        src = os.path.join(os.path.dirname(__file__), 'hda_data', bundled)
        if not os.path.isfile(src):
            return '%s: bundled file missing (%s)' % (label, bundled)
        dst = os.path.join(target_dir, rel_dst.replace('/', os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        return '%s: ok -> %s' % (label, dst)

    def execute(self, context):
        dirs = self._prefs_dirs(context)
        if not dirs:
            self.report({'ERROR'},
                        "Houdini prefs folder not found in Documents")
            return {'CANCELLED'}
        target_dir = dirs[0]
        done, errors = [], []
        # 1) 456.py — идемпотентно (маркер BRIDGE HRPC)
        try:
            done.append(self._install_456(target_dir))
        except Exception as e:
            errors.append('456.py: %s' % e)
        # 2) fail-soft локализация текстур (пишется всегда поверх)
        try:
            done.append(self._install_data_file(
                target_dir, 'localizeassets_failsoft.py',
                'husdplugins/outputprocessors/localizeassets.py',
                'localizeassets'))
        except Exception as e:
            errors.append('localizeassets: %s' % e)
        # 3) HDA H->B (пишется всегда поверх)
        try:
            done.append(self._install_data_file(
                target_dir, 'h2b_exporter.hdalc',
                'otls/h2b_exporter.hdalc', 'hdalc'))
        except Exception as e:
            errors.append('hdalc: %s' % e)
        print('BRIDGE install -> %s' % target_dir)
        for d in done:
            print('  ', d)
        for e in errors:
            print('  ERROR', e)
        if errors and not done:
            self.report({'ERROR'}, '; '.join(errors))
            return {'CANCELLED'}
        if errors:
            self.report({'WARNING'},
                        'Installed with errors: %s' % '; '.join(errors))
        else:
            self.report({'INFO'},
                        "Bridge installed to %s — restart Houdini"
                        % target_dir)
        return {'FINISHED'}


class H2B_OT_pull_selected(bpy.types.Operator):
    bl_idname = "h2b.pull_selected"
    bl_label = "Import Nodes"
    bl_description = "Import the currently selected /obj level nodes from Houdini (cameras, lights, nulls)"



    def execute(self, context):
        
        connection = hou = None 
        
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()
        except Exception as first_error:
            print(f"First attempt failed, trying to reconnect:\n{first_error}")

            try:
                bpy.ops.bridge.reconnect()
                # compat (0.6.1): reconnect добавляет lib-путь в sys.path,
                # но первый `import hrpyc` уже упал → имя hrpyc в этой
                # функции локальное и НЕ привязано (UnboundLocalError на
                # следующей строке). Импорт нужно ПОВТОРИТЬ после реконнекта.
                import hrpyc
                connection, hou = hrpyc.import_remote_module()
            except Exception as e:
                print(f"Second time failed:\n{e}")
                self.report({'ERROR'}, "Failed to connect to Houdini")
                return {'CANCELLED'}
            
            
        
        try:
            # CONNECTION SUCCESFUL
            self.pull_selected_nodes(context, connection, hou)
            return {'FINISHED'}
        except Exception as e:

            error_trace = traceback.format_exc()
            print(f"Import Nodes failed:\n{error_trace}")

            # Delay popup to ensure UI context is available
            def show_error():
                error_message = f"{error_trace}"
                bpy.ops.h2b.show_import_error('INVOKE_DEFAULT', title=brand.BRAND_NAME + ' Import Nodes Failed!', error_message=error_message)
                return None  # Don't repeat timer
            
            bpy.app.timers.register(show_error, first_interval=0.5)

            return {'CANCELLED'}
        finally: 
            if connection:
                del connection
            if hou:
                del hou
            
            # Reset progress
            context.scene.bridge.is_pulling_selected = False
            
        

    @classmethod
    def poll(cls, context):
        
        if not context.scene.bridge.houdini_connected:
            cls.poll_message_set("Houdini not connected")
            return False
        
        if context.mode not in {'OBJECT'}:
            cls.poll_message_set("Invalid mode")
            return False
            
            
        return True
    

    def pull_selected_nodes(self, context, connection, hou):
        # Start progress
        context.scene.bridge.is_pulling_selected = True

        print("Importing Nodes Clicked")

        selected_nodes = hou.selectedItems()

        if len(selected_nodes) > 0:
            h2b_pull.import_nodes(hou, selected_nodes)
        else:
            h2b_import.ShowMessageBox("No nodes selected in Houdini", title="Importing", icon="INFO")

        


class H2B_OT_import(bpy.types.Operator):
   bl_idname = "h2b.import_json"
   bl_label = "Manual Import Json"
   bl_description = "Manually import json script files created by the bridge (will import the geometry), useful if the connection failed"
   
   filepath: bpy.props.StringProperty(subtype='FILE_PATH')
   data_from_server: bpy.props.StringProperty(
       options={'HIDDEN'}
   )
   
   filter_glob: bpy.props.StringProperty(
        default="*.json",
        options={'HIDDEN'}
    )
   
   @classmethod
   def poll(cls, context):
        valid_modes = {'OBJECT'}
        
        
        if not context.space_data: 
            # Hack to work in scripts
            return True
        
        if context.mode not in valid_modes:
            cls.poll_message_set("Invalid mode")
            return False
            
        return True

   def invoke(self, context, event):
        if not self.data_from_server:
           
            blend_path = bpy.data.filepath
            if blend_path:
               default_dir = os.path.join(os.path.dirname(blend_path), 'geo', 'b2h', 'jsons')
            else:
                desktop = os.path.join(os.path.expanduser("~"), "Desktop")
                default_dir = desktop

            # Create directory if it doesn't exist
            os.makedirs(default_dir, exist_ok=True)
           
            self.filepath = os.path.join(default_dir, 'geo1.v1.json')
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        
        return self.execute(context)

   def execute(self, context):
       
        # data = (json.loads(self.data_from_server) if self.data_from_server 
        #         else json.load(open(self.filepath, 'r')))


        # Load JSON data
        if self.data_from_server:
            data = json.loads(self.data_from_server)
        else:
            with open(self.filepath, 'r') as f:
                data = json.load(f)


        # Execute import with error handling
        try:
            h2b_import.execute_commands(data, from_server=bool(self.data_from_server))
            return {'FINISHED'}
        except Exception as e:
            error_trace = traceback.format_exc()
            print(f"Import failed:\n{error_trace}")

            # Delay popup to ensure UI context is available
            def show_error():
                error_message = f"{data}\n\n{error_trace}"
                bpy.ops.h2b.show_import_error('INVOKE_DEFAULT', error_message=error_message)
                return None  # Don't repeat timer
            
            bpy.app.timers.register(show_error, first_interval=0.5)



            #self.report({'ERROR'}, "Import failed. See console for details")
            return {'CANCELLED'}


        # h2b_import.execute_commands(data, from_server=bool(self.data_from_server))
        # return {'FINISHED'}


class H2B_OT_show_import_error(Operator):
    """Show import error dialog"""
    bl_idname = "h2b.show_import_error"
    bl_label = "Import Error"
    bl_options = {'INTERNAL'}
    
    title: bpy.props.StringProperty(default=brand.BRAND_NAME + " Import Failed!")
    error_message: bpy.props.StringProperty(default="")
    
    def execute(self, context):
        return {'FINISHED'}
    
    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=600, title="")
    
    def draw(self, context):
        layout = self.layout
        
        # Error header
        row = layout.row()
        row.alert = True
        row.label(text=self.title, icon='ERROR')
        
        layout.separator()
        
        # Error message box - show only last 5 lines
        box = layout.box()
        col = box.column(align=True)
        
        error_lines = self.error_message.split('\n')
        display_lines = [l for l in error_lines if l.strip()][-5:]
        
        for line in display_lines:
            while len(line) > 80:
                col.label(text=line[:80])
                line = line[80:]
            col.label(text=line)
        
        layout.separator()
        
        # Discord prompt
        col = layout.column(align=True)
        col.label(text="Please send this error to the developer in #support on Discord", icon='QUESTION')
        
        layout.separator()
        
        # Copy button
        row = layout.row()
        row.scale_y = 2
        copy_op = row.operator("bridge.copy_error_text", text="Copy Full Error", icon='COPYDOWN')
        copy_op.error_text = self.error_message

        layout.separator()

class BRIDGE_OT_copy_error_text(Operator):
    """Copy error to clipboard"""
    bl_idname = "bridge.copy_error_text"
    bl_label = "Copy Error"
    bl_options = {'INTERNAL'}
    
    error_text: bpy.props.StringProperty(default="")
    
    def execute(self, context):
        context.window_manager.clipboard = self.error_text
        self.report({'INFO'}, "Error copied to clipboard")
        return {'FINISHED'}


class BRIDGE_OT_connect(Operator):
    """Find and connects to a running instance of Houdini"""
    bl_idname = "bridge.reconnect"
    bl_label = "Connect to Houdini"
    bl_description = "Finds a running Houdini instance and sets up a connection"
    
    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        
        con_details = bridge_connection.get_houdini_connection()
        
        if not con_details: # No running Houdini instance
            
            self.report({'ERROR'}, "Can\'t find a running Houdini instance")
            self._reset_props(context)
            return {'CANCELLED'}
            
        
        
        # Add paths only if not already present
        for path in con_details['paths']:
            if path not in sys.path:
                sys.path.append(path)
                
                
                
        ## import needed paths
        #sys.path.extend([con_details['paths'][0], con_details['paths'][1]])
        
        
        # Lets try to connect to hyrpc
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()

            _ui_warn = bridge_health.ui_warning(hou)
            if _ui_warn:
                print('BRIDGE reconnect: %s' % _ui_warn)
                self.report({'WARNING'}, _ui_warn)

            try:
                # Store successful connection details
                context.scene.bridge.houdini_connected = True
                self._store_connection_props(context, con_details)
                try:
                    # hip path for the CONNECTION block of the panel
                    context.scene.bridge.houdini_hippath = hou.hipFile.path()
                except Exception:
                    pass

                return {'FINISHED'}
            finally:
                connection.close()
                del connection
                del hou
            
        except ConnectionRefusedError:
            
            text = """
Houdini is running but can't connect!
Make sure the bridge HDA is installed
            """
            self.report({'ERROR'}, text)
            self._reset_props(context)
            return {'CANCELLED'}
        


    def _reset_props(self, context):
        context.scene.bridge.houdini_connected = False
        context.scene.bridge.houdini_exepath = ""
        context.scene.bridge.houdini_exename = ""
        context.scene.bridge.houdini_exefullname = ""
        context.scene.bridge.houdini_version = ""
        context.scene.bridge.houdini_fullversion = ""
        context.scene.bridge.houdini_hippath = ""
        context.scene.bridge.houdini_pythonpath = ""
        context.scene.bridge.houdini_pythonlibpath = ""
        
        context.scene.bridge.is_exporting = False
        context.scene.bridge.export_message = ""
        context.scene.bridge.export_progress = 0
        

    def _store_connection_props(self, context, con_details):
        props = context.scene.bridge
        props.houdini_exepath = con_details['exe_path']
        props.houdini_exename = con_details['exe_name'] 
        props.houdini_exefullname = con_details['exe_full_name']
        props.houdini_version = con_details['version']
        props.houdini_fullversion = con_details['full_version']
        props.houdini_pythonpath = con_details['paths'][0]
        props.houdini_pythonlibpath = con_details['paths'][1]



class ModalTimerOperator(bpy.types.Operator):
    bl_idname = "wm.modal_timer_operator"
    bl_label = "Modal Timer Operator"
    
    _timer = None

    def modal(self, context, event):
        [a.tag_redraw() for a in context.screen.areas]
        if self._timer.time_duration > 3:
            context.window_manager.progress = 1
            return {'FINISHED'}
        context.window_manager.progress = self._timer.time_duration / 5
        return {'PASS_THROUGH'}

    def execute(self, context):
        print("EXECUTE")
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.01, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}
    
    

class B2H_OT_bump_version(Operator):
    """Поднимает версию пейлоада рига (custom prop 'b2h_v'): следующий
    экспорт запишет <имя>_vNNN.fbx, 'Export changed only' перегонит
    этого персонажа по расхождению имени файла hip vs диск (v0.8.7)."""
    bl_idname = "b2h.bump_version"
    bl_label = "Bump version"

    armature: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        arm = bpy.data.objects.get(self.armature)
        if arm is None:
            self.report({'ERROR'}, 'No armature %s' % self.armature)
            return {'CANCELLED'}
        arm['b2h_v'] = int(arm.get('b2h_v') or 1) + 1
        self.report({'INFO'}, '%s -> v%03d' % (arm.name, arm['b2h_v']))
        return {'FINISHED'}


class B2H_OT_export_changed(Operator):
    """Экспортирует ТОЛЬКО персонажей, чья версия пейлоада расходится с
    той, на которую ссылается дерево /stage (v0.8.7). Остальные ветки
    Гудини не перекукваются. Сигнал — ИМЯ ФАЙЛА пейлоада (нейминг, не
    таймстампы): поменял персонажа — бампни ему версию в панели."""

    bl_idname = "b2h.export_changed"
    bl_label = "Export Changed Only"

    @classmethod
    def poll(cls, context):
        return context.scene.bridge.houdini_connected

    def execute(self, context):
        bl = context.scene.bridge
        if (bl.export_context != 'STAGE'
                or bl.export_preset not in ('COMPONENT', 'COMPONENT_DEMO')):
            self.report({'ERROR'},
                        "Export changed работает в STAGE + "
                        "COMPONENT/COMPONENT_DEMO")
            return {'CANCELLED'}
        connection = hou = None
        try:
            import hrpyc
            connection, hou = hrpyc.import_remote_module()
        except Exception:
            try:
                bpy.ops.bridge.reconnect()
                import hrpyc
                connection, hou = hrpyc.import_remote_module()
            except Exception:
                self.report({'ERROR'}, "Failed to connect to Houdini")
                return {'CANCELLED'}
        try:
            groups = b2h_export.get_objects_by_type(
                context.selected_objects)
            _arms = groups.get('ARMATURE', [])
            if not _arms:
                self.report({'WARNING'}, "Нет ригов в выделении")
                return {'CANCELLED'}
            st = hou.node('/stage')
            changed, uptodate = [], 0
            for grp in _arms:
                arm = grp['armature']
                _nm = arm.name
                _label = b2h_export.safe_houdini_name(
                    _nm[:-4] if _nm.lower().endswith('_rig') else _nm)
                expected = b2h_export.armature_payload_name(arm)
                cur = None
                if st:
                    for n in st.children():
                        if n.type().name() != 'componentgeometry':
                            continue
                        try:
                            if n.parm('geovariantname').eval() != _label:
                                continue
                        except Exception:
                            continue
                        net = n.node('sopnet/geo')
                        if net is not None:
                            _f1 = net.node('file1')
                            if (_f1 is not None
                                    and _f1.type().name() == 'file'):
                                cur = os.path.basename(
                                    _f1.parm('file').eval())
                            else:
                                _fci = net.node('fbxcharacterimport')
                                if _fci is not None:
                                    cur = os.path.basename(
                                        _fci.parm('fbxfile').eval())
                        break
                if cur == expected:
                    uptodate += 1
                else:
                    changed.append(arm)
                    print('BRIDGE export_changed: %s hip=%s disk=%s'
                          % (_label, cur, expected))
            if not changed:
                self.report({'INFO'}, "All up to date (%d)" % uptodate)
                return {'CANCELLED'}
            # /stage собираем по ВСЕМ персонажам: иначе вариант-сет
            # схлопывается до изменённых. Существующие пейлоады не
            # перезаписываем — только недостающие (новые версии).
            bpy.ops.object.select_all(action='DESELECT')
            for grp in _arms:
                arm = grp['armature']
                arm.select_set(True)
                for m in grp['meshes']:
                    m.select_set(True)
            bpy.context.view_layer.objects.active = _arms[0]['armature']
            print('BRIDGE export_changed: %d of %d payloads; /stage rebuild '
                  'from all %d' % (len(changed), len(_arms), len(_arms)))
            b2h_export.SKIP_EXISTING_PAYLOADS = True
            try:
                return bpy.ops.b2h.export_selected()
            finally:
                b2h_export.SKIP_EXISTING_PAYLOADS = False
        finally:
            if connection:
                del connection
            if hou:
                del hou


class H2B_OT_import_usd(Operator):
    """Забрать USD из Houdini: displayed LOP в /stage пишется flattenstage
    и импортируется в Blender как объекты."""
    bl_idname = "h2b.import_usd"
    bl_label = "Import USD from Houdini"

    @classmethod
    def poll(cls, context):
        return context.scene.bridge.houdini_connected

    def execute(self, context):
        import hrpyc
        try:
            connection, _ = hrpyc.import_remote_module()
        except Exception:
            self.report({'ERROR'}, "Failed to connect to Houdini")
            return {'CANCELLED'}
        try:
            base = bpy.path.abspath('//') if bpy.data.filepath else ''
            if not base or not os.path.isdir(base):
                base = os.path.expanduser('~')
            out_dir = os.path.join(base, 'geo', 'h2b')
            os.makedirs(out_dir, exist_ok=True)
            target = os.path.join(out_dir, 'h2b_import.usd')
            target = target.replace('\\', '/')
            state = {'msg': 'H2B USD: exporting displayed LOP...'}
            context.scene.bridge.export_message = state['msg']
            before = None
            try:
                before = os.path.getmtime(target)
            except OSError:
                before = None
            t0 = time.time()
            ok = False
            # Сначала job-протокол: экспорт исполняет нода h2b::exporter,
            # аддон только передаёт задание и читает status.json.
            job_path = bridge_job.write_job(base, 'export_usd',
                                            target=target.replace('\\', '/'))
            status = bridge_job.run(connection, job_path, timeout=180.0)
            if status and status.get('ok'):
                ok = True
                print('BRIDGE h2b usd: job %s -> %s'
                      % (status.get('job_id'), target))
            else:
                err = (status or {}).get('errors') or 'job timeout'
                print('BRIDGE h2b usd: job failed (%s), fallback to script'
                      % (err,))
                # hrpyc.execute() не возвращает значение последней строки:
                # успех проверяем по появлению/обновлению файла на диске.
                connection.execute(bridge_h2b_usd.export_script(target))
                while time.time() - t0 < 120.0:
                    if os.path.isfile(target):
                        mtime = os.path.getmtime(target)
                        if before is None or mtime >= before:
                            ok = True
                            break
                    time.sleep(0.5)
            print('BRIDGE h2b usd: %s -> %s (ok=%s)'
                  % ('OK' if ok else 'NOT_WRITTEN', target, ok))
            if not ok:
                self.report({'ERROR'},
                            "Houdini did not write USD: %s" % target)
                return {'CANCELLED'}
            # Идемпотентность: повторный импорт заменяет только свой прежний
            # набор (объекты помечены путём-источником). Чужие копии ассета и
            # иерархия сцены не трогаются.
            old = [ob for ob in bpy.data.objects
                   if ob.get('b2h_h2b_usd') == target]
            old_meshes = []
            old_mats = set()
            for ob in old:
                if ob.data is not None:
                    old_meshes.append(ob.data)
                for slot in getattr(ob, 'material_slots', []):
                    if slot.material:
                        old_mats.add(slot.material)
            for ob in old:
                try:
                    bpy.data.objects.remove(ob, do_unlink=True)
                except Exception:
                    pass
            for mesh in old_meshes:
                if mesh.users == 0:
                    try:
                        bpy.data.meshes.remove(mesh)
                    except Exception:
                        pass
            for mat in old_mats:
                if mat.users == 0:
                    try:
                        bpy.data.materials.remove(mat)
                    except Exception:
                        pass
            for img in [i for i in bpy.data.images
                        if i.get('b2h_h2b_usd') == target and i.users == 0]:
                try:
                    bpy.data.images.remove(img)
                except Exception:
                    pass
            before = set(bpy.data.objects)
            bpy.ops.wm.usd_import(filepath=target)
            new = [ob for ob in bpy.data.objects if ob not in before]
            for ob in new:
                try:
                    ob['b2h_h2b_usd'] = target
                except Exception:
                    pass
            new_mats = set()
            for ob in new:
                for slot in getattr(ob, 'material_slots', []):
                    if slot.material:
                        new_mats.add(slot.material)
            new_imgs = set()
            for mat in new_mats:
                try:
                    mat['b2h_h2b_usd'] = target
                except Exception:
                    pass
                if not (mat.use_nodes and mat.node_tree):
                    continue
                for node in mat.node_tree.nodes:
                    if node.type == 'TEX_IMAGE' and node.image:
                        new_imgs.add(node.image)
            for img in new_imgs:
                try:
                    img['b2h_h2b_usd'] = target
                except Exception:
                    pass
            print('BRIDGE h2b usd: replaced %d, imported %d'
                  % (len(old), len(new)))
            self.report({'INFO'},
                        "USD imported: %s (%d objects)"
                        % (os.path.basename(target), len(new)))
            return {'FINISHED'}
        finally:
            try:
                connection.close()
            except Exception:
                pass


GLTF_TAG = 'b2h_h2b_gltf'


def _gltf_action_curves(action):
    """F-кривые action: Blender 5 держит их в слоях и слотах."""
    fcurves = getattr(action, 'fcurves', None)
    if fcurves is not None:
        try:
            return list(fcurves)
        except Exception:
            pass
    curves = []
    for layer in getattr(action, 'layers', []):
        for strip in layer.strips:
            for bag in getattr(strip, 'channelbags', []) or []:
                curves.extend(bag.fcurves)
    return curves


def _gltf_shift_action(action, offset=1.0):
    """Сдвиг ключей: glTF-клип начинается с нулевого кадра."""
    curves = _gltf_action_curves(action)
    for curve in curves:
        for key in curve.keyframe_points:
            key.co.x += offset
            key.handle_left.x += offset
            key.handle_right.x += offset
        curve.update()
    return len(curves)


def _h2b_gltf_material(info):
    """Материал для glTF-персонажа: существующий по имени либо сборка
    из карт FBX (glTF теряет roughness/metallic и множит base color)."""
    if not info:
        return None
    name = info.get('name') or ''
    if name:
        mat = bpy.data.materials.get(name)
        if mat is not None:
            return mat
    if not any(info.get(k) for k in ('base', 'rough', 'metallic', 'normal')):
        return None
    mat = bpy.data.materials.new(name or 'b2h_gltf_material')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)

    def _texture(path, non_color):
        if not path or not os.path.isfile(path):
            return None
        img = bpy.data.images.load(path, check_existing=True)
        target = 'Non-Color' if non_color else 'sRGB'
        if path.lower().endswith(('.exr', '.hdr')) and not non_color:
            target = 'Linear Rec.709'
        try:
            img.colorspace_settings.name = target
        except Exception:
            pass
        node = nodes.new('ShaderNodeTexImage')
        node.image = img
        node.label = os.path.basename(path)
        return node

    base = _texture(info.get('base'), False)
    if base and bsdf:
        links.new(base.outputs['Color'], bsdf.inputs['Base Color'])
    rough = _texture(info.get('rough'), True)
    if rough and bsdf:
        links.new(rough.outputs['Color'], bsdf.inputs['Roughness'])
    metallic = _texture(info.get('metallic'), True)
    if metallic and bsdf:
        links.new(metallic.outputs['Color'], bsdf.inputs['Metallic'])
    normal = _texture(info.get('normal'), True)
    if normal and bsdf:
        nmap = nodes.new('ShaderNodeNormalMap')
        links.new(normal.outputs['Color'], nmap.inputs['Color'])
        links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return mat


def _h2b_import_gltf_character(name, path, material=None):
    """Импорт .glb с заменой объектов по имени (bomjvalera_03 / _rig)."""
    arm_name = name + '_rig'
    doomed = [ob for ob in bpy.data.objects
              if ob.get(GLTF_TAG) == path or ob.name in (name, arm_name)]
    old_data = []
    old_actions = []
    for ob in doomed:
        if ob.data is not None:
            old_data.append(ob.data)
        if ob.animation_data and ob.animation_data.action:
            old_actions.append(ob.animation_data.action)
        try:
            bpy.data.objects.remove(ob, do_unlink=True)
        except Exception:
            pass
    for data in old_data:
        if data.users:
            continue
        try:
            if isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
            elif isinstance(data, bpy.types.Armature):
                bpy.data.armatures.remove(data)
        except Exception:
            pass
    for action in old_actions:
        if action.users == 0:
            try:
                bpy.data.actions.remove(action)
            except Exception:
                pass
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [ob for ob in bpy.data.objects if ob not in before]
    arms = [ob for ob in new if ob.type == 'ARMATURE']
    if not arms:
        raise RuntimeError('glTF without armature: %s' % path)
    armature = arms[0]
    # glTF-импорт кладёт служебную Icosphere в glTF_not_exported — не наша
    meshes = [ob for ob in new if ob.type == 'MESH' and ob.parent is armature]
    if not meshes:
        meshes = [ob for ob in new if ob.type == 'MESH'
                  and not any(c.name.startswith('glTF_not_exported')
                              for c in ob.users_collection)]
    armature.name = arm_name
    for index, mesh in enumerate(meshes):
        mesh.name = name if index == 0 else '%s_%d' % (name, index + 1)
        if material is not None:
            mesh.data.materials.clear()
            mesh.data.materials.append(material)
    if armature.animation_data and armature.animation_data.action:
        _gltf_shift_action(armature.animation_data.action, 1.0)
    materials = set()
    for ob in new:
        if ob.type == 'MESH' and ob not in meshes:
            continue
        try:
            ob[GLTF_TAG] = path
        except Exception:
            pass
        for slot in getattr(ob, 'material_slots', []):
            if slot.material is not None:
                materials.add(slot.material)
    for mat in materials:
        try:
            mat[GLTF_TAG] = path
        except Exception:
            pass
        if not (mat.use_nodes and mat.node_tree):
            continue
        for node in mat.node_tree.nodes:
            if node.type == 'TEX_IMAGE' and node.image:
                try:
                    node.image[GLTF_TAG] = path
                except Exception:
                    pass
    return armature, meshes


class H2B_OT_import_gltf(Operator):
    """Забрать анимированных персонажей из Houdini через glTF.

    Houdini пишет <base>/geo/h2b/<name>.glb (kinefx::rop_gltfcharacteroutput)
    и манифест h2b_gltf.json; импорт заменяет объекты по имени: меш <name>,
    арматура <name>_rig, без дублей .001."""
    bl_idname = "h2b.import_gltf"
    bl_label = "Import Animated (glTF)"

    @classmethod
    def poll(cls, context):
        return context.scene.bridge.houdini_connected

    def execute(self, context):
        import hrpyc
        try:
            connection, _ = hrpyc.import_remote_module()
        except Exception:
            self.report({'ERROR'}, "Failed to connect to Houdini")
            return {'CANCELLED'}
        try:
            base = bpy.path.abspath('//') if bpy.data.filepath else ''
            if not base or not os.path.isdir(base):
                base = os.path.expanduser('~')
            out_dir = os.path.join(base, 'geo', 'h2b')
            os.makedirs(out_dir, exist_ok=True)
            manifest = os.path.join(out_dir, 'h2b_gltf.json')
            try:
                before = os.path.getmtime(manifest)
            except OSError:
                before = None
            context.scene.bridge.export_message = (
                'H2B glTF: exporting characters...')
            t0 = time.time()
            data = None
            # Job-протокол: экспорт персонажей исполняет нода, аддон читает
            # манифест; при недоступности ноды — старый скрипт.
            job_path = bridge_job.write_job(
                base, 'export_gltf',
                out_dir=out_dir.replace('\\', '/'))
            status = bridge_job.run(connection, job_path, timeout=240.0)
            if not (status and status.get('ok')):
                err = (status or {}).get('errors') or 'job timeout'
                print('BRIDGE h2b gltf: job failed (%s), fallback to script'
                      % (err,))
                connection.execute(bridge_h2b_gltf.export_script(base))
            while time.time() - t0 < 180.0:
                try:
                    mtime = os.path.getmtime(manifest)
                except OSError:
                    mtime = None
                if mtime is not None and (before is None or mtime > before):
                    try:
                        with open(manifest, 'r', encoding='utf-8') as fh:
                            data = json.load(fh)
                        break
                    except Exception:
                        data = None
                time.sleep(0.5)
            if data is None:
                self.report({'ERROR'},
                            "Houdini did not write glTF manifest: %s"
                            % manifest)
                return {'CANCELLED'}
            characters = list(data.get('characters', []))
            failed = [c for c in characters if not c.get('ok')]
            imported = []
            for item in characters:
                if not item.get('ok'):
                    continue
                path = item.get('file', '')
                if not path or not os.path.isfile(path):
                    failed.append({'name': item.get('name'),
                                   'error': 'file missing'})
                    continue
                try:
                    armature, meshes = _h2b_import_gltf_character(
                        item.get('name') or 'character', path,
                        _h2b_gltf_material(item.get('material')))
                    imported.append((armature, meshes))
                except Exception as exc:
                    failed.append({'name': item.get('name'),
                                   'error': str(exc)})
            print('BRIDGE h2b gltf: imported %d, failed %d'
                  % (len(imported), len(failed)))
            if failed:
                self.report({'WARNING'},
                            "glTF: %d imported, %d failed (%s)"
                            % (len(imported), len(failed),
                               failed[0].get('error')))
            else:
                self.report({'INFO'},
                            "glTF imported: %d characters" % len(imported))
            return {'FINISHED'}
        finally:
            try:
                connection.close()
            except Exception:
                pass


classes = (
    B2H_OT_export_selected,
    B2H_OT_export_asset_usd,
    B2H_OT_export_baked_files,
    BRIDGE_OT_install,
    H2B_OT_pull_selected,
    H2B_OT_import,
    H2B_OT_import_usd,
    H2B_OT_import_gltf,
    BRIDGE_OT_connect,
    ModalTimerOperator,
    H2B_OT_show_import_error,
    BRIDGE_OT_copy_error_text,
    B2H_OT_bump_version,
    B2H_OT_export_changed
)