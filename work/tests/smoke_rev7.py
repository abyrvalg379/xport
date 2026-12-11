"""Headless-смоук XPORT: контракт Stage 1 для замечаний 1, 3, 4 ревью rev7.

Запуск (чистая сессия, без GUI):
    hython work/tests/smoke_rev7.py

Что проверяется:
  1. remove_demo_branch(stage) убирает ветку b2h_playback_* и рамку b2h_playback,
     не трогает чужие ноды, идемпотентна. Сейчас — RED: модуля playback.py нет.
  3. show_baked(stage, path) не ставит display-флаг, если файла запечки нет;
     ставит, когда файл появился. Сейчас — RED: модуля playback.py нет.
  4. Отложенный frameAll-колбэк снимает себя сам и не снимает чужой колбэк,
     даже если скрипт исполнен дважды в одном namespace. Сейчас — RED:
     состояние лежит в глобальном словаре, снятие идёт по имени глобальной
     функции (проверяется поведенчески, на стабе hou, без GUI).
  5. Reconnect предупреждает «подключено к headless hython», когда удалённый
     hou без UI; helper молчит на живом GUI и на старом hou без метода.

Тесты 1–3 падают намеренно: они фиксируют контракт, который закрывает Stage 1.
Тесты 0 и 4 должны проходить уже сейчас.

Вся работа идёт во временной lopnet /obj/__xport_smoke, /stage пользователя
не затрагивается. Смоук не запускает Houdini GUI и не требует лицензии UI.
"""

import ast
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import types

try:
    import hou
except ImportError:
    sys.exit("Это смоук Houdini: запускай hython work/tests/smoke_rev7.py, не py")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "houdini_bridge")
SMOKE_NET = "__xport_smoke"
PLAYBACK_ROLES = ("playback_expand", "playback_bake", "playback_display")


# ── стенд ────────────────────────────────────────────────────────────────

def make_stage():
    """Свежая lopnet в /obj; /stage пользователя не трогаем."""
    obj = hou.node("/obj")
    old = obj.node(SMOKE_NET) if obj else None
    if old is not None:
        old.destroy()
    net = obj.createNode("lopnet", SMOKE_NET)
    net.setName(SMOKE_NET, unique_name=True)
    return net


def drop_stage(net):
    try:
        if net is not None and net.parent() is not None:
            net.destroy()
    except Exception:
        pass


def clear_stage(net):
    for box in list(net.networkBoxes()):
        box.destroy()
    for child in list(net.children()):
        child.destroy()


def build_fixture(net):
    """Ноды ветки проигрывания с теми же тегами, что ставит продукт."""
    keep = net.createNode("null", "b2h_keep")
    bake = net.createNode("usd_rop", "b2h_playback_bake")
    disp = net.createNode("sublayer", "b2h_playback_display")
    expand = net.createNode("explorevariants", "b2h_playback_expand")
    for node, role in ((bake, "playback_bake"),
                       (disp, "playback_display"),
                       (expand, "playback_expand")):
        node.setUserData("b2h_role", role)
        node.setUserData("b2h", "1")
    box = net.createNetworkBox("b2h_playback")
    for node in (expand, bake, disp):
        box.addNode(node)
    return {"keep": keep, "bake": bake, "disp": disp,
            "expand": expand, "box": box}


def load_playback():
    path = os.path.join(ADDON, "playback.py")
    if not os.path.isfile(path):
        raise AssertionError(
            "нет houdini_bridge/playback.py — ветка проигрывания ещё не вынесена "
            "из b2h_op.py, cleanup и guard не реализованы (Stage 1)")
    spec = importlib.util.spec_from_file_location("xport_playback_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_bridge_health():
    path = os.path.join(ADDON, "bridge_health.py")
    if not os.path.isfile(path):
        raise AssertionError(
            "нет houdini_bridge/bridge_health.py — проверка UI в reconnect "
            "не добавлена")
    spec = importlib.util.spec_from_file_location(
        "xport_bridge_health_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def class_source(path, name):
    with open(path, encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return ast.get_source_segment(src, node) or ""
    raise AssertionError("класс %s не найден в %s" % (name, path))


# ── тесты ────────────────────────────────────────────────────────────────

def test_0_bench(net):
    """Стенд: ноды и теги создаются, чужая нода на месте."""
    fx = build_fixture(net)
    assert net.node("b2h_keep") is not None
    for key, role in (("bake", "playback_bake"),
                      ("disp", "playback_display"),
                      ("expand", "playback_expand")):
        assert fx[key].userData("b2h_role") == role, key
    assert len(net.networkBoxes()) == 1
    assert net.networkBoxes()[0].name() == "b2h_playback"


def test_1_remove_on_component(net):
    """Замечание 1: при возврате на Component ветка должна исчезнуть."""
    pb = load_playback()
    assert hasattr(pb, "remove_demo_branch"), \
        "playback.py есть, но без remove_demo_branch(stage)"
    build_fixture(net)
    pb.remove_demo_branch(net)
    left = [c.name() for c in net.children()
            if c.name().startswith("b2h_playback_")]
    assert not left, "playback-ноды остались в сети: %s" % left
    boxes = [b.name() for b in net.networkBoxes()
             if b.name() == "b2h_playback"]
    assert not boxes, "рамка b2h_playback осталась"
    assert net.node("b2h_keep") is not None, "cleanup снёс чужую ноду"
    pb.remove_demo_branch(net)  # идемпотентность: второй вызов не падает


def test_2_display_requires_file(net):
    """Замечание 3: display-флаг только при существующем файле запечки."""
    pb = load_playback()
    assert hasattr(pb, "show_baked"), \
        "playback.py есть, но без show_baked(stage, path)"
    fx = build_fixture(net)
    fx["keep"].setDisplayFlag(True)
    tmp = tempfile.mkdtemp(prefix="xport_smoke_")
    missing = os.path.join(tmp, "baked_playback.usd")
    try:
        ok = pb.show_baked(net, missing)
        assert ok is False, "show_baked вернул истину для отсутствующего файла"
        assert fx["keep"].isDisplayFlagSet(), \
            "display ушёл с контрольной ноды, хотя показывать нечего"
        assert not fx["disp"].isDisplayFlagSet(), \
            "display-флаг поставлен на несуществующую запечку"
        with open(missing, "wb") as fh:
            fh.write(b"#usda 1.0\n")
        ok2 = pb.show_baked(net, missing)
        assert ok2 is True, "show_baked не показал существующий файл"
        assert fx["disp"].isDisplayFlagSet(), "display-флаг не поставлен"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _remote_script():
    """Текст отложенного frameAll-скрипта из b2h_op.py или playback.py."""
    for name in ("playback.py", "b2h_op.py"):
        path = os.path.join(ADDON, name)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            tree = ast.parse(fh.read())
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if getattr(target, "id", None) == "_PB_FRAME_REMOTE":
                    return name, ast.literal_eval(node.value)
    raise AssertionError("не нашёл _PB_FRAME_REMOTE в b2h_op.py/playback.py")


class _FakeUI(object):
    def __init__(self):
        self.registered = []
        self.removed = []

    def addEventLoopCallback(self, cb):
        self.registered.append(cb)

    def removeEventLoopCallback(self, cb):
        try:
            self.registered.remove(cb)
            self.removed.append(cb)
        except ValueError:
            pass

    def paneTabOfType(self, *args, **kwargs):
        return None


def test_3_frame_callback_isolation(net):
    """Замечание 4: два запуска в одном namespace не снимают чужой колбэк."""
    _src_name, src = _remote_script()
    ui = _FakeUI()
    stub = types.ModuleType("hou")
    stub.ui = ui
    stub.paneTabType = types.SimpleNamespace(SceneViewer="SceneViewer")
    saved = sys.modules.get("hou")
    sys.modules["hou"] = stub
    try:
        # худший случай: общий namespace, как при повторном connection.execute
        namespace = {"__name__": "b2h_pb_smoke"}
        code = compile(src, "<PB_FRAME_REMOTE>", "exec")
        exec(code, namespace)
        first = ui.registered[-1]
        exec(code, namespace)
        second = ui.registered[-1]
        assert first is not second, "повторный exec не создал новую функцию"

        for _ in range(120):          # проходит порог n>=100
            first()
        assert first not in ui.registered, (
            "колбэк первого экспорта остался зарегистрированным: само-снятие "
            "ушло на функцию из общего namespace")
        assert second in ui.registered, (
            "само-снятие старого колбэка сняло колбэк второго экспорта")
    finally:
        if saved is not None:
            sys.modules["hou"] = saved
        else:
            sys.modules.pop("hou", None)


def test_4_headless_warning(net):
    """Reconnect предупреждает, когда мост смотрит в headless hython."""
    bh = load_bridge_health()

    class _Gui(object):
        def isUIAvailable(self):
            return True

    class _Headless(object):
        def isUIAvailable(self):
            return False

    class _Broken(object):
        def isUIAvailable(self):
            raise RuntimeError("rpyc call failed")

    assert bh.ui_warning(_Gui()) is None, "предупреждение на живом GUI"
    warn = bh.ui_warning(_Headless())
    assert warn and "headless hython" in warn.lower(), \
        "нет предупреждения про headless hython: %r" % (warn,)
    assert bh.ui_warning(object()) is None, \
        "старый hou без isUIAvailable не должен давать ложное предупреждение"
    assert bh.ui_warning(_Broken()), \
        "упавший isUIAvailable должен предупреждать, а не молчать"

    seg = class_source(os.path.join(ADDON, "b2h_op.py"), "BRIDGE_OT_connect")
    assert "bridge_health.ui_warning(hou)" in seg, \
        "BRIDGE_OT_connect не вызывает bridge_health.ui_warning(hou)"


def test_5_changed_only_and_primpattern(net):
    """changed-only пускает Demo; primpattern — настройка пресета."""
    op_path = os.path.join(ADDON, "b2h_op.py")
    seg = class_source(op_path, "B2H_OT_export_changed")
    assert "'COMPONENT_DEMO'" in seg, \
        "Export changed only не пускает пресет Component Demo"

    with open(os.path.join(ADDON, "bridge_ui.py"), encoding="utf-8") as fh:
        ui_src = fh.read()
    assert re.search(
        r"export_preset\s+in\s+\('COMPONENT',\s*'COMPONENT_DEMO'\)",
        ui_src), "кнопка Export changed only скрыта в Demo"

    with open(os.path.join(ADDON, "bridge_props.py"), encoding="utf-8") as fh:
        props_src = fh.read()
    assert "playback_primpattern" in props_src, \
        "нет пропа playback_primpattern"

    with open(op_path, encoding="utf-8") as fh:
        op_src = fh.read()
    assert "prim_pattern=context.scene.bridge" in op_src.replace("\n", " "), \
        "primpattern не передаётся в ветку проигрывания"
    assert "'playback_primpattern'" in op_src, \
        "primpattern не попадает в снимок настроек async-фазы"

    with open(os.path.join(ADDON, "b2h_export.py"), encoding="utf-8") as fh:
        exp_src = fh.read()
    assert "SKIP_EXISTING_PAYLOADS" in exp_src and "payload_write_needed" in exp_src, \
        "нет режима «только недостающие пейлоады»"
    assert "SKIP_EXISTING_PAYLOADS = True" in seg, \
        "changed-only не включает пропуск существующих пейлоадов"


def load_bridge_payloads():
    path = os.path.join(ADDON, "bridge_payloads.py")
    if not os.path.isfile(path):
        raise AssertionError("нет houdini_bridge/bridge_payloads.py")
    spec = importlib.util.spec_from_file_location(
        "xport_bridge_payloads_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_6_stage_only_rebuild(net):
    """Stage-only rebuild: старые пейлоады не пишутся, /stage — по всем."""
    bp = load_bridge_payloads()
    tmp = tempfile.mkdtemp(prefix="xport_payloads_")
    try:
        existing = os.path.join(tmp, "rig_v001.fbx")
        with open(existing, "wb") as fh:
            fh.write(b"x")
        missing = os.path.join(tmp, "rig_v002.fbx")
        assert bp.write_needed(existing, True) is False, \
            "skip_existing перезаписал бы существующий пейлоад"
        assert bp.write_needed(missing, True) is True, \
            "skip_existing не записал новый пейлоад"
        assert bp.write_needed(existing, False) is True, \
            "обычный экспорт должен писать всегда"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    op_path = os.path.join(ADDON, "b2h_op.py")
    seg = class_source(op_path, "B2H_OT_export_changed")
    assert "for grp in _arms:" in seg, \
        "changed-only выбирает не все ветки — /stage схлопнется"
    assert "for arm in changed:" not in seg, \
        "осталось выделение только изменённых"
    assert "SKIP_EXISTING_PAYLOADS = True" in seg and \
        "SKIP_EXISTING_PAYLOADS = False" in seg, \
        "режим skip не включается или не сбрасывается"
    assert "b2h.export_selected()" in seg, \
        "нет делегирования в полный экспорт"

    with open(os.path.join(ADDON, "b2h_export.py"), encoding="utf-8") as fh:
        exp_src = fh.read()
    assert "bridge_payloads.write_needed" in exp_src, \
        "b2h_export не использует общий helper записи"
    assert exp_src.count("payload_write_needed(") >= 3, \
        "не все записи пейлоадов под guard'ом (mesh/curve/armature)"


def load_bridge_timeline():
    path = os.path.join(ADDON, "bridge_timeline.py")
    if not os.path.isfile(path):
        raise AssertionError("нет houdini_bridge/bridge_timeline.py")
    spec = importlib.util.spec_from_file_location(
        "xport_bridge_timeline_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Playbar(object):
    def __init__(self, rng=(1.0, 240.0), realtime=False):
        self.rng = tuple(rng)
        self.realtime = realtime
        self.range_calls = 0
        self.real_calls = 0

    def playbackRange(self):
        return self.rng

    def setPlaybackRange(self, a, b):
        self.rng = (float(a), float(b))
        self.range_calls += 1

    def setFrameRange(self, a, b):
        pass

    def isRealTime(self):
        return self.realtime

    def setRealTime(self, value):
        self.realtime = bool(value)
        self.real_calls += 1


def test_7_timeline_real_time(net):
    """Авто-таймлайн: диапазон и Real Time; повтор — без вызовов."""
    bt = load_bridge_timeline()
    pb = _Playbar()
    log = bt.sync_playbar(pb, 1, 30)
    assert pb.rng == (1.0, 30.0), "диапазон не выставлен: %r" % (pb.rng,)
    assert pb.realtime is True, "Real Time не включён"
    assert any('1-30' in line for line in log), log
    assert any('real time' in line.lower() for line in log), log

    before = (pb.range_calls, pb.real_calls)
    log2 = bt.sync_playbar(pb, 1, 30)
    assert log2 == [], "повторный вызов не идемпотентен: %r" % (log2,)
    assert (pb.range_calls, pb.real_calls) == before, \
        "повтор дёргает playbar"

    pb2 = _Playbar(realtime=True)
    bt.sync_playbar(pb2, 1, 30)
    assert pb2.real_calls == 0, "уже включённый Real Time переключается"

    class _Legacy(object):
        def __init__(self):
            self.rng = (1.0, 240.0)
            self.realtime = False

        def playbackRange(self):
            return self.rng

        def setPlaybackRange(self, a, b):
            self.rng = (float(a), float(b))

        def setFrameRange(self, a, b):
            pass

        def setRealTime(self, value):
            self.realtime = bool(value)

    legacy = _Legacy()
    bt.sync_playbar(legacy, 1, 30)
    assert legacy.realtime is True, "legacy playbar: Real Time не включён"

    with open(os.path.join(ADDON, "b2h_op.py"), encoding="utf-8") as fh:
        op_src = fh.read()
    assert re.search(r"bridge_timeline\.sync_playbar\(\s*hou\.playbar",
                     op_src), "авто-таймлайн не зовёт bridge_timeline"


def load_bridge_h2b_usd():
    path = os.path.join(ADDON, "bridge_h2b_usd.py")
    if not os.path.isfile(path):
        raise AssertionError("нет houdini_bridge/bridge_h2b_usd.py")
    spec = importlib.util.spec_from_file_location(
        "xport_h2b_usd_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_8_h2b_usd_button(net):
    """H2B USD: displayed LOP -> flattenstage crate -> импорт в Blender."""
    mod = load_bridge_h2b_usd()
    script = mod.export_script(
        r"D:\demo\xport\geo\h2b\h2b_import.usd")
    for need in ("usd_rop", "flattenstage", "isDisplayFlagSet",
                 "D:/demo/xport/geo/h2b/h2b_import.usd",
                 "_b2h_enrich_preview_material", "UsdPreviewSurface",
                 "UsdUVTexture"):
        assert need in script, "в H2B USD-скрипте нет %s" % need

    with open(os.path.join(ADDON, "b2h_op.py"), encoding="utf-8") as fh:
        op_src = fh.read()
    assert 'bl_idname = "h2b.import_usd"' in op_src, \
        "нет оператора H2B USD"
    assert "wm.usd_import" in op_src, "USD не импортируется в Blender"
    assert "b2h_h2b_usd" in op_src and "objects.remove" in op_src, \
        "повторный импорт не заменяет прежний набор (дубли)"
    assert "_name_hit" not in op_src and "_h2b_asset_fingerprint" not in op_src, \
        "импорт удаляет чужие копии ассета — иерархия сцены изменится"
    with open(os.path.join(ADDON, "bridge_ui.py"), encoding="utf-8") as fh:
        ui_src = fh.read()
    assert "h2b.import_usd" in ui_src, "кнопки H2B USD нет в UI"


def test_9_incremental_geo_usdc(net):
    """Инкрементальный geo.usdc: одинаковые входы — отпечаток тот же."""
    bp = load_bridge_payloads()
    tmp = tempfile.mkdtemp(prefix="xport_stamp_")
    try:
        f1 = os.path.join(tmp, "a.fbx")
        f2 = os.path.join(tmp, "b.fbx")
        with open(f1, "wb") as fh:
            fh.write(b"1")
        with open(f2, "wb") as fh:
            fh.write(b"22")
        s1 = bp.stamp_for([f1, f2], "1-30-1")
        s2 = bp.stamp_for([f2, f1], "1-30-1")
        assert s1 == s2, "порядок файлов меняет отпечаток"
        with open(f2, "wb") as fh:
            fh.write(b"333")
        s3 = bp.stamp_for([f1, f2], "1-30-1")
        assert s1 != s3, "изменение пейлоада не меняет отпечаток"
        s4 = bp.stamp_for([f1, f2], "1-60-1")
        assert s3 != s4, "соль (диапазон) не влияет на отпечаток"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    with open(os.path.join(ADDON, "b2h_op.py"), encoding="utf-8") as fh:
        op_src = fh.read()
    assert "geo.usdc.stamp" in op_src, "нет файла-отпечатка geo.usdc"
    assert "bridge_payloads.stamp_for" in op_src, \
        "оператор не использует отпечаток пейлоадов"
    assert "_skip_write" in op_src, "нет пропуска пересборки geo.usdc"


TESTS = (
    ("0. стенд", test_0_bench),
    ("1. уборка ветки на Component", test_1_remove_on_component),
    ("2. display только при файле", test_2_display_requires_file),
    ("3. изоляция frameAll-колбэка", test_3_frame_callback_isolation),
    ("4. предупреждение headless hython", test_4_headless_warning),
    ("5. changed-only в Demo + primpattern", test_5_changed_only_and_primpattern),
    ("6. stage-only rebuild", test_6_stage_only_rebuild),
    ("7. таймлайн + Real Time", test_7_timeline_real_time),
    ("8. H2B USD-кнопка", test_8_h2b_usd_button),
    ("9. инкрементальный geo.usdc", test_9_incremental_geo_usdc),
)


def main(argv):
    only = argv[1] if len(argv) > 1 else None
    net = None
    failed = []
    try:
        net = make_stage()
        for name, fn in TESTS:
            if only and only not in name:
                continue
            clear_stage(net)
            try:
                fn(net)
            except Exception as exc:
                failed.append(name)
                print("FAIL  %s\n      %s: %s"
                      % (name, type(exc).__name__, exc))
            else:
                print("PASS  %s" % name)
    finally:
        drop_stage(net)

    total = len([t for t in TESTS if not only or only in t[0]])
    print("\n%d/%d passed" % (total - len(failed), total))
    if failed:
        print("red: %s" % ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
