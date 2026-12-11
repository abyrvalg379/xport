bl_info = {
    "name": "XPORT",
    "author": "Narodnaya versiya",
    "version": (0, 9, 9),
    "blender": (4, 2, 0),
    "category": "Import-Export",
    "description": "Blender-Houdini bridge. B2H: live rig export (rest pose / animated), meshes, curves, empties, cameras, lights; H2B: round-trip meshes with materials/textures, lights, cameras; standalone USD assets. Neutral internal naming (b2h_/h2b_/bridge_) - brand lives in brand.py only.",
}

import bpy
import os
from typing import Any, Dict
from bpy.app.handlers import persistent

from . import brand
from . import b2h_op, bridge_ui, bridge_connection

from .bridge_props import BridgeProps
from .bridge_connection import ServerReset, BridgeServer


# Registration
classes = [
    bridge_ui.BridgePanel,
    bridge_ui.ExplodedView_Panel,
    bridge_ui.Settings_Export_Panel,
    bridge_ui.BRIDGE_OT_connection_label,
    bridge_ui.BRIDGE_OT_push_selection,
    ServerReset,
    BridgeProps,
]
classes.extend(b2h_op.classes)


@persistent
def on_file_load(dummy):
    # Clear connection state on file load
    if bpy.context.scene.get('bridge'):
        bpy.context.scene.bridge.houdini_connected = False


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.bridge = bpy.props.PointerProperty(type=BridgeProps)
    bpy.types.WindowManager.progress = bpy.props.FloatProperty()

    bpy.app.handlers.load_post.append(on_file_load)

    BridgeServer.start_server()

    # auto-connect to Houdini's hrpyc bridge (background timer)
    bpy.app.timers.register(bridge_connection.autoconnect_tick,
                            first_interval=2.0, persistent=True)

    print("__file__:", __file__)
    print("dirname(__file__):", os.path.dirname(__file__))


def unregister():
    BridgeServer.stop_server()
    if bpy.app.timers.is_registered(bridge_connection.autoconnect_tick):
        bpy.app.timers.unregister(bridge_connection.autoconnect_tick)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    bpy.app.handlers.load_post.remove(on_file_load)

    # Delete custom properties
    del bpy.types.Scene.bridge
    del bpy.types.WindowManager.progress
     