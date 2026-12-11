# -*- coding: utf-8 -*-
"""Job-протокол XPORT: Blender пишет job.json, нода Houdini исполняет.

Нода `h2b::exporter::2.0` получает `mode` и parms `jobfile` / `runjob` /
`jobstatus`. Blender кладёт задание в `<base>/xport/jobs/<job_id>/job.json`,
дёргает ноду и ждёт `status.json` рядом с заданием. Так Houdini-логика
уезжает из аддона в ноду, а аддон остаётся на данных и UI.
"""

import json
import os
import time

NODE_TYPE = 'h2b::exporter::2.0'
NODE_NAME = 'xport_h2b'


def write_job(base_dir, action, job_id=None, pointer=True, **fields):
    """Пишет job.json и возвращает путь к нему.

    pointer=False — не трогать ~/xport_last_job.txt: внутренние задания
    (например, build каркаса при B→H экспорте) не должны подменять
    «последнее задание», которое выполняет Run Job.
    """
    if not job_id:
        job_id = time.strftime('job-%Y%m%d-%H%M%S')
    folder = os.path.join(base_dir, 'xport', 'jobs', job_id)
    os.makedirs(folder, exist_ok=True)
    job = {'protocol': 1, 'job_id': job_id, 'action': action}
    job.update(fields)
    path = os.path.join(folder, 'job.json')
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(job, fh, ensure_ascii=False, indent=2)
    # указатель для ноды Houdini: Run Job без явного пути берёт последнее задание
    if pointer:
        try:
            with open(os.path.expanduser('~/xport_last_job.txt'), 'w',
                      encoding='utf-8') as fh:
                fh.write(path.replace('\\', '/'))
        except Exception:
            pass
    return path


def _ensure_script(job_path):
    # Если ноды с нашим именем нет, берём ЛЮБУЮ ноду того же типа в /stage:
    # второй экземпляр экспортёра в сцене не нужен (поймано живым тестом —
    # в /stage появлялся лишний xport_h2b рядом с exporter1).
    # Job File после запуска возвращается к прежнему значению: иначе Run Job
    # в ноде начинает повторять внутреннее служебное задание (например build)
    # вместо экспорта, на который рассчитывает пользователь.
    return (
        "import hou\n"
        "stage = hou.node('/stage')\n"
        "if stage is None:\n"
        "    stage = hou.node('/').createNode('stage', 'stage')\n"
        "node = stage.node(%r)\n"
        "if node is None:\n"
        "    for _c in stage.children():\n"
        "        if _c.type().name() == %r:\n"
        "            node = _c\n"
        "            break\n"
        "if node is None:\n"
        "    node = stage.createNode(%r, %r)\n"
        "_pf = node.parm('jobfile')\n"
        "_old = _pf.evalAsString() if _pf is not None else ''\n"
        "_pf.set(%r)\n"
        "node.parm('runjob').pressButton()\n"
        "try:\n"
        "    _pf.set(_old)\n"
        "except Exception:\n"
        "    pass\n"
    ) % (NODE_NAME, NODE_TYPE, NODE_TYPE, NODE_NAME,
         str(job_path).replace('\\', '/'))


def run(connection, job_path, timeout=600.0):
    """Запускает задание в ноде и ждёт status.json. Возвращает dict | None."""
    try:
        connection.execute(_ensure_script(job_path))
    except Exception:
        return None
    status_path = os.path.join(os.path.dirname(job_path), 'status.json')
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.isfile(status_path):
            try:
                with open(status_path, 'r', encoding='utf-8') as fh:
                    return json.load(fh)
            except Exception:
                pass
        time.sleep(0.5)
    return None
