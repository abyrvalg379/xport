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

P2.3 (variant set lod поверх payload):
  10. author_lod_variants авторит вариант-сет lod (render/proxy/sim),
      выбор по умолчанию render; композ при render не меняется.
  12. lod=proxy: ветки geo/render и geo/proxy меняются purpose местами.
  13. Материал резолвится на активном (редуцированном) меше.
  14. Активный в lod=proxy меш редуцирован (точек меньше полного).
  15. lod=sim: render -> guide, simproxy -> render.
  16. Повторный прогон идемпотентен.
  17. Выбор lod на референс-приме в сцене композится через референс.
"""
import os
import shutil
import sys
import tempfile

try:
    import hou  # noqa: F401
except ImportError:
    sys.exit("Это hython: запускай hython work/tests/p2_usd_headless.py, не py")

from pxr import Usd, UsdGeom, UsdShade  # noqa: E402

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

    # --- P2.3: variant set lod поверх payload ---
    changed_lod = p2.author_lod_variants(root, warnings=warns)
    stage = Usd.Stage.Open(root)
    prim = stage.GetDefaultPrim()
    vsets = prim.GetVariantSets()
    has = (vsets.HasVariantSet('lod')
           and sorted(vsets.GetVariantSet('lod').GetVariantNames())
           == ['proxy', 'render', 'sim'])
    check("10. вариант-сет lod авторизован (render/proxy/sim, выбор render)",
          changed_lod == 1 and has
          and vsets.GetVariantSelection('lod') == 'render',
          str((changed_lod, has, warns)))

    def lod_purposes(name):
        vsets.SetSelection('lod', name)
        out = {}
        for rel in ('geo/render', 'geo/proxy', 'simproxy'):
            sub = stage.GetPrimAtPath('/characters/' + rel)
            out[rel] = (UsdGeom.Imageable(sub).ComputePurpose()
                        if sub else None)
        return out

    base = lod_purposes('render')
    check("11. lod=render не меняет композ (render/proxy/guide на местах)",
          base == {'geo/render': 'render', 'geo/proxy': 'proxy',
                   'simproxy': 'guide'}, str(base))
    pr_proxy = lod_purposes('proxy')
    check("12. lod=proxy: render<->proxy меняются purpose местами",
          pr_proxy['geo/render'] == 'proxy' and pr_proxy['geo/proxy'] == 'render'
          and pr_proxy['simproxy'] == 'guide', str(pr_proxy))

    mesh = stage.GetPrimAtPath('/characters/geo/proxy/bomjvalera_01')
    bound = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
    check("13. lod=proxy: материал резолвится на активном меше",
          bound is not None
          and str(bound.GetPath()) == '/characters/mtl/bomjvalera_mat',
          str(bound.GetPath() if bound else None))
    full = stage.GetPrimAtPath('/characters/geo/render/bomjvalera_01')
    # анимированные меши без default-сэмпла: Get() без времени = None
    def npts(prim):
        attr = prim.GetAttribute('points')
        ts = attr.GetTimeSamples()
        return len(attr.Get(ts[0])) if ts else 0
    n_full, n_red = npts(full), npts(mesh)
    check("14. активный в lod=proxy меш редуцирован (точек меньше)",
          0 < n_red < n_full, "%d vs %d" % (n_red, n_full))

    pr_sim = lod_purposes('sim')
    check("15. lod=sim: render->guide, simproxy->render",
          pr_sim['geo/render'] == 'guide' and pr_sim['simproxy'] == 'render'
          and pr_sim['geo/proxy'] == 'proxy', str(pr_sim))
    # слой в процессе общий для всех стадий — возвращаем файловое состояние
    vsets.SetSelection('lod', 'render')

    changed_lod2 = p2.author_lod_variants(root, warnings=[])
    check("16. повторный lod идемпотентен", changed_lod2 == 0, str(changed_lod2))
    problems, notes = p2.check_lod_variants(root)
    check("17. check_lod_variants чист", not problems, str((problems, notes)))

    scene2 = os.path.join(tmp, 'crowd_lod.usda')
    with open(scene2, 'w', encoding='utf-8') as fh:
        fh.write(SCENE)
    st4 = Usd.Stage.Open(scene2)
    ref = st4.GetPrimAtPath('/crowd/man_01')
    ref.GetVariantSets().SetSelection('lod', 'proxy')
    pur = UsdGeom.Imageable(
        st4.GetPrimAtPath('/crowd/man_01/geo/render')).ComputePurpose()
    check("18. выбор lod=proxy на референсе композится через референс",
          pur == 'proxy', str(pur))

    passed = len([r for r in results if r[1]])
    print("\n%d/%d passed" % (passed, len(results)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
