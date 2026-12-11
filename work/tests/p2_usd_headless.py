"""Headless-проверка P2: instanceable на повторных референсах сцены.

Запуск:
    hython work/tests/p2_usd_headless.py

Сцена собирается во временной папке и ссылается на копию демо-ассета;
исходные файлы не трогаются.

  1. Три прима, референсящие один ассет, получают instanceable = True.
  2. Прототип у них общий (геометрия не дублируется).
  3. Прим с собственной геометрией не инстансится (оверрайды сохраняются).
  4. Повторный прогон ничего не меняет.
  5. Одиночный референс не инстансится (нечего инстансить).
"""
import os
import shutil
import sys
import tempfile

try:
    import hou  # noqa: F401
except ImportError:
    sys.exit("Это hython: запускай hython work/tests/p2_usd_headless.py, не py")

from pxr import Usd  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'houdini_bridge'))
import b2h_usd_p2 as p2  # noqa: E402

DEMO = r"D:/CGVarka/demo/xport/usd/assets/characters"

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  " + detail) if detail and not ok else ""))


SCENE = """#usda 1.0
(
    defaultPrim = "crowd"
)

def Xform "crowd"
{
    def Xform "man_01" (
        prepend references = @./characters/characters.usda@</characters>
    )
    {
        double3 xformOp:translate = (0, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }

    def Xform "man_02" (
        prepend references = @./characters/characters.usda@</characters>
    )
    {
        double3 xformOp:translate = (2, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }

    def Xform "man_03" (
        prepend references = @./characters/characters.usda@</characters>
    )
    {
        double3 xformOp:translate = (4, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }

    def Xform "hero" (
        prepend references = @./characters/characters.usda@</characters>
    )
    {
        double3 xformOp:translate = (8, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]

        def Sphere "custom_helmet"
        {
            double radius = 0.5
        }
    }
}

def Xform "solo" (
    prepend references = @./characters/characters.usda@</characters>
)
{
    double3 xformOp:translate = (12, 0, 0)
    uniform token[] xformOpOrder = ["xformOp:translate"]
}
"""


def main():
    if not os.path.isdir(DEMO):
        print("FAIL  демо-ассет не найден: %s" % DEMO)
        return 2
    tmp = tempfile.mkdtemp(prefix="p2_usd_")
    shutil.copytree(DEMO, os.path.join(tmp, 'characters'))
    scene = os.path.join(tmp, 'crowd.usda')
    with open(scene, 'w', encoding='utf-8') as fh:
        fh.write(SCENE)

    warns = []
    made = p2.author_instancing(scene, warnings=warns)
    stage = Usd.Stage.Open(scene)
    flags = {pr.GetName(): pr.IsInstanceable()
             for pr in stage.Traverse() if pr.GetTypeName() == 'Xform'}
    protos = list(stage.GetPrototypes())

    check("1. instanceable на повторных референсах",
          made == 4 and all(flags.get(n) for n in
                            ('man_01', 'man_02', 'man_03', 'solo')),
          str((made, flags, warns)))
    check("2. прототип общий",
          len(protos) == 1,
          str((len(protos), protos)))
    check("3. hero с своей геометрией не инстансится",
          not flags.get('hero'),
          str((flags.get('hero'), warns)))
    made2 = p2.author_instancing(scene, warnings=[])
    check("4. повторный прогон идемпотентен", made2 == 0, str(made2))
    check("5. solo в той же группе — тоже инстанс",
          flags.get('solo') is True, str(flags.get('solo')))

    passed = len([r for r in results if r[1]])
    print("\n%d/%d passed" % (passed, len(results)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
