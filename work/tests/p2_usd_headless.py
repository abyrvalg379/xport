"""Headless-проверка P2: collection binding и instanceable-референсы.

Запуск:
    hython work/tests/p2_usd_headless.py

Работает на копии демо-ассета во временной папке; исходные файлы не трогаются.

  1. author_collection_binding создаёт коллекцию и отношение привязки.
  2. Формат совпадает с эталоном Houdini Assign Material (Collection based):
     apiSchema CollectionAPI:all, includes — relationship, expansionRule
     expandPrims.
  3. Цели отношения: [<scope>.collection:all, <material>], strength читается.
  4. Повторный прогон идемпотентен.
  5. После удаления прямого material:binding материал всё ещё резолвится
     у меша через коллекцию — это и есть проверка работоспособности.
  6. author_instancing ставит instanceable=True на повторные референсы.
"""
import os
import shutil
import sys
import tempfile

try:
    import hou  # noqa: F401
except ImportError:
    sys.exit("Это hython: запускай hython work/tests/p2_usd_headless.py, не py")

from pxr import Usd, UsdShade  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'houdini_bridge'))
import b2h_usd_p2 as p2  # noqa: E402

DEMO = r"D:/CGVarka/demo/xport/usd/assets/characters"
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
"""

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  " + detail) if detail and not ok else ""))


def main():
    if not os.path.isdir(DEMO):
        print("FAIL  демо-ассет не найден: %s" % DEMO)
        return 2
    tmp = tempfile.mkdtemp(prefix="p2_usd_")
    shutil.copytree(DEMO, os.path.join(tmp, 'characters'))
    root = os.path.join(tmp, 'characters', 'characters.usda')

    warns = []
    changed = p2.author_collection_binding(root, warnings=warns)
    stage = Usd.Stage.Open(root)
    scope = stage.GetPrimAtPath('/characters/geo')
    coll = 'collection:all:includes'
    inc = scope.GetRelationship(coll)
    rule = scope.GetAttribute('collection:all:expansionRule')
    rel = scope.GetRelationship('material:binding:collection:all')
    api = UsdShade.MaterialBindingAPI(scope)
    targets = [str(t) for t in rel.GetTargets()] if rel else []

    check("1. коллекция и привязка авторизованы",
          changed == 1 and 'CollectionAPI:all' in scope.GetAppliedSchemas()
          and rel and len(targets) == 2,
          str((changed, scope.GetAppliedSchemas(), targets, warns)))
    check("2. формат как у Assign Material",
          inc and [str(t) for t in inc.GetTargets()] == ['/characters/geo']
          and rule is not None and rule.Get() == 'expandPrims',
          str((inc is not None,
               [str(t) for t in inc.GetTargets()] if inc else None,
               rule.Get() if rule else None)))
    check("3. цели [коллекция, материал] и strength",
          targets == ['/characters/geo.collection:all',
                      '/characters/mtl/bomjvalera_mat']
          and api.GetMaterialBindingStrength(rel) in
          ('weakerThanDescendants', 'default'),
          str((targets, api.GetMaterialBindingStrength(rel) if rel else None)))

    changed2 = p2.author_collection_binding(root, warnings=[])
    check("4. повторный прогон идемпотентен", changed2 == 0, str(changed2))

    problems, notes = p2.check_binding_strength(root)
    check("5. check_binding_strength чист",
          not problems and any('resolved' in n for n in notes),
          str((problems, notes)))

    # доказываем, что материал приходит именно из коллекции
    stage = Usd.Stage.Open(root)
    scope = stage.GetPrimAtPath('/characters/geo')
    direct = scope.GetRelationship('material:binding')
    if direct:
        direct.SetTargets([])
        stage.GetRootLayer().Save()
    st2 = Usd.Stage.Open(root)
    mesh = st2.GetPrimAtPath('/characters/geo/render/bomjvalera_01')
    bound = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
    check("6. без direct binding меш получает материал из коллекции",
          bound is not None
          and str(bound.GetPath()) == '/characters/mtl/bomjvalera_mat',
          str(bound.GetPath() if bound else None))

    scene = os.path.join(tmp, 'crowd.usda')
    with open(scene, 'w', encoding='utf-8') as fh:
        fh.write(SCENE)
    made = p2.author_instancing(scene, warnings=warns)
    st3 = Usd.Stage.Open(scene)
    flags = {pr.GetName(): pr.IsInstanceable()
             for pr in st3.Traverse() if pr.GetTypeName() == 'Xform'}
    check("7. instanceable на повторных референсах",
          made == 3 and all(flags.get(n) for n in
                            ('man_01', 'man_02', 'man_03')),
          str((made, flags, warns)))
    check("8. hero со своей геометрией не инстансится",
          not flags.get('hero'), str(flags.get('hero')))
    made2 = p2.author_instancing(scene, warnings=[])
    check("9. повторный instancing идемпотентен", made2 == 0, str(made2))

    passed = len([r for r in results if r[1]])
    print("\n%d/%d passed" % (passed, len(results)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
