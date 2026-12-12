"""Headless-проверка job-действий build / build_rig_chain в ноде h2b::exporter::2.0.

Запуск (без GUI, отдельный процесс):
    hython work/tests/job_build_headless.py

Проверяет, что нода действительно строит сети по job.json сама — это цель
перевода B→H из аддона на job-протокол (план, этап 1).

  0. HDA ставится, тип h2b::exporter::2.0 регистрируется, нода создаётся в /stage.
  1. build: объекты из job -> componentoutput + componentgeometryvariants +
     componentgeometry на объект, cook без ошибок.
  2. Повторный build того же job ничего не создаёт (created == 0, дублей нет).
  3. build без options: ожидается понятная ошибка, а не TypeError из `{{}}`
     (сейчас RED — фиксирует дефект _job_build).
  4. build_rig_chain на реальном FBX: kinefx-цепь, joints >= 25, bonedeform без ошибок.
  5. Повторный build_rig_chain: created == 0, цепь не дублируется.

Работа идёт в /stage и /obj/__xport_job_test*; чужие ноды и сцены не трогаются.
"""

import json
import os
import shutil
import sys
import tempfile

try:
    import hou
except ImportError:
    sys.exit("Это hython: запускай hython work/tests/job_build_headless.py, не py")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HDA = os.path.join(ROOT, "h2b_exporter.hdalc")
NODE_TYPE = "h2b::exporter::2.0"
TEST_NODE = "__xport_job_test"
TEST_GEO = "__xport_job_test_rig"
SRC_A = "__xport_job_src_a"
SRC_B = "__xport_job_src_b"
FBX = os.environ.get("XPORT_DEMO_FBX", "")  # путь к демо-FBX задаётся окружением

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  " + detail) if detail and not ok else ""))


def cleanup():
    for path in (os.path.join("/", "obj", TEST_GEO),
                 "/obj/" + SRC_A, "/obj/" + SRC_B):
        node = hou.node(path)
        if node is not None:
            node.destroy()
    stage = hou.node("/stage")
    if stage is not None:
        for name in (TEST_NODE, "characters", "cgv", "characters_cm",
                     "b2h_mat_shared", "b2h_playback_expand",
                     "b2h_playback_bake", "b2h_playback_display"):
            node = stage.node(name)
            if node is not None:
                node.destroy()
        for child in list(stage.children()):
            if child.type().name() in ("componentgeometry",
                                       "componentgeometryvariants",
                                       "componentoutput"):
                child.destroy()


def write_job(folder, payload):
    job_id = payload.get("job_id") or "job-test"
    path = os.path.join(folder, "job.json")
    payload.setdefault("protocol", 1)
    payload.setdefault("job_id", job_id)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    status_path = os.path.join(folder, "status.json")
    if os.path.isfile(status_path):
        os.remove(status_path)
    return path, status_path


def run_job_file(node, path, status_path):
    node.parm("jobfile").set(path.replace("\\", "/"))
    node.parm("runjob").pressButton()
    if not os.path.isfile(status_path):
        return None
    with open(status_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main():
    tmp = tempfile.mkdtemp(prefix="xport_job_test_")
    cleanup()

    if not os.path.isfile(HDA):
        print("FAIL  HDA не найден: %s" % HDA)
        return 2
    hou.hda.installFile(HDA)
    node_type = hou.nodeType(hou.lopNodeTypeCategory(), NODE_TYPE)
    stage = hou.node("/stage")
    if stage is None:
        stage = hou.node("/").createNode("stage", "stage")
    node = stage.node(TEST_NODE)
    if node is not None:
        node.destroy()
    node = stage.createNode(NODE_TYPE, TEST_NODE)
    check("0. стенд: тип ноды и нода в /stage",
          node_type is not None and node.type().name() == NODE_TYPE)

    obj = hou.node("/obj")
    for name in (SRC_A, SRC_B):
        old = obj.node(name)
        if old is not None:
            old.destroy()
        geo = obj.createNode("geo", name)
        box = geo.createNode("box", "box1")
        box.parm("scale").set(0.5 if name == SRC_A else 1.0)
        box.setDisplayFlag(True)

    build_job = {
        "action": "build",
        "objects": [
            {"name": "body", "sop": "/obj/" + SRC_A},
            {"name": "prop", "sop": "/obj/" + SRC_B},
        ],
        "options": {"rootprim": "/characters"},
    }
    folder = os.path.join(tmp, "build")
    os.makedirs(folder, exist_ok=True)
    path, status_path = write_job(folder, dict(build_job))
    status = run_job_file(node, path, status_path)
    cout = hou.node(status["outputs"].get("cout", "")) if status else None
    cgv = hou.node(status["outputs"].get("cgv", "")) if status else None
    cgeos = [c for c in stage.children()
             if c.type().name() == "componentgeometry"]
    check("1. build: сеть и cook",
          status and status.get("ok")
          and cout is not None and cout.type().name() == "componentoutput"
          and cgv is not None and len([i for i in cgv.inputs() if i]) == 2
          and len(cgeos) == 2,
          str(status and (status.get("errors") or status.get("warnings"))))

    path, status_path = write_job(folder, dict(build_job))
    status2 = run_job_file(node, path, status_path)
    # identity у hou.Node не стабильна: повторная проводка не должна
    # дописывать входы cgv (грабля v0.9.8, поймана живой приёмкой 11.12)
    check("2. build повторно: без дублей",
          status2 and status2.get("ok") and status2.get("created") == 0
          and len([c for c in stage.children()
                   if c.type().name() == "componentgeometry"]) == 2
          and len([i for i in cgv.inputs() if i]) == 2,
          str(status2 and (status2.get("created"), status2.get("errors"),
                           len([i for i in cgv.inputs() if i]))))

    bare = {"action": "build",
            "objects": [{"name": "body", "sop": "/obj/" + SRC_A}]}
    path, status_path = write_job(folder, bare)
    status3 = run_job_file(node, path, status_path)
    errors3 = (status3 or {}).get("errors") or []
    check("3. build без options: работает или понятная ошибка, не TypeError",
          status3 and (status3.get("ok") or errors3)
          and not any("unhashable" in str(e) for e in errors3)
          and not any("{{}}" in str(e) for e in errors3),
          str(errors3))

    if not os.path.isfile(FBX):
        check("4. build_rig_chain на FBX", False, "нет FBX: %s" % FBX)
    else:
        rig_net = obj.node(TEST_GEO)
        if rig_net is None:
            rig_net = obj.createNode("geo", TEST_GEO)
        rig_job = {"action": "build_rig_chain",
                   "payload": FBX,
                   "container": "/obj/" + TEST_GEO}
        folder = os.path.join(tmp, "rig")
        os.makedirs(folder, exist_ok=True)
        path, status_path = write_job(folder, dict(rig_job))
        status4 = run_job_file(node, path, status_path)
        outp = (status4 or {}).get("outputs") or {}
        check("4. build_rig_chain на FBX",
              status4 and status4.get("ok")
              and outp.get("joints", 0) >= 25
              and outp.get("bonedeform")
              and hou.node(outp["bonedeform"]) is not None,
              str(status4 and (status4.get("errors"), outp.get("joints"))))

        path, status_path = write_job(folder, dict(rig_job))
        status5 = run_job_file(node, path, status_path)
        check("5. build_rig_chain повторно: без дублей",
              status5 and status5.get("ok") and status5.get("created") == 0,
              str(status5 and (status5.get("created"), status5.get("errors"))))

    if not os.path.isfile(FBX):
        check("6. build с payload: внутренности cgeo", False,
              "нет FBX: %s" % FBX)
    else:
        pay_job = {"action": "build",
                   "objects": [{"name": "pay_char", "sop": "",
                                "payload": FBX, "reduce": 25.0}],
                   "options": {"rootprim": "/characters_pay"}}
        folder = os.path.join(tmp, "payload")
        os.makedirs(folder, exist_ok=True)
        path, status_path = write_job(folder, dict(pay_job))
        status6 = run_job_file(node, path, status_path)
        cgeo = stage.node("pay_char")
        geo = cgeo.node("sopnet/geo") if cgeo is not None else None
        has = bool(geo and geo.node("file1") and geo.node("xform_units")
                   and geo.node("polyreduce1"))
        cooked = False
        if cgeo is not None:
            try:
                cgeo.cook(force=True)
                cooked = not cgeo.errors()
            except Exception:
                cooked = False
        check("6. build с payload: внутренности cgeo",
              status6 and status6.get("ok") and has and cooked,
              str(status6 and (status6.get("errors"), has, cooked)))

    mat_job = {"action": "build",
               "objects": [{"name": "mat_char", "sop": ""}],
               "materials": [{"name": "shared_mat"}],
               "options": {"rootprim": "/characters"}}
    folder = os.path.join(tmp, "materials")
    os.makedirs(folder, exist_ok=True)
    path, status_path = write_job(folder, dict(mat_job))
    status7 = run_job_file(node, path, status_path)
    lib = stage.node("b2h_mat_shared")
    cm = stage.node("characters_cm")
    cout = stage.node("characters")
    ok_mats = bool(
        status7 and status7.get("ok")
        and lib is not None and lib.node("shared_mat") is not None
        and cm is not None and cout is not None
        and cm.input(0) is not None
        and cm.input(0).type().name() == "componentgeometryvariants"
        and cm.input(1) is not None
        and cm.input(1).path() == lib.path()
        and cout.input(0) is not None
        and cout.input(0).path() == cm.path())
    check("7. build: схема материалов A (library + cm)",
          ok_mats,
          str(status7 and (status7.get("errors"),
                           lib is not None, cm is not None)))

    cgv_node = stage.node("cgv") or stage.node("componentgeometryvariants1")
    laid_out = bool(
        (cgv_node is None or abs(cgv_node.position()[1] + 2.5) < 1e-6)
        and (cout is None or abs(cout.position()[1] + 7.5) < 1e-6))
    check("8. build: раскладка (cgv под, cout внизу)",
          laid_out,
          str((cgv_node.position() if cgv_node else None,
               cout.position() if cout else None)))

    pb_dir = os.path.join(tmp, "playback")
    os.makedirs(pb_dir, exist_ok=True)
    pb_job = {"action": "playback", "out_dir": pb_dir,
              "rootprim": "/characters"}
    pb_folder = os.path.join(tmp, "pbjob")
    os.makedirs(pb_folder, exist_ok=True)
    path, status_path = write_job(pb_folder, dict(pb_job))
    status9 = run_job_file(node, path, status_path)
    bake = os.path.join(pb_dir, "baked_playback.usd")
    disp = stage.node("b2h_playback_display")
    check("9. playback: expand -> bake -> display",
          status9 and status9.get("ok") and os.path.isfile(bake)
          and disp is not None and disp.isDisplayFlagSet(),
          str(status9 and (status9.get("errors"),
                           os.path.isfile(bake),
                           disp is not None)))

    matb_job = {"action": "build",
                "objects": [{"name": "sb_a", "sop": "",
                             "mats": ["book_mat"]},
                            {"name": "sb_b", "sop": "",
                             "mats": ["crate_mat"]}],
                "materials": [{"name": "book_mat"}, {"name": "crate_mat"}],
                "options": {"rootprim": "/characters"}}
    folder = os.path.join(tmp, "materials_b")
    os.makedirs(folder, exist_ok=True)
    path, status_path = write_job(folder, dict(matb_job))
    status10 = run_job_file(node, path, status_path)
    lib_a = stage.node("b2h_mat_sb_a")
    lib_b = stage.node("b2h_mat_sb_b")
    cm_a = stage.node("sb_a_cm")
    cm_b = stage.node("sb_b_cm")
    cout_b = stage.node("characters")
    cgv_b = hou.node((status10 or {}).get("outputs", {}).get("cgv", ""))
    heads = [i for i in (cgv_b.inputs() if cgv_b else []) if i]
    ok_matb = bool(
        status10 and status10.get("ok")
        and (status10.get("outputs") or {}).get("materials") == "B"
        and lib_a is not None and lib_a.node("book_mat") is not None
        and lib_b is not None and lib_b.node("crate_mat") is not None
        and cm_a is not None and cm_b is not None
        and cm_a.input(1) is not None
        and cm_a.input(1).path() == lib_a.path()
        and cm_b.input(1) is not None
        and cm_b.input(1).path() == lib_b.path()
        and any(h.path() == cm_a.path() for h in heads)
        and any(h.path() == cm_b.path() for h in heads)
        and cout_b is not None and cout_b.input(0) is not None
        and cout_b.input(0).path() == cgv_b.path())
    check("10. build: схема материалов B (library и cm на ветку)",
          ok_matb,
          str(status10 and (status10.get("errors"),
                            status10.get("outputs", {}).get("materials"),
                            [h.name() for h in heads])))

    path, status_path = write_job(folder, dict(matb_job))
    status11 = run_job_file(node, path, status_path)
    check("11. схема B повторно: без дублей",
          status11 and status11.get("ok") and status11.get("created") == 0,
          str(status11 and (status11.get("created"),
                            status11.get("errors"))))

    passed = len([r for r in results if r[1]])
    print("\n%d/%d passed" % (passed, len(results)))
    cleanup()
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
