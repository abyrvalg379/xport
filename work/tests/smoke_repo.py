"""Статический смоук репозитория XPORT (без Blender/Houdini).

Проверяет то, что должно быть верно в любом окружении:
структуру публикации, синтаксис всех модулей аддона, метаданные bl_info,
отсутствие бинарных релизов и личных путей.

Запуск: python work/tests/smoke_repo.py
Код возврата: 0 — всё прошло, 1 — есть падения.
"""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ADDON = os.path.join(ROOT, "work", "houdini_bridge")
TESTS = os.path.join(ROOT, "work", "tests")
DOCS = os.path.join(ROOT, "work", "docs")

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  " + detail) if detail and not ok else ""))


def read(path):
    with open(path, encoding="utf-8", errors="ignore") as fh:
        return fh.read()


def tracked():
    """Список файлов репозитория: git ls-files, иначе обход без .git."""
    try:
        import subprocess
        out = subprocess.run(["git", "-C", ROOT, "ls-files"],
                             capture_output=True, text=True, timeout=30)
        if out.returncode == 0 and out.stdout.strip():
            return [p.strip() for p in out.stdout.splitlines() if p.strip()]
    except Exception:
        pass
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for name in filenames:
            files.append(os.path.relpath(os.path.join(dirpath, name), ROOT))
    return files


def test_files():
    required = [
        "README.md", "README.ru.md", "LICENSE", "NOTICE.md", "ROADMAP.md",
        ".gitignore", ".gitattributes",
        os.path.join("work", "houdini_bridge", "__init__.py"),
        os.path.join("work", "houdini_bridge", "bridge_ui.py"),
        os.path.join("work", "houdini_bridge", "bridge_job.py"),
        os.path.join("work", "houdini_bridge", "b2h_export.py"),
        os.path.join("work", "houdini_bridge", "h2b_import.py"),
        os.path.join("work", "docs", "XPORT_Manual_RU.pdf"),
        os.path.join("work", "docs", "XPORT_Manual_RU.docx"),
    ]
    missing = [p for p in required if not os.path.isfile(os.path.join(ROOT, p))]
    check("структура: обязательные файлы", not missing, ", ".join(missing))


def test_compile():
    bad = []
    count = 0
    for base in (ADDON, TESTS):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in filenames:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                count += 1
                try:
                    compile(read(path), path, "exec")
                except SyntaxError as exc:
                    bad.append("%s: %s" % (os.path.relpath(path, ROOT), exc))
    check("синтаксис: %d модулей" % count, not bad, "; ".join(bad[:3]))


def test_bl_info():
    src = read(os.path.join(ADDON, "__init__.py"))
    tree = ast.parse(src)
    info = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if getattr(target, "id", "") == "bl_info":
                    info = node.value
    ok = False
    version = ""
    if isinstance(info, ast.Dict):
        for key, value in zip(info.keys, info.values):
            k = getattr(key, "value", getattr(key, "s", ""))
            if k == "version" and isinstance(value, ast.Tuple):
                version = ".".join(str(getattr(e, "value", "?")) for e in value.elts)
                ok = len(value.elts) >= 3
            if k == "name" and isinstance(value, ast.Constant):
                ok = ok and bool(value.value)
    check("bl_info: name + version %s" % version, ok)


def test_no_binaries():
    bad = [p for p in tracked() if p.lower().endswith((".zip", ".hdalc"))]
    check("релизные бинарники не закоммичены", not bad, ", ".join(bad[:3]))


def test_no_personal_paths():
    pattern = re.compile(r"[A-Za-z]:[\\/](?:Users[\\/](?!<)|AI[\\/]ZCode)")
    bad = []
    for rel in tracked():
        if not rel.endswith((".md", ".py", ".json", ".txt", ".gitignore")):
            continue
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path):
            continue
        for lineno, line in enumerate(read(path).splitlines(), 1):
            if pattern.search(line):
                bad.append("%s:%d" % (rel, lineno))
    check("нет личных путей", not bad, ", ".join(bad[:3]))


def test_readme_links():
    en = read(os.path.join(ROOT, "README.md"))
    ru = read(os.path.join(ROOT, "README.ru.md"))
    check("README: перекрёстные ссылки",
          "README.ru.md" in en and "README.md" in ru)


def test_license_notice():
    lic = read(os.path.join(ROOT, "LICENSE"))
    notice = read(os.path.join(ROOT, "NOTICE.md"))
    check("лицензия: GPL-3.0",
          "GNU GENERAL PUBLIC LICENSE" in lic and "Version 3" in lic)
    check("NOTICE: ссылка на LICENSE и psutil",
          "LICENSE" in notice and "psutil" in notice)


def main():
    print("XPORT repo smoke: %s" % ROOT)
    test_files()
    test_compile()
    test_bl_info()
    test_no_binaries()
    test_no_personal_paths()
    test_readme_links()
    test_license_notice()
    failed = [r for r in results if not r[1]]
    print("\n%d/%d passed" % (len(results) - len(failed), len(results)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
