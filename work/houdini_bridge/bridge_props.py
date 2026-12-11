# type: ignore

import bpy
from .bridge_ui import update_exploded_scale

class BridgeProps(bpy.types.PropertyGroup):
    """
    Grouped properties for the scene context of the bridge
    """

    
    empty_type: bpy.props.EnumProperty(
        name="Empty Type",
        items=[
            ('POINTS', "As Points", "Export empties as sop points in a geometry node"),
            ('NULLS', "As Object Nulls", "Export empties as Object level nulls"),
        ],
        default='NULLS'
    )

    camera_type: bpy.props.EnumProperty(
        name="Camera Type",
        items=[
            ('OBJ', "/obj", "Export camera to /obj context"),
            ('SOLARIS', "/stage", "Export camera to /stage context"),
        ],
        default='OBJ'
    )
    
    mesh_type: bpy.props.EnumProperty(
        name="Mesh Type",
        items=[
            ('MESH', "Merged", "Export all objects and merge them in one geometry node"),
            ('MESHES', "Individually", "Export every object in a different geometry node"),
        ],
        default='MESH'
    )

    curve_type: bpy.props.EnumProperty(
        name="Curve Type",
        items=[
            ('CURVE', "Merged", "Export all curves and merge them in one geometry node"),
            ('CURVES', "Individually", "Export every curve in a different geometry node"),
        ],
        default='CURVE'
    )

    export_animation: bpy.props.BoolProperty(
        name="Export Animation",
        description="Export all frames in the render frame range, rather than only the current frame",
        default=False,
    )

    # ── collapse-флаги секций инспектора выделения ──
    ui_open_rig: bpy.props.BoolProperty(default=True)
    ui_open_mesh: bpy.props.BoolProperty(default=True)
    ui_open_empty: bpy.props.BoolProperty(default=False)
    ui_open_curve: bpy.props.BoolProperty(default=False)
    ui_open_light: bpy.props.BoolProperty(default=False)
    ui_open_cam: bpy.props.BoolProperty(default=False)

    export_live_rig: bpy.props.BoolProperty(
        name="Rest Pose Rig",
        description="Export armatures in rest/bind pose as a single static frame: Houdini gets "
                    "a posable kinefx skeleton with skin weights, NO baked animation "
                    "(animate it there). Overrides the Animation toggle for armature FBX",
        default=False,
    )

    usd_stride: bpy.props.IntProperty(
        name="Sample every N frames",
        description="Animated asset: keep a time sample every Nth frame "
                    "(viewers interpolate between them). 1 = every frame "
                    "(studio default). 2 = half the file size and faster "
                    "delivery, fine for slow motion like walk cycles",
        default=1, min=1, max=10,
    )

    playback_primpattern: bpy.props.StringProperty(
        name="Playback root prim",
        description="Прим, под которым лежат geo-варианты: Explore Variants "
                    "в пресете Component Demo раскладывает их рядом. "
                    "Меняй, если персонажи собраны не под /characters",
        default="/characters",
    )
    
    
    set_frame_range: bpy.props.BoolProperty(
        name="Set frame range",
        description="Set Houdini's play range to match this scene's start and end frames",
        default=False,
    )
    
    switch_to_houdini: bpy.props.BoolProperty(
        name="Switch to Houdinis",
        description="Automatically \'jump\' to Houdini on export",
        default=True,
    )
    
    sync_viewport: bpy.props.BoolProperty(
        name="Sync viewport",
        description="Match Houdini's viewport perspective from Blender's viewport",
        default=True,
    )
    
    new_version: bpy.props.BoolProperty(
        name="Export new version",
        description="Export a new version of the object instead of updating existing one",
        default=False,
    )

    export_materials: bpy.props.BoolProperty(
        name="Export materials",
        description="Export materials by their name, this is how the bridge will reference them if you import the objects back",
        default=True,
    )

    use_job_build: bpy.props.BoolProperty(
        name="Build graph in HDA (job)",
        description="Собрать каркас /stage (cgeo/cgv/componentoutput) в ноде h2b::exporter::2.0 по job-протоколу вместо аддона. При ошибке — откат на старую сборку",
        default=True,
    )

    export_context: bpy.props.EnumProperty(
        name="Export context",
        description="Where to place the imported objects in Houdini",
        items=[
            ('OBJ', "SOP (/obj)", "Create geometry networks in /obj"),
            ('STAGE', "LOP (/stage)", "Also import the geometry into /stage via SOP Import LOPs"),
        ],
        default='STAGE'
    )

    # compat (0.6.1): пресет экспорта = ВЫБОР ДЕРЕВА НОД, которое строится
    # в /stage. COMPONENT — текущий компонентный билдер (cgeo→cm→cgv→cout).
    # Будущие пресеты: новая строка items + своя ветка в диспетчере
    # process_export (b2h_op.py, блок «пресеты экспорта»); код COMPONENT
    # при этом не трогается.
    export_preset: bpy.props.EnumProperty(
        name="Export preset",
        description="Какое дерево нод строится в /stage при экспорте",
        items=[
            ('COMPONENT', "Component",
             "USD Component Builder: cgeo → cm → cgv → cout "
             "(текущее дерево, DEV_MANUAL §1.6)"),
            ('COMPONENT_DEMO', "Component Demo",
             "Component + ветка проигрывания: все geo-варианты видимы "
             "разом (Explore Variants), анимация запечена в USD — "
             "вьюпорт играет без тормозов"),
            ('BAKED', "Baked",
             "Запечённая анимация: кеш/ключи в компонент-билдере "
             "(формат — FBX или Alembic, DEV_MANUAL §1.7)"),
        ],
        default='COMPONENT',
    )

    # BAKED (0.7.0): формат пейлоада запечённой анимации. FBX — скелет с
    # запечёнными ключами (kinefx-цепь) / трансформ-ключи; Alembic —
    # evaluated-геометрия по кадрам (истинный кеш). Ветка диспетчера
    # process_export (b2h_op.py) и export_baked_payloads (b2h_export.py).
    baked_format: bpy.props.EnumProperty(
        name="Baked format",
        description="Формат пейлоада запечённой анимации",
        items=[
            ('FBX', "FBX",
             "Скелет с запечёнными ключами на костях; деформ-анимация "
             "нескелетных мешей не переносится (для неё — Alembic)"),
            ('ALEMBIC', "Alembic",
             "Кеш геометрии по кадрам: скин, модификаторы и трансформы "
             "запечены в точки (File SOP играет из коробки)"),
        ],
        default='FBX',
    )

    asset_binary: bpy.props.BoolProperty(
        name="Also save binary .usd",
        description="After Export Asset USD, also write a binary crate "
                    "version. STAGE route: flattened <asset>.usdc — "
                    "working format usdc + textures/ (skipped when the "
                    "asset has multiple geo variants: flatten bakes the "
                    "active one). SOP route: binary twin asset.usd",
        default=False,
    )
    asset_usdz: bpy.props.BoolProperty(
        name="Also write transport .usdz",
        description="After Export Asset USD, package the asset into a "
                    "single .usdz (UsdUtils.CreateNewUsdzPackage): all "
                    "layers and textures inside, geo variants preserved",
        default=False,
    )
    
    
    # Export Progress Props
    is_exporting: bpy.props.BoolProperty(
        name="Is Exporting",
        default=False,
    )
    export_progress: bpy.props.FloatProperty(
        name="Export Progress",
        default=0.0,
        min=0.0,
        max=1.0,
        subtype='PERCENTAGE'
    )
    export_message: bpy.props.StringProperty(
        name="Export Message",
        default="Exporting...",
    )
    
        
    houdini_connected: bpy.props.BoolProperty(
        name="Is Houdini Connected",
        default=False,
    )

    houdini_exepath: bpy.props.StringProperty(
        name="Exe path",
        default="",
        #subtype="FILE_PATH",
    )
    
    houdini_exename: bpy.props.StringProperty(
        name="Exe name",
        default="",
    )
    
    houdini_exefullname: bpy.props.StringProperty(
        name="Exe full name",
        default="",
    )

    houdini_version: bpy.props.StringProperty(
        name="Houdini Version",
        default="",
    )
    
    houdini_fullversion: bpy.props.StringProperty(
        name="Houdini Full Version",
        default="",
    )

    houdini_hippath: bpy.props.StringProperty(
        name="Houdini hip path",
        description="Path of the .hip file open in the connected Houdini",
        default="",
    )
    
    houdini_pythonpath: bpy.props.StringProperty(
        name="Houdini Python Path",
        default="",
    )
    
    houdini_pythonlibpath: bpy.props.StringProperty(
        name="Houdini Python Lib Path",
        default="",
    )

    exploded_scale: bpy.props.FloatProperty(
        name="Exploded Scale",
        default=0.0,
        min=0.0,
        max=2,
        subtype='FACTOR',
        update=update_exploded_scale
    )

    