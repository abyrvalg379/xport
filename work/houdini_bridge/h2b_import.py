import bpy
import math
import os
import re
from mathutils import Matrix, Vector, Euler

from .bridge_ui import ShowMessageBox
from .b2h_export import remove_fcurve

def set_modifier_input(modifier, identifier, value):
    """Set a Geometry Nodes modifier input by socket identifier (e.g. "Socket_2").

    Blender 5.2+ exposes modifier inputs through modifier.properties.inputs,
    where each socket is an object with a .value attribute. Older versions
    store them as ID properties on the modifier itself.
    """
    props = getattr(modifier, "properties", None)
    if props is not None:
        getattr(props.inputs, identifier).value = value
    else:
        modifier[identifier] = value

def import_usd_stage(command):
    """Импорт flattenstage-USD по команде от ноды (Run Job)."""
    filepath = get(command, 'data.file_path')
    if not filepath or not os.path.isfile(filepath):
        print('BRIDGE import_usd_stage: missing file', filepath)
        return
    old = [ob for ob in bpy.data.objects
           if ob.get('b2h_h2b_usd') == filepath]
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
    before = set(bpy.data.objects)
    bpy.ops.wm.usd_import(filepath=filepath)
    new = [ob for ob in bpy.data.objects if ob not in before]
    for ob in new:
        try:
            ob['b2h_h2b_usd'] = filepath
        except Exception:
            pass
    try:
        bpy.context.scene['b2h_last_import'] = {'kind': 'usd', 'path': filepath}
    except Exception:
        pass
    try:
        if new:
            bpy.ops.object.select_all(action='DESELECT')
            for ob in new:
                ob.select_set(True)
            bpy.context.view_layer.objects.active = new[0]
    except Exception:
        pass
    print('BRIDGE import_usd_stage: %d objects' % len(new))


def import_gltf(command):
    """Импорт персонажей из манифеста glTF по команде от ноды."""
    import json as _json
    manifest = get(command, 'data.manifest')
    if not manifest or not os.path.isfile(manifest):
        print('BRIDGE import_gltf: manifest missing', manifest)
        return
    with open(manifest, 'r', encoding='utf-8') as fh:
        data = _json.load(fh)
    from . import b2h_op
    imported = 0
    for item in data.get('characters', []):
        if not item.get('ok'):
            continue
        path = item.get('file', '')
        if not path or not os.path.isfile(path):
            continue
        try:
            material = b2h_op._h2b_gltf_material(item.get('material'))
            b2h_op._h2b_import_gltf_character(
                item.get('name') or 'character', path, material)
            imported += 1
        except Exception as exc:
            print('BRIDGE import_gltf failed for %s: %r'
                  % (item.get('name'), exc))
    try:
        bpy.context.scene['b2h_last_import'] = {'kind': 'gltf',
                                                'path': manifest,
                                                'count': imported}
    except Exception:
        pass
    try:
        picked = []
        for ob in bpy.data.objects:
            if ob.get('b2h_h2b_gltf'):
                picked.append(ob)
        if picked:
            bpy.ops.object.select_all(action='DESELECT')
            for ob in picked:
                ob.select_set(True)
            bpy.context.view_layer.objects.active = picked[0]
    except Exception:
        pass
    print('BRIDGE import_gltf: %d characters' % imported)


def _dispatch_command(command, command_name, from_server):
        if command_name == 'set_fps':

            fps = get(command, 'data.fps')

            if int(fps) != bpy.context.scene.render.fps:
                bpy.context.scene.render.fps = int(fps)

            bpy.context.scene.render.motion_blur_position = 'START'
        elif command_name == 'set_frame_range':

            play_start = get(command, 'data.playbar.start')
            play_end = get(command, 'data.playbar.end')
            play_current = get(command, 'data.playbar.current')

            anim_start = get(command, 'data.frame_range.start')

            # Set frame range
            bpy.context.scene.frame_start = math.floor(play_start)
            bpy.context.scene.frame_end = math.floor(play_end)

            if play_current < anim_start:
                bpy.context.scene.frame_current = math.floor(anim_start)
            else:
                bpy.context.scene.frame_current = math.floor(play_current)

        elif command_name == 'sync_viewport' and from_server:
            set_viewport(command)

        elif command_name == 'import_mesh':
            import_mesh(command)

        elif command_name == 'import_particles':
            import_particles(command)

        elif command_name == 'import_curves':
            import_curves(command)

        elif command_name == 'import_packed':
            import_packed(command)

        elif command_name == 'import_volume':
            import_volume(command)

        elif command_name == 'import_materials':
            import_materials(command)

        elif command_name == 'import_camera':
            import_camera(command)

        elif command_name == 'import_light':
            import_light(command)

        elif command_name == 'import_usd_stage':
            import_usd_stage(command)

        elif command_name == 'import_gltf':
            import_gltf(command)


def _b2h_uv_name(mat):
    # name of the UV layer on a mesh using this material (usd_import stores
    # the USD 'st' primvar as a UV layer named 'st')
    for ob in bpy.data.objects:
        if ob.type == 'MESH' and mat.name in ob.data.materials:
            for uv in ob.data.uv_layers:
                return uv.name
    return None


def _adopt_uv_names(old_data, new_data):
    """compat (0.5.3): the USD cache names UV layers after the primvar
    ('st'), so a round-trip mesh returns with 'st' where the original had
    its own layer name. Adoption restores the original names — pair by
    index, skip when the layer counts differ (nothing sane to guess)."""
    try:
        if len(old_data.uv_layers) == len(new_data.uv_layers):
            for i, uv in enumerate(new_data.uv_layers):
                old_nm = old_data.uv_layers[i].name
                if uv.name != old_nm:
                    print('b2h: UV layer %r -> %r' % (uv.name, old_nm))
                    uv.name = old_nm
    except Exception:
        pass


def _link_blender_object(obj, frames):
    """Link an object into the scene and keyframe per-frame transforms.
    frames: [[frame, locx, locy, locz, rx, ry, rz], ...] (radians)"""
    if not obj.users_collection:
        bpy.context.scene.collection.objects.link(obj)
    # idempotent re-import: stale keys must not mix with the new track
    if obj.animation_data:
        obj.animation_data_clear()
    for fr in frames:
        f = fr[0]
        obj.location = fr[1:4]
        obj.rotation_euler = fr[4:7]
        obj.keyframe_insert('location', frame=f)
        obj.keyframe_insert('rotation_euler', frame=f)


def import_camera(command):
    d = command.get('data', {})
    name = d.get('name', 'ImportedCamera')
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type == 'CAMERA':
        cam_data = obj.data  # update in place: no .001 duplicates
    else:
        cam_data = bpy.data.cameras.new(name)
        obj = bpy.data.objects.new(name, cam_data)
    cam_data.lens = float(d.get('lens', 50.0))
    cam_data.clip_start = float(d.get('clip_start', 0.1))
    cam_data.clip_end = float(d.get('clip_end', 10000.0))
    _link_blender_object(obj, d.get('frames', []))
    print('import_camera: done', name)


def import_light(command):
    d = command.get('data', {})
    name = d.get('name', 'ImportedLight')
    ltype = {'POINT': 'POINT', 'SUN': 'SUN', 'AREA': 'AREA'}.get(
        d.get('type', 'POINT'), 'POINT')
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type == 'LIGHT':
        ldata = obj.data
        if ldata.type != ltype:
            ldata = bpy.data.lights.new(name, ltype)
            obj.data = ldata
    else:
        ldata = bpy.data.lights.new(name, ltype)
        obj = bpy.data.objects.new(name, ldata)
    ldata.energy = float(d.get('energy', 100.0))
    col = d.get('color')
    if col:
        ldata.color = col[:3]
    if ltype == 'AREA':
        if d.get('size'):
            ldata.size = float(d['size'])
        if d.get('size_y'):
            # USD RectLight height (exporter sends it since 2.4)
            ldata.size_y = float(d['size_y'])
            if abs(ldata.size_y - ldata.size) > 1e-6:
                ldata.shape = 'RECTANGLE'
    if ltype == 'SUN' and d.get('angle'):
        # UsdLux angle is authored in degrees; Blender wants radians
        ldata.angle = math.radians(float(d['angle']))
    _link_blender_object(obj, d.get('frames', []))
    print('import_light: done', name, ltype,
          'energy=%.1f' % ldata.energy)


def _load_image(path):
    """UDIM-aware image load. '<UDIM>' patterns must become TILED images:
    a plain images.load() on the token path creates a broken single-file
    image (the literal file does not exist). Reuses an existing image with
    the same filepath; tiles are auto-detected on reload(). A broken
    non-TILED image found on a token path is replaced, not reused."""
    ap = os.path.normcase(bpy.path.abspath(path))
    for im in list(bpy.data.images):
        if im.filepath and os.path.normcase(bpy.path.abspath(im.filepath)) == ap:
            if '<UDIM>' in path and im.source != 'TILED':
                try:
                    bpy.data.images.remove(im)
                except Exception:
                    pass
                break
            return im
    try:
        if '<UDIM>' in path:
            img = bpy.data.images.new(os.path.basename(path), 4, 4, tiled=True)
            img.filepath = path
            img.reload()
            return img
        return bpy.data.images.load(path, check_existing=True)
    except Exception as e:
        print('import_materials: cannot load image %r: %s' % (path, e))
        return None


def _guess_colorspace(path):
    # No colorspace travels through USD today (contract gap); recover the
    # obvious cases from the filename/extension. Explicit spec['colorspace']
    # (when the stage starts carrying it) always wins over this.
    lp = path.lower()
    if 'acescg' in lp or 'aces-cg' in lp or 'aces_cg' in lp:
        return 'ACEScg'
    if lp.endswith(('.png', '.jpg', '.jpeg', '.bmp')):
        return 'sRGB'
    if lp.endswith(('.exr', '.hdr', '.tif', '.tiff')):
        return 'Linear Rec.709'
    return None


def import_materials(command):
    """Build proper node trees (image textures) for materials that
    The bridge's mesh import created as displayColor-only placeholders."""
    import json as _json
    filepath = get(command, 'data.file_path')
    if not filepath or not os.path.exists(filepath):
        print('import_materials: missing file', filepath)
        return
    try:
        props = _json.load(open(filepath))
    except Exception as e:
        print('import_materials: bad json', e)
        return
    for name, prop in props.items():
        try:
            mat = bpy.data.materials.get(name)
            if mat is None:
                mat = bpy.data.materials.new(name)
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new('ShaderNodeOutputMaterial')
            out.location = (650, 0)
            bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
            bsdf.location = (320, 0)
            nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])

            uv_name = _b2h_uv_name(mat)
            uv_node = None
            if uv_name:
                uv_node = nt.nodes.new('ShaderNodeUVMap')
                uv_node.location = (-700, -200)
                uv_node.uv_map = uv_name

            tex_nodes = {}
            def _tex(spec, fallback_cs, y):
                path = spec['texture']
                img = _load_image(path)
                if img is None:
                    return None
                cs = spec.get('colorspace')
                if cs == 'raw':
                    cs = 'Non-Color'
                if not cs:
                    if fallback_cs != 'Non-Color':
                        cs = _guess_colorspace(path) or fallback_cs
                    else:
                        cs = fallback_cs
                try:
                    img.colorspace_settings.name = cs
                except Exception:
                    pass
                n = nt.nodes.new('ShaderNodeTexImage')
                n.image = img
                n.location = (-350, y)
                if uv_node:
                    nt.links.new(uv_node.outputs['UV'], n.inputs['Vector'])
                return n

            slot_map = (('diffuseColor', 'Base Color', 'sRGB'),
                        ('metallic', 'Metallic', 'Non-Color'),
                        ('roughness', 'Roughness', 'Non-Color'))
            y = 300
            for key, socket, cs in slot_map:
                spec = prop.get(key)
                if not spec:
                    continue
                if 'texture' in spec:
                    n = _tex(spec, cs, y)
                    if n is not None:
                        nt.links.new(n.outputs['Color'],
                                     bsdf.inputs[socket])
                        tex_nodes[key] = n
                elif 'value' in spec:
                    v = spec['value']
                    if socket == 'Base Color':
                        bsdf.inputs[socket].default_value = (
                            v[0], v[1], v[2], 1.0) if isinstance(v, list) else v
                    else:
                        bsdf.inputs[socket].default_value = (
                            v[0] if isinstance(v, list) else v)
                y -= 300
            spec = prop.get('normal')
            if spec and 'texture' in spec:
                n = _tex(spec, 'Non-Color', y)
                if n is not None:
                    if spec.get('kind') == 'normal_map':
                        # tangent-space normal map (ND_normalmap / preview
                        # normal input) -> Normal Map node
                        nm = nt.nodes.new('ShaderNodeNormalMap')
                        nm.location = (0, y)
                        nt.links.new(n.outputs['Color'], nm.inputs['Color'])
                        nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
                    else:
                        # Houdini bump_height map: height texture -> Bump -> Normal
                        nm = nt.nodes.new('ShaderNodeBump')
                        nm.location = (0, y)
                        nm.inputs['Strength'].default_value = 0.3
                        nm.inputs['Distance'].default_value = 0.1
                        nt.links.new(n.outputs['Color'], nm.inputs['Height'])
                        nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
            spec = prop.get('opacity')
            if spec and 'value' in spec:
                bsdf.inputs['Alpha'].default_value = spec['value']
            try:
                mat.blend_method = 'OPAQUE'
            except Exception:
                pass
        except Exception as e:
            print('import_materials: material %r failed: %s' % (name, e))
    print('import_materials: done, %d materials' % len(props))


def execute_commands(data, from_server=False) -> None:
    """Execute the command we just got"""

    print(data)

    commands = get(data, 'commands')
    if not commands:
        print("Got no commands in request")
        return

    hip_name = get(data, 'hip_name')
    base_name = get(data, 'base_name')
    subversion = get(data, 'subversion')

    print("sub:",subversion)
    if subversion is not None and int(subversion) > 1:
        base_name += f".{subversion}"
    
    print(f"Executing {len(commands)} command{'s' if len(commands)!=1 else ''} From {hip_name} ")
    
    
    # Create Collection for all imports
    col = bpy.data.collections.get(base_name)
    if not col:
        col = bpy.data.collections.new(base_name)
        bpy.context.scene.collection.children.link(col)
        col.color_tag = 'COLOR_02' # Color it orange
    
    # Find the layer collection and set it active
    previous_active = bpy.context.view_layer.active_layer_collection
    layer_col = bpy.context.view_layer.layer_collection.children[col.name]
    if layer_col.exclude:
        layer_col.exclude = False
    bpy.context.view_layer.active_layer_collection = layer_col


    
    
    # Disable eevee Temporal Reprojections
    #bpy.context.scene.eevee.use_taa_reprojection = False

    
    # Execute each command
    for command in commands:

        print(f"{command}\n")

        command_name = get(command, 'command_name')
        try:
            _dispatch_command(command, command_name, from_server)
        except Exception:
            import traceback as _tb, os as _os
            _ep = _os.path.join(_os.path.expanduser('~'), 'b2h_blender_error.txt')
            open(_ep, 'a').write('CMD %r\n%s\n' % (command_name, _tb.format_exc()))
            print('command failed:', command_name)



    if len(col.objects) > 0:
        # Reselect all imported files for visual clarity
        for _ in col.objects:
            pass
            #obj.select_set(True)
            #bpy.context.view_layer.objects.active = obj
    else:
        # Delete the new collection if no items were imported.
        # This will happen when we import empty Mesh, or when updating.
        # TODO find a better way to handle this
        bpy.context.view_layer.active_layer_collection = previous_active
        bpy.data.collections.remove(col, do_unlink=True)

    # compat: guarantee the import collection is linked into the scene;
    # a missing link leaves objects orphaned (in bpy.data but invisible)
    # NOTE: on the update path the collection was just removed above —
    # touching col.name on a removed datablock raises ReferenceError
    try:
        linked = col.name in bpy.data.collections
    except ReferenceError:
        linked = False  # collection was removed (empty import / update)
    if linked:
        if col.name not in [c.name for c in bpy.context.scene.collection.children]:
            try:
                bpy.context.scene.collection.children.link(col)
                print('b2h: re-linked collection', col.name, 'to scene')
            except Exception as _le:
                print('b2h: relink failed:', _le)



def set_viewport(command):
    
    
    space_view = None
    region_3d = None
    for window in bpy.data.window_managers[0].windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                space_view = area.spaces[0]
                region_3d = area.spaces[0].region_3d
                
                
                
    if not space_view and not region_3d:
        print("No VIEW_3D found")
        return False
        
    # Don't sync viewport when looking through a camera
    if region_3d.view_perspective == 'CAMERA':
        return False
        
        
    data = get(command, 'data.viewport_settings') 
    
    print("data", data)
    
    if not data:
        return False
    

    # Rotation eulers
    rot = get(data, 'rotation')
    
    # Location vector
    loc = get(data, 'translation')
    loc[0] = -loc[0] # This a hack #TODO clean this code a bit
        
        
    # Rotate Y up to Z up
    Z_up_mat = Matrix.Rotation(math.radians(90), 4, 'X')
    
        
    trans_mat = Matrix.Translation(loc) @ Z_up_mat
    rot_euler = Euler((math.radians(rot[0]),
                      math.radians(rot[1]),
                      math.radians(rot[2])),
                      'XYZ') 
    
    rotation_mat = rot_euler.to_matrix().to_4x4()
    rotation_mat = rotation_mat.inverted() @ Z_up_mat @ Z_up_mat #TODO figure out why this is needed
    
    final_mat = rotation_mat @ trans_mat
    region_3d.view_matrix = final_mat
    region_3d.update()
    
    
    # Extra viewport properties
    
    view_type = get(data, 'view_type')
    
    if view_type == 'geometryViewportType.Perspective':
        
        if get(data, 'is_perspective'):
            region_3d.view_perspective = 'PERSP'
            space_view.lens = get(data, 'focal_length') * 1.5
        else:
            region_3d.view_perspective = 'ORTHO'
            region_3d.view_distance = get(data, 'ortho_scale') * 1.5
    else:
        # One of the side views
        # Really easy method, just set is_orthographic_side_view
        region_3d.is_orthographic_side_view = True
        region_3d.view_perspective = 'ORTHO'
        region_3d.view_distance = get(data, 'ortho_scale') * 1.5
        
        
    space_view.clip_start = get(data, 'near_clip')
    space_view.clip_end = get(data, 'far_clip')
    
    
    
def import_usd(command):
        
    
    filepath = get(command, 'data.file_path')
    is_new_object = get(command, 'data.is_new_object')
    
    # USD Geometry types (Mesh, Particles Curves)
    command_name = get(command, 'command_name')
    USD_TYPE = command_name.replace("import_", "")
    
    
    # Find exsiting objects with same usd filepath
    old_objects = []
    old_paths = []
    old_modifiers = []
    old_object_paths = []
    if not is_new_object:
        for ob in bpy.data.objects:
            if not ob.modifiers:
                continue
            for mod in ob.modifiers:
                if mod and mod.type == 'MESH_SEQUENCE_CACHE':
                    cache_file = mod.cache_file
                    if cache_file and os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
                        
                        old_objects.append(ob)
                        old_paths.append(mod.object_path)
                        old_modifiers.append(mod)
                        
                        if not old_object_paths:
                            # Store the current object paths so I can compare it to the new ones
                            old_object_paths = [path.path for path in cache_file.object_paths]
                        
                        break
                        
        
        if old_objects:
            print(f"Found {USD_TYPE} in scene, reloading usd")
                                
                                
    
    # Remove old cache files
    # This way proper reloading of the usd happens
    remove_cache_files = []
    for cache_file in bpy.data.cache_files:
        if os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
            remove_cache_files.append(cache_file)
    
    if remove_cache_files:
        bpy.data.batch_remove(remove_cache_files) # Delete the cache files
            
            
            
            
    # IMPORT USD #
    try:
        bpy.ops.wm.usd_import(filepath=filepath,
                            set_frame_range=False,
                            relative_path=False
                            )
        #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
    except Exception as e:
        ShowMessageBox(f"Error", title="Importing USD")
        print(f"Error importing usd meshes:\n{e}")
        return False


    objects = bpy.context.selected_objects
    bpy.ops.object.select_all(action='DESELECT')


    index = 0
    new_objects = []
    cache_file = None
    geonode_materials = None
    new_object_paths = []
    for ob in objects:
        # compat: a USD may carry foreign prim types; skip them here
        if ob.type not in {'POINTCLOUD', 'EMPTY'}:
            continue

        # Align Z up
        if ob.type == 'EMPTY':
            ob.rotation_euler[0] = math.radians(0)
            ob[os.path.basename(filepath)] = True
            continue
        
        elif len(objects) == 1:
            ob.rotation_euler[0] = math.radians(0)
    
        new_objects.append(ob)
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
    
    
        # Add Mesh sequence cache if missing
        if len(ob.modifiers) == 0:
            bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
            mod = ob.modifiers[0]
            mod.name = 'USD'
            
            
            # New Cache File
            if not cache_file:
                bpy.ops.cachefile.open(filepath=filepath)
                cache_file = bpy.data.cache_files.get(os.path.basename(filepath))
            
            mod.cache_file = cache_file
            bpy.ops.cachefile.reload() # Needed to load the object_paths
            
            
            object_paths = mod.cache_file.object_paths

            # The object paths are in reverse order, and the last two are / and /Mesh
            if len(object_paths) > 2:
                path_index = len(object_paths) -3 -index
            else:
                path_index = 0
            mod.object_path = object_paths[path_index].path
                
              
        mod = ob.modifiers[0]
        
        
        # Store new object paths 
        if not new_object_paths:
            new_object_paths = [path.path for path in mod.cache_file.object_paths]
                
                        
        # MATERIALS #
        
        materials = []
        for attrib in ob.data.attributes:
            if attrib.name.startswith('mat_'):
                materials.append(attrib.name[4:])  #Remove first 4 characters ('mat_')
                
        
        if materials:
            for name in materials:
                mat = bpy.data.materials.get(name)
                if not mat:
                    mat = bpy.data.materials.new(name)
                    
                    # Build bsdf
                    mat.use_nodes = True
                    mat_nodes = mat.node_tree.nodes
                    principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF
                    
                    
                    # Add attribute node diaplayColor
                    node = mat_nodes.new('ShaderNodeAttribute')
                    node.attribute_name = "displayColor"  # Set attribute name
                    node.location = (-200,300)
                    if ob.data.attributes.find('displayColor') != -1:
                        mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
                        mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
                    
                        
                ob.data.materials.append(mat)
                # Add to geoemetry nodes set materials.
                
        else:
            # No materials found, might add here a default material in the future.
            pass
                
        
        
        
        found = False
        for old_ob, old_path ,old_mod in zip(old_objects, old_paths, old_modifiers):
            if mod.object_path == old_path:
                
                # Found the old object, copy the new data
                old_data = old_ob.data
                old_data_name = old_data.name
                old_materials = old_ob.data.materials
                
                old_material_index = old_ob.data.attributes.get("material_index")
                if old_material_index:
                    values = [0] * len(old_material_index.data)
                    old_material_index.data.foreach_get("value", values)
                
                old_ob.data = ob.data
                
                #old_ob.data.materials.clear()
                if not materials:
                    for _mat in old_materials:
                        old_ob.data.materials.append(_mat)
                    
                if old_material_index and not materials:
                    material_index = old_ob.data.attributes.get("material_index")
                    if material_index and len(values) == len(material_index.data):
                        material_index.data.foreach_set("value", values)
                    
                # compat (0.5.3): keep the original UV layer names (the USD
                # cache names them after the 'st' primvar)
                _adopt_uv_names(old_data, ob.data)
                # remove the old data so we can use it's name
                bpy.data.batch_remove([old_data])
                old_ob.data.name = old_data_name
                old_mod.cache_file = mod.cache_file
                
                # Delete the current object
                #bpy.ops.object.delete()
                found = True
                break
            
        # if found:
        #     continue
        
        
        
        
        # Colpase MeshSequenceCache
        if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
            ob.modifiers[0].show_expanded = False
            ob.modifiers[0].name = "USD"
            
        # Add shade auto smooth
        #bpy.ops.object.shade_auto_smooth(angle=math.radians(60))
        

        # Disable Contraint
        if len(ob.constraints) > 0 and ob.constraints[0].type == 'TRANSFORM_CACHE':
            ob.constraints[0].enabled = False
            ob.constraints[0].show_expanded = False



        # GEO NODES #
        
        if materials:
            geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
            geo_modifier.name = "Set Materials"

            #node_group = bpy.data.node_groups.get("Materials")
            if not geonode_materials:
                node_name = ob.users_collection[0].name
                geonode_materials = buildSetMaterialsNode(f"Materials {node_name}", materials)
                geonode_materials['b2h'] = True # Store custom info
                
            # Set the Geonode
            geo_modifier.node_group = geonode_materials
            geo_modifier.show_expanded = False
            #geo_modifier.show_group_selector = False
            
            if found:
                # Remove the Set Material modifier
                old_set_material = old_ob.modifiers.get('Set Materials')
                if old_set_material:
                    old_ob.modifiers.remove(old_set_material)
                
                new_geo_modifier = old_ob.modifiers.new(name="GeometryNodes", type='NODES')
                new_geo_modifier.name = "Set Materials"
                
                new_geo_modifier.node_group = geonode_materials
                new_geo_modifier.show_expanded = False
                #new_geo_modifier.show_group_selector = False
                # Add the new one
        else:
            old_set_material = old_ob.modifiers.get('Set Materials')
            if old_set_material:
                old_ob.modifiers.remove(old_set_material)
        
        # Unselect object
        ob.select_set(False)
        
        index += 1


    # Update the old objects data with the new ones
    print("old", old_object_paths)
    print("new", new_object_paths)
    if old_object_paths == new_object_paths:
        bpy.data.batch_remove(objects)
        pass
    # Different object paths, will delete the old ones.
    else:
        
        # delete old null if exists
        old_empty = next((obj.parent for obj in old_objects if obj.parent and obj.parent.type == 'EMPTY' and obj.parent.get(os.path.basename(filepath))), None)
        if old_empty:
            bpy.data.batch_remove([old_empty])
            
        # delete old objects
        if old_objects:
            bpy.data.batch_remove(old_objects)
            
            
        pass
        

def import_particles(command):
    
    
    filepath = get(command, 'data.file_path')
    start_frame = math.floor(get(command, 'data.frame_range.start'))
    is_new_object = get(command, 'data.is_new_object')
    
    old_objects = []
    old_modifiers = []
    if not is_new_object:
        # Logic for refreshing the usd file cache,
        # Clicking reset doesn't work, creating a new cache_file works.
        for ob in bpy.data.objects:
            if ob.type == 'POINTCLOUD' and ob.modifiers:
                if not ob.modifiers:
                    continue
                for mod in ob.modifiers:
                    if mod and mod.type == 'MESH_SEQUENCE_CACHE':
                        cache_file = mod.cache_file
                        if cache_file and os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
                            old_objects.append(ob)
                            old_modifiers.append(mod)
                            break                


    
    # Remove old cache files
    # This way proper reloading of the usd happens
    cache_files = []
    for cache_file in bpy.data.cache_files:
        if os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
            cache_files.append(cache_file)
    
    if cache_files:
        bpy.data.batch_remove(cache_files) # Delete the cache files
    

    
    # Import actual usd particles
    try:
        bpy.ops.wm.usd_import(filepath=filepath,
                            set_frame_range=False,
                            )
        #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
    except RuntimeError as e:
        ShowMessageBox("Error: {e}", title="Importing USD Particles")
        return False
    except Exception as e:
        ShowMessageBox("Error: {e}", title="Importing USD Particles")
        return False
    
    
    ob = bpy.context.active_object
    if not ob:
        return True
    
    bpy.context.view_layer.objects.active = ob
    ob.name = 'Particles'
    ob.rotation_euler[0] = math.radians(0)
    
    
    if ob.type == 'EMPTY':
        bpy.ops.object.delete()
        return True
    
    

    # Create the MeshSequenceCache if not imported
    if len(ob.modifiers) == 0:
        
        bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
        mod = ob.modifiers[0]
        mod.name = 'USD'
        
        # New Cache File
        bpy.ops.cachefile.open(filepath=filepath)
        cache_file = bpy.data.cache_files.get(os.path.basename(filepath))
        mod.cache_file = cache_file
        bpy.ops.cachefile.reload() # Needed to load the object_paths
        
        if len(mod.cache_file.object_paths) > 0:
            mod.object_path = mod.cache_file.object_paths[0].path
    
    
    # Colpase MeshSequenceCache
    if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
        ob.modifiers[0].show_expanded = False
        ob.modifiers[0].name = 'USD'

    mod = ob.modifiers[0]

    
    # Only create materials, and geonode if it's a new object
    if not old_objects:

        # MATERIALS #
        mat_name = f"{ob.name}"
        mat = bpy.data.materials.new(mat_name)

        # Get default Principled BSDF
        mat.use_nodes = True
        mat_nodes = mat.node_tree.nodes
        #principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF
        principled = next(n for n in mat_nodes if n.type == 'BSDF_PRINCIPLED')

        
        # Add attribute node diaplayColor
        node = mat_nodes.new('ShaderNodeAttribute')
        node.attribute_name = "displayColor"  # Set attribute name
        node.location = (-200,300)
        
        # Only link attribute node if displayColor is imported
        if ob.data.attributes and ob.data.attributes.find('displayColor') != -1:
            mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
            mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
        
        # Set material
        ob.data.materials.append(mat)
    
    
    
        # GEOMETRY NODES  #
        
        geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
        
        node_group = bpy.data.node_groups.get("B2H Particles")
        if not node_group:
            node_group = buildParticlesGeoNode()
            
        # Set the Geonode
        geo_modifier.node_group = node_group
        set_modifier_input(geo_modifier, "Socket_2", mat)
        set_modifier_input(geo_modifier, "Socket_3", 1.0)  # Default scale value
        
        
        # Set visibilty to off if not in frame range
        if bpy.context.scene.frame_start < start_frame:
            
            current_frame = bpy.context.scene.frame_current
            
            bpy.context.scene.frame_set(start_frame-1)
            ob.hide_viewport = ob.hide_render = True
            ob.keyframe_insert(data_path="hide_viewport")
            ob.keyframe_insert(data_path="hide_render")

            bpy.context.scene.frame_set(start_frame)
            ob.hide_viewport = ob.hide_render = False
            ob.keyframe_insert(data_path="hide_viewport")
            ob.keyframe_insert(data_path="hide_render")
            
            bpy.context.scene.frame_set(current_frame)
    
        # Unselect object
        #ob.select_set(False)
    else:
        # Refresh the object data

        for old_ob, old_mod in zip(old_objects, old_modifiers):

            old_data = old_ob.data
            old_data_name = old_data.name
            old_materials = old_ob.data.materials

            old_ob.data = ob.data

            if old_materials:
                old_ob.data.materials.clear()
                for _mat in old_materials:
                    old_ob.data.materials.append(_mat)


            bpy.data.batch_remove([old_data])
            old_ob.data.name = old_data_name
            old_mod.cache_file = mod.cache_file
        
        # Remove the new object
        bpy.data.batch_remove([ob])


    
    visibility = get(command, 'data.visibility')
    print(visibility)
    # Handle Visibility
    if visibility:
        target_ob = old_objects[0] if old_objects else ob
        prim_path = mod.object_path
        
        if prim_path in visibility:
            remove_fcurve(target_ob, "hide_render")
            remove_fcurve(target_ob, "hide_viewport")
            
            for frame, show in visibility[prim_path]:
                target_ob.hide_render = not show
                target_ob.keyframe_insert(data_path='hide_render', frame=frame)
                target_ob.hide_viewport = not show
                target_ob.keyframe_insert(data_path='hide_viewport', frame=frame)
            
            # Fix for current frame
            target_ob.hide_render = False
            target_ob.hide_viewport = False
        
    
def import_mesh(command):
        
    
    filepath = get(command, 'data.file_path')
    is_new_object = get(command, 'data.is_new_object')
    is_new_object_requested = bool(is_new_object)
    is_single_frame = get(command, 'data.is_single_frame')
    visibility = get(command, 'data.visibility')
    
    
    # Find exsiting objects with same usd filepath
    old_objects = []
    old_paths = []
    old_modifiers = []
    old_object_paths = []
    if not is_new_object:
        for ob in bpy.data.objects:
            if not ob.modifiers:
                continue
            for mod in ob.modifiers:
                if mod and mod.type == 'MESH_SEQUENCE_CACHE':
                    cache_file = mod.cache_file
                    if cache_file and os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
                        
                        old_objects.append(ob)
                        old_paths.append(mod.object_path)
                        old_modifiers.append(mod)
                        
                        if not old_object_paths:
                            # Store the current object paths so I can compare it to the new ones
                            old_object_paths = [path.path for path in cache_file.object_paths]
                        
                        break
                        
        
        if old_objects:
            print("Found meshes in scene, reloading usd")
        else:
            # compat: fresh Blender session (e.g. after restart) has no
            # objects to update; a false is_new_object would no-op silently
            print("No existing meshes in scene, treating as new import")
            is_new_object = True
                                
    
    # Remove old cache files
    # This way proper reloading of the usd happens
    cache_files = []
    for cache_file in bpy.data.cache_files:
        if os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
            cache_files.append(cache_file)
    
    if cache_files:
        bpy.data.batch_remove(cache_files) # Delete the cache files
            

    print(f"\nVisiblity: {visibility}\n")
            
    # IMPORT USD #
    try:
        bpy.ops.wm.usd_import(filepath=filepath,
                            set_frame_range=False,
                            relative_path=False
                            )
        #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
    except Exception as e:
        ShowMessageBox(f"Error", title="Importing USD")
        print(f"Error importing usd meshes:\n{e}")
        return False


    objects = bpy.context.selected_objects
    bpy.ops.object.select_all(action='DESELECT')

    # compat (2.5): round-trip into a scene that still holds the ORIGINAL
    # meshes — the cache-file scan above only finds previous b2h
    # imports, so the originals would duplicate (Sphere + Sphere.001).
    # Match imported duplicates to same-named scene objects and adopt in
    # place (same update semantics as import_light/import_camera).
    # Gate on the payload flag, not the compat-derived is_new_object: the
    # cache-scan above flips it to True when no previous imports exist,
    # which must not suppress the round-trip update.
    # Two collision styles to strip: Blender's "Sphere.001" (usd_import
    # renamed on import) and Houdini's "Sphere_001" (the round-trip bake
    # renames the mesh prim when it collides with its parent Xform name).
    # Round-trip stability (0.5.1): the leaf mesh prim name may be rewritten
    # when the scene bounces through another DCC, but the Xform-level name
    # ("objname_geo") survives. Fall back to the imported object's PARENT
    # empty name, and prefer an exact b2h_uid match whenever the import
    # carries one (uid is the primary key; names are the fallback).
    name_matched = {}
    imported_names = set(ob.name for ob in objects)
    if not is_new_object_requested:
        claimed = set()

        def _uid_of(ob):
            uid = ob.get('b2h_uid')
            if uid is None and ob.parent is not None:
                uid = ob.parent.get('b2h_uid')
            return uid

        for ob in objects:
            if ob.type != 'MESH':
                continue
            # primary: uid match against the existing scene
            uid = _uid_of(ob)
            if uid is not None:
                for c in bpy.data.objects:
                    if (c.get('b2h_uid') == uid
                            and c.type == 'MESH'
                            and c.name not in imported_names
                            and c not in claimed):
                        claimed.add(c)
                        name_matched[ob] = c
                        break
                if ob in name_matched:
                    continue
            names = [ob.name]
            dot = re.sub(r'\.\d{1,4}$', '', ob.name)
            if dot != ob.name and dot not in names:
                names.append(dot)
            us = re.sub(r'_\d{1,4}$', '', ob.name)
            if us != ob.name and us not in names:
                names.append(us)
            # fallback: stable Xform-level name from the usd wrapper empty
            # (the leaf mesh name may have been rewritten in another DCC)
            par = ob.parent
            if par is not None and par.type == 'EMPTY':
                pdot = re.sub(r'\.\d{1,4}$', '', par.name)
                for nm in (par.name, pdot):
                    if nm != ob.name and nm not in names:
                        names.append(nm)
            cand = None
            for nm in names:
                c = bpy.data.objects.get(nm)
                if (c is not None and c.type == 'MESH'
                        and c.name not in imported_names and c not in claimed):
                    # a cache-driven object tied to THIS usd is owned by the
                    # cache-scan / found-branch above; adopting it here would
                    # double-swap the same object (batch_remove of the shared
                    # mesh cascades to both objects: StructRNA crash and the
                    # mesh vanishes). old_objects is the authoritative set:
                    # the cache_file check below goes blind when this call
                    # already removed the cache datablock (reload path).
                    if c in old_objects:
                        continue
                    if any(m.type == 'MESH_SEQUENCE_CACHE' and m.cache_file
                           and os.path.normpath(bpy.path.abspath(m.cache_file.filepath)) == filepath
                           for m in c.modifiers):
                        continue
                    cand = c
                    break
            if cand is not None:
                claimed.add(cand)
                name_matched[ob] = cand
        if name_matched:
            print("b2h: adopting %d imported mesh(es) into existing objects: %s"
                  % (len(name_matched),
                     ['%s -> %s' % (o.name, c.name) for o, c in name_matched.items()]))

    index = 0
    new_objects = []
    cache_file = None
    geonode_materials = None
    new_object_paths = []
    for ob in objects:
        # compat: a USD may carry non-mesh prims (e.g. VDB sidecar volumes);
        # volume/pointcloud/curves objects have no mesh attributes here
        if ob.type not in {'MESH', 'EMPTY'}:
            continue

        # compat (5.2): native usd_import already converts USD Y-up to Blender
        # Z-up by rotating the top-level prim +90deg X; the old manual -90deg
        # correction here cancelled it and left geometry lying on its back.
        # Keep only the reload-detection marker on the wrapper empty.
        if ob.type == 'EMPTY':
            ob[os.path.basename(filepath)] = True
            continue
    
        new_objects.append(ob)
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
    
    
        # Add Mesh sequence cache if missing
        if len(ob.modifiers) == 0:
            bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
            mod = ob.modifiers[0]
            mod.name = 'USD'
            
            
            # New Cache File
            if not cache_file:
                bpy.ops.cachefile.open(filepath=filepath)
                cache_file = bpy.data.cache_files.get(os.path.basename(filepath))
            
            mod.cache_file = cache_file
            bpy.ops.cachefile.reload() # Needed to load the object_paths
            
            
            #object_paths = mod.cache_file.object_paths
            object_paths = sorted(mod.cache_file.object_paths, key=lambda op: op.path)

            # The object paths are in reverse order, and the last two are / and /Mesh
            # if len(object_paths) > 2:
            #     path_index = len(object_paths) -3 -index
            # else:
            #     path_index = 0
            # mod.object_path = object_paths[path_index].path

            if len(object_paths) > 2:
                mod.object_path = object_paths[index + 2].path
            else:
                mod.object_path = object_paths[1].path
            

            # Disable 'Faces' Read Data, better performance for single frame exports
            if is_single_frame:
                mod.read_data = {'COLOR', 'UV', 'VERT'}
                
              
        mod = ob.modifiers[0]
        
        
        # Store new object paths once
        if not new_object_paths:
            new_object_paths = [path.path for path in mod.cache_file.object_paths]
                

                        
        # MATERIALS #
        
        materials = []
        for attrib in ob.data.attributes:
            if attrib.name.startswith('mat_'):
                materials.append(attrib.name[4:])  #Remove first 4 characters ('mat_')
                
        
        if materials:
            for name in materials:
                mat = bpy.data.materials.get(name)
                if not mat:
                    mat = bpy.data.materials.new(name)
                    
                    # Build bsdf
                    mat.use_nodes = True
                    mat_nodes = mat.node_tree.nodes
                    principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF
                    
                    
                    # Add attribute node diaplayColor
                    node = mat_nodes.new('ShaderNodeAttribute')
                    node.attribute_name = "displayColor"  # Set attribute name
                    node.location = (-200,300)
                    if ob.data.attributes.find('displayColor') != -1:
                        mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
                        mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
                    
                        
                ob.data.materials.append(mat)
                # Add to geoemetry nodes set materials.
                
        else:
            # No materials found, might add here a default material in the future.
            mat = bpy.data.materials.new("Material")
                    
            # Build bsdf
            mat.use_nodes = True
            mat_nodes = mat.node_tree.nodes
            principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF
            
            
            # Add attribute node diaplayColor
            node = mat_nodes.new('ShaderNodeAttribute')
            node.attribute_name = "displayColor"  # Set attribute name
            node.location = (-200,300)
            if ob.data.attributes.find('displayColor') != -1:
                mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
                mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
            

            # Set material
            ob.data.materials.append(mat)
                
        
        
        
        found = False
        found_ob = None
        for old_ob, old_path ,old_mod in zip(old_objects, old_paths, old_modifiers):
            if mod.object_path == old_path:
                
                # Found the old object, copy the new data
                old_data = old_ob.data
                old_data_name = old_data.name
                old_materials = old_ob.data.materials
                
                old_material_index = old_ob.data.attributes.get("material_index")
                if old_material_index:
                    values = [0] * len(old_material_index.data)
                    old_material_index.data.foreach_get("value", values)
                
                old_ob.data = ob.data
                
                #old_ob.data.materials.clear()
                if not materials:
                    for _mat in old_materials:
                        old_ob.data.materials.append(_mat)
                    
                if old_material_index and not materials:
                    material_index = old_ob.data.attributes.get("material_index")
                    if material_index and len(values) == len(material_index.data):
                        material_index.data.foreach_set("value", values)
                    
                # compat (0.5.3): keep the original UV layer names (the USD
                # cache names them after the 'st' primvar)
                _adopt_uv_names(old_data, ob.data)
                # remove the old data so we can use it's name
                bpy.data.batch_remove([old_data])
                old_ob.data.name = old_data_name
                old_mod.cache_file = mod.cache_file
                
                # Delete the current object
                #bpy.ops.object.delete()
                found = True
                found_ob = old_ob
                break
            
        # if found:
        #     continue
        
        
        
        
        # Colpase MeshSequenceCache
        if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
            ob.modifiers[0].show_expanded = False
            ob.modifiers[0].name = "USD"
            
        # Add shade auto smooth
        #bpy.ops.object.shade_auto_smooth(angle=math.radians(60))
        

        # Disable Contraint
        if len(ob.constraints) > 0 and ob.constraints[0].type == 'TRANSFORM_CACHE':
            ob.constraints[0].enabled = False
            ob.constraints[0].show_expanded = False



        # GEO NODES #
        
        if materials:
            geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
            geo_modifier.name = "Set Materials"

            #node_group = bpy.data.node_groups.get("Materials")
            if not geonode_materials:
                node_name = ob.users_collection[0].name
                geonode_materials = buildSetMaterialsNode(f"Materials {node_name}", materials)
                geonode_materials['b2h'] = True # Store custom info
                
            # Set the Geonode
            geo_modifier.node_group = geonode_materials
            geo_modifier.show_expanded = False
            #geo_modifier.show_group_selector = False
            
            if found:
                # Remove the Set Material modifier
                old_set_material = old_ob.modifiers.get('Set Materials')
                if old_set_material:
                    old_ob.modifiers.remove(old_set_material)
                
                new_geo_modifier = old_ob.modifiers.new(name="GeometryNodes", type='NODES')
                new_geo_modifier.name = "Set Materials"
                
                new_geo_modifier.node_group = geonode_materials
                new_geo_modifier.show_expanded = False
                #new_geo_modifier.show_group_selector = False
                # Add the new one
        elif False:
            if found:
                old_set_material = old_ob.modifiers.get('Set Materials')
                if old_set_material:
                    old_ob.modifiers.remove(old_set_material)


        # compat (0.5.1): second-chance adoption, decided once the cache
        # modifier knows the imported prim path. The stable Xform-level
        # name ("objname_geo") may exist ONLY inside that path: Blender's
        # importer can collapse the Xform level, and other DCCs may rewrite
        # the leaf mesh name. Anchor on the parent token of the prim path
        # (e.g. /root/.../bucket_geo/bucket_mesh -> candidate "bucket_geo").
        if (not found and not is_new_object_requested
                and ob not in name_matched):
            prim_path = getattr(mod, 'object_path', '') or ''
            tokens = [t for t in prim_path.split('/') if t]
            pnames = []
            if len(tokens) >= 2:
                pnames.append(tokens[-2])
            if len(tokens) >= 3:
                pnames.append(tokens[-3])
            for nm in pnames:
                c = bpy.data.objects.get(nm)
                if (c is not None and c.type == 'MESH'
                        and c.name not in imported_names and c not in claimed):
                    # cache-scan owns its objects (see the name scan above)
                    if c in old_objects:
                        continue
                    if any(m.type == 'MESH_SEQUENCE_CACHE' and m.cache_file
                           and os.path.normpath(bpy.path.abspath(m.cache_file.filepath)) == filepath
                           for m in c.modifiers):
                        continue
                    claimed.add(c)
                    name_matched[ob] = c
                    print('b2h: adopting %s into %s via prim path %s'
                          % (ob.name, c.name, prim_path))
                    break

        # compat (2.5): adopt the imported duplicate into the same-named
        # scene object — the round-trip must not multiply meshes
        adopted = None
        old_ob = None
        if ob in name_matched:
            old_ob = name_matched[ob]
            try:  # compat (0.5.3): the matched original may be a dead struct
                  # (removed by undo / earlier cleanup) — skip, don't crash
                old_ob.name
            except ReferenceError:
                print('b2h: adoption skipped for %s — original object '
                      'was removed' % ob.name)
                old_ob = None
        if old_ob is not None:
            if found or old_ob in old_objects:
                # the cache-scan / found-branch above already swapped this
                # pair (or owns it); a second swap here removes the live
                # mesh both objects share and takes the objects with it
                old_ob = None
        if old_ob is not None:
            try:
                old_data = old_ob.data
                # compat (10.12): rigged target с ТОЙ ЖЕ топологией —
                # оставляем оригинальные данные (bind-поза + вертекс-группы).
                # Импортированные данные — ДЕФОРМИРОВАННЫЙ бэк-кадр: свап
                # уничтожает вертекс-группы вместе с old_data, арматура
                # теряет зацепление и меш замирает = «вернулся без анимации».
                # Для таких целей риг — источник анимации; геометрия та же.
                _rigged = any(m.type == 'ARMATURE'
                              for m in old_ob.modifiers)
                if (_rigged and len(old_data.vertices)
                        == len(ob.data.vertices)):
                    print('b2h: %s rigged, topology matches — data kept '
                          '(rig + animation preserved)' % old_ob.name)
                    adopted = old_ob
                else:
                    old_data_name = old_data.name
                    old_materials = list(old_ob.data.materials)
                    old_ob.data = ob.data
                    if not materials:
                        for _mat in old_materials:
                            old_ob.data.materials.append(_mat)
                    # compat: the imported frame lives under the usd wrapper
                    # empties (Y-up correction + prim transforms), which the
                    # adoption removes. Bake the full correction into the data:
                    # with the original keeping its transform, baking
                    # T_orig^-1 * W_imported reproduces exactly the world-space
                    # geometry the import showed under its wrappers. Also drop the
                    # cache modifier — without the wrapper it would keep streaming
                    # the uncorrected Y-up frame.
                    _corr = old_ob.matrix_world.inverted() @ ob.matrix_world
                    old_ob.data.transform(_corr)
                    for m in list(old_ob.modifiers):
                        if m.type == 'MESH_SEQUENCE_CACHE':
                            old_ob.modifiers.remove(m)
                    _adopt_uv_names(old_data, ob.data)
                    bpy.data.batch_remove([old_data])
                    old_ob.data.name = old_data_name
                    # carry the set-materials modifier over from the duplicate
                    # (the duplicate object itself is dropped at the end)
                    for m in list(ob.modifiers):
                        if m.type == 'NODES' and m.node_group:
                            old_ex = old_ob.modifiers.get(m.name)
                            if old_ex:
                                old_ob.modifiers.remove(old_ex)
                            gm = old_ob.modifiers.new(name=m.name, type='NODES')
                            gm.node_group = m.node_group
                            gm.show_expanded = False
                    adopted = old_ob
            except ReferenceError:
                # compat (0.5.3): a struct can die mid-swap (removed by undo
                # or a parallel cleanup) — abort the adoption, don't crash
                # the import and strand the scene half-processed
                print('b2h: adoption aborted for %s — struct died mid-swap'
                      % ob.name)
                adopted = None


        # Handle Visibility
        if visibility:
            prim_path = mod.object_path
            if prim_path in visibility:
                if found and old_object_paths == new_object_paths:
                    target_ob = found_ob or ob
                elif adopted is not None:
                    target_ob = adopted
                else:
                    target_ob = ob

                remove_fcurve(target_ob, "hide_render")
                target_ob.hide_render = False
                remove_fcurve(target_ob, "hide_viewport")
                target_ob.hide_viewport = False

                for frame, show in visibility[prim_path]:
                    target_ob.hide_render = not show
                    target_ob.keyframe_insert(data_path='hide_render', frame=frame)
                    target_ob.hide_viewport = not show
                    target_ob.keyframe_insert(data_path='hide_viewport', frame=frame)


        # Unselect object
        ob.select_set(False)
        
        index += 1


    # Update the old objects data with the new ones
    print("old", old_object_paths)
    print("new", new_object_paths)
    if old_object_paths == new_object_paths:
        bpy.data.batch_remove(objects)
        pass
    # Different object paths, will delete the old ones.
    else:
        
        # delete old null if exists
        old_empty = next((obj.parent for obj in old_objects if obj.parent and obj.parent.type == 'EMPTY' and obj.parent.get(os.path.basename(filepath))), None)
        if old_empty:
            bpy.data.batch_remove([old_empty])

        # delete old objects
        if old_objects:
            bpy.data.batch_remove(old_objects)


        # compat (2.5): on the adopted (round-trip update) path the imported
        # duplicates were already merged into the originals — drop them, and
        # drop the usd wrapper empties (markers were moved onto the originals)
        if name_matched:
            _drop = list(name_matched.keys())
            _claim_e = set()
            for ob in objects:
                if ob.type != 'EMPTY':
                    continue
                base = re.sub(r'\.\d{1,4}$', '', ob.name)
                cand = bpy.data.objects.get(base)
                if (cand is not None and cand.type == 'EMPTY'
                        and cand.name not in imported_names and cand not in _claim_e):
                    for prop in ob.keys():
                        if prop == 'rna_type' or prop.startswith('_'):
                            continue
                        cand[prop] = ob[prop]
                    _claim_e.add(cand)
                _drop.append(ob)
            # every imported empty is a usd-hierarchy wrapper once the meshes
            # are adopted — the originals carry the scene hierarchy
            bpy.data.batch_remove([o for o in _drop if o.name in imported_names])


        pass



def import_curves(command):
    
    
    filepath = get(command, 'data.file_path')
    is_new_object = get(command, 'data.is_new_object')
    
    
    old_objects = []
    old_modifiers = []
    if not is_new_object:
        # Logic for refreshing the usd file cache,
        # Clicking reset doesn't work, creating a new cache_file works.
        for ob in bpy.data.objects:
            if ob.type == 'CURVES' and ob.modifiers:
                if not ob.modifiers:
                    continue
                for mod in ob.modifiers:
                    if mod and mod.type == 'MESH_SEQUENCE_CACHE':
                        cache_file = mod.cache_file
                        if cache_file and os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
                            old_objects.append(ob)
                            old_modifiers.append(mod)
                            break                


    
    # Remove old cache files
    # This way proper reloading of the usd happens
    cache_files = []
    for cache_file in bpy.data.cache_files:
        if os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepath:
            cache_files.append(cache_file)
    
    if cache_files:
        bpy.data.batch_remove(cache_files) # Delete the cache files
    
    
    
    # Import actual usd curves
    try:
        bpy.ops.wm.usd_import(filepath=filepath,
                            set_frame_range=False,
                            relative_path=False
                            )
        #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
    except Exception as e:
        ShowMessageBox(f"Error", title="Importing USD Curves")
        print(f"Error importing udf curves:\n{e}")
        return False
    
    print("Imported")
    
    
    ob = bpy.context.active_object
    if not ob:
        print("Ob is empty")
        return True
    
    bpy.context.view_layer.objects.active = ob
    ob.name = 'Curves'
    ob.rotation_euler[0] = math.radians(0)
    
    
    if ob.type == 'EMPTY':
        bpy.ops.object.delete()
        return True
    

    # Create the MeshSequenceCache if not imported
    if len(ob.modifiers) == 0:
        
        bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
        mod = ob.modifiers[0]
        mod.name = 'USD'
        
        # New Cache File
        bpy.ops.cachefile.open(filepath=filepath)
        cache_file = bpy.data.cache_files.get(os.path.basename(filepath))
        mod.cache_file = cache_file
        bpy.ops.cachefile.reload() # Needed to load the object_paths
        
        if len(mod.cache_file.object_paths) > 0:
            mod.object_path = mod.cache_file.object_paths[0].path
    

    # Colpase MeshSequenceCache
    if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
        ob.modifiers[0].show_expanded = False
        ob.modifiers[0].name = 'USD'
    
    mod = ob.modifiers[0]


    # Only create materials, and geonode if it's a new object
    if not old_objects:

        # MATERIALS #
        mat_name = f"{ob.name}"
        mat = bpy.data.materials.new(mat_name)
        
        # Get default Principled BSDF
        mat.use_nodes = True
        mat_nodes = mat.node_tree.nodes
        principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF

        
        # Add attribute node diaplayColor
        node = mat_nodes.new('ShaderNodeAttribute')
        node.attribute_name = "displayColor"  # Set attribute name
        node.location = (-200,300)
        
        # Only link if displayColor attribute is found
        if ob.data.attributes and ob.data.attributes.find('displayColor') != -1:
            mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
            mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
    
    
        # Set material
        ob.data.materials.append(mat)
    
  
        # B2H CURVES GEO NODES
        
        geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
        geo_modifier.name = 'Curve'
        
        node_group = bpy.data.node_groups.get("B2H Curves")
        if not node_group:
            node_group = buildCurvesGeoNode2()
            
            
        # Set the Geonode
        geo_modifier.node_group = node_group
        set_modifier_input(geo_modifier, "Socket_7", mat)
    else:
        # Refresh the object data

        for old_ob, old_mod in zip(old_objects, old_modifiers):

            old_data = old_ob.data
            old_data_name = old_data.name
            old_materials = old_ob.data.materials

            old_ob.data = ob.data

            if old_materials:
                old_ob.data.materials.clear()
                for _mat in old_materials:
                    old_ob.data.materials.append(_mat)


            bpy.data.batch_remove([old_data])
            old_ob.data.name = old_data_name
            old_mod.cache_file = mod.cache_file
        
        # Remove the new object
        bpy.data.batch_remove([ob])
    


    visibility = get(command, 'data.visibility')
    # Handle Visibility
    if visibility:
        target_ob = old_objects[0] if old_objects else ob
        prim_path = mod.object_path
        
        if prim_path in visibility:
            remove_fcurve(target_ob, "hide_render")
            remove_fcurve(target_ob, "hide_viewport")
            
            for frame, show in visibility[prim_path]:
                target_ob.hide_render = not show
                target_ob.keyframe_insert(data_path='hide_render', frame=frame)
                target_ob.hide_viewport = not show
                target_ob.keyframe_insert(data_path='hide_viewport', frame=frame)
    


    #bpy.ops.object.modifier_set_active(modifier=geo_modifier.name)

    
def import_packed(command):
    

    filepaths = get(command, 'data.file_path')

    is_new_object = get(command, 'data.is_new_object')
    


    # Find exsiting objects with same usd filepath
    old_instancers = []
    old_modifiers = []
    if not is_new_object:
        for ob in bpy.data.objects:
            if not ob.modifiers:
                continue
            for mod in ob.modifiers:
                if mod and mod.type == 'MESH_SEQUENCE_CACHE':
                    cache_file = mod.cache_file
                    if cache_file and os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepaths[0]:
                        old_instancers.append(ob)
                        old_modifiers.append(mod)
                        break
                        


    # Import packed meshes if no old_instancers found
    # For now the refresh only happens on the packed_points usd
    # Easier for now...

    if not old_instancers:
            
        # Import Instances
        try:
            bpy.ops.wm.usd_import(filepath=filepaths[1],
                                set_frame_range=False,
                                relative_path=False,
                                import_curves=False
                                )
            #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
        except Exception as e:
            ShowMessageBox(f"Error", title="Importing USD")
            print(f"Error importing usd Instances:\n{e}")
            return False
        

        objects = bpy.context.selected_objects

        
        # Sort objects by name to get sequential order
        if len(objects) > 1:
            # compat: on refresh Blender suffixes duplicate names (.001/.002);
            # strip the numeric suffix before parsing the instance index
            def _packed_index(obj):
                try:
                    return int(obj.name.split('_')[1].split('.')[0])
                except (ValueError, IndexError):
                    return 10**6
            last_item = objects.pop()
            objects = sorted(objects, key=_packed_index)
            objects.append(last_item)

        
        # Add new Instances collection
        active_collection = bpy.context.view_layer.active_layer_collection.collection
        new_collection = bpy.data.collections.new("Packed Meshes")
        active_collection.children.link(new_collection)
        new_collection.hide_render = True


        # Store the current import base_name on the collection to find all the children easily
        packed_id = active_collection.name
        new_collection["packed_id"] = packed_id
        

        index = 0
        cache_file = None
        geonode_materials = None
        all_materials = None
        bpy.ops.object.select_all(action='DESELECT')
        for ob in objects:
            # compat: a USD may carry foreign prim types; skip them here
            if ob.type not in {'MESH', 'EMPTY'}:
                continue

            ob.select_set(True)
            bpy.context.view_layer.objects.active = ob

            if ob.type == 'EMPTY':
                bpy.data.objects.remove(ob, do_unlink=True)
                #bpy.ops.object.delete()
                continue

            ob.rotation_euler[0] = math.radians(0)

            
            # remove from current collection
            for col in ob.users_collection:
                col.objects.unlink(ob)
                
            # Add to Instances collection
            new_collection.objects.link(ob)



            # Add Mesh sequence cache if missing
            if False and len(ob.modifiers) == 0:
                bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
                mod = ob.modifiers[0]
                mod.name = 'USD'

                if not cache_file:
                    bpy.ops.cachefile.open(filepath=filepaths[1])
                    cache_file = bpy.data.cache_files.get(os.path.basename(filepaths[1]))
                
                mod.cache_file = cache_file
                bpy.ops.cachefile.reload() # Needed to load the object_paths

                object_paths = mod.cache_file.object_paths

                # The object paths are in reverse order, and the last two are / and /Mesh
                if len(object_paths) > 2:
                    path_index = len(object_paths) -3 -index
                else:
                    path_index = 0
                mod.object_path = object_paths[path_index].path


            #mod = ob.modifiers[0]


            # MATERIALS #
            
            materials = []
            for attrib in ob.data.attributes:
                if attrib.name.startswith('mat_'):
                    materials.append(attrib.name[4:])  #Remove first 4 characters ('mat_')
            

            if materials:
                for name in materials:
                    mat = bpy.data.materials.get(name)
                    if not mat:
                        mat = bpy.data.materials.new(name)

                        # Build bsdf
                        mat.use_nodes = True
                        mat_nodes = mat.node_tree.nodes
                        principled = mat_nodes["Principled BSDF"]  # Get existing Principled BSDF
                        
                        
                        # Add attribute node diaplayColor
                        node = mat_nodes.new('ShaderNodeAttribute')
                        node.attribute_name = "displayColor"  # Set attribute name
                        node.location = (-200,300)
                        if ob.data.attributes.find('displayColor') != -1:
                            mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
                            mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
                    

                    ob.data.materials.append(mat)
                
                # Store global material list to add to the instancer object, for easy adjusting.
                if not all_materials:
                    all_materials = materials

            else:
                # No materials found, might add here a default material in the future.
                pass
            



            
            # Colpase MeshSequenceCache
            if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
                ob.modifiers[0].show_expanded = False
                ob.modifiers[0].name = "USD"
                
            
            
            # Disable Contraint
            if len(ob.constraints) > 0 and ob.constraints[0].type == 'TRANSFORM_CACHE':
                ob.constraints[0].enabled = False
                ob.constraints[0].show_expanded = False
                
                

            # GEO NODES #

            if materials:
                geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
                geo_modifier.name = "Set Materials"


                if not geonode_materials:
                    node_name = ob.users_collection[0].name
                    geonode_materials = buildSetMaterialsNode(f"Materials {node_name}", materials)
                    geonode_materials['b2h'] = True # Store custom info

                
                # Set the Geonode
                geo_modifier.node_group = geonode_materials
                geo_modifier.show_expanded = False
                #geo_modifier.show_group_selector = False
            

            # Add shade auto smooth
            #bpy.ops.object.shade_auto_smooth(angle=math.radians(60))

            # Set pivot

            if 'pivot' in ob.data.attributes:
                pivot = ob.data.attributes['pivot'].data[0].vector
                ob.location = pivot
                ob['pivot'] = pivot
                ob['packed_id'] = packed_id
            
            # Unselect object
            #ob.select_set(False)

            index += 1


        # Add shade smooth to all objects
        bpy.ops.object.shade_auto_smooth(angle=math.radians(60))


        # Find and exclude the layer collection
        for layer_col in bpy.context.view_layer.active_layer_collection.children:
            if layer_col.collection == new_collection:
                layer_col.exclude = True
                break



    
    # Remove old cache files
    # This way proper reloading of the usd happens
    cache_files = []
    for cache_file in bpy.data.cache_files:
        if os.path.normpath(bpy.path.abspath(cache_file.filepath)) == filepaths[0]:
            cache_files.append(cache_file)
    
    if cache_files:
        bpy.data.batch_remove(cache_files) # Delete the cache files
        
        
    # Import usd points
    try:
        bpy.ops.wm.usd_import(filepath=filepaths[0],
                            set_frame_range=False,
                            )
        #ShowMessageBox("Success!", title="Importing USD Particles", icon="INFO")
    except RuntimeError as e:
        ShowMessageBox("Error: {e}", title="Importing Packed Primitives")
        return False
    except Exception as e:
        ShowMessageBox("Error: {e}", title="Importing Packed Primitives")
        return False
    
    
    ob = bpy.context.active_object
    if not ob:
        return True

    # compat: usd_import may leave other imported types active (e.g. a VDB
    # sidecar volume); the instancer must be the point cloud
    if ob.type != 'POINTCLOUD':
        pcs = [o for o in bpy.context.selected_objects if o.type == 'POINTCLOUD']
        if pcs:
            ob = pcs[0]

    bpy.context.view_layer.objects.active = ob
    ob.name = 'Instancer'
    ob.rotation_euler[0] = math.radians(0)

    if ob.type == 'EMPTY':
        bpy.ops.object.delete()
        return True
    

    # Add Mesh sequence cache if missing
    if len(ob.modifiers) == 0:
        
        bpy.ops.object.modifier_add(type='MESH_SEQUENCE_CACHE')
        mod = ob.modifiers[0]
        mod.name = 'USD'
        
        # New Cache File
        bpy.ops.cachefile.open(filepath=filepaths[0])
        cache_file = bpy.data.cache_files.get(os.path.basename(filepaths[0]))
        mod.cache_file = cache_file
        bpy.ops.cachefile.reload() # Needed to load the object_paths
        
        if len(mod.cache_file.object_paths) > 0:
            mod.object_path = mod.cache_file.object_paths[0].path

            

    # Colpase MeshSequenceCache
    if len(ob.modifiers) > 0 and ob.modifiers[0].type == 'MESH_SEQUENCE_CACHE':
        ob.modifiers[0].show_expanded = False
        ob.modifiers[0].name = 'USD'
    
    mod = ob.modifiers[0]


    # Very wierd fix
    # It seems reading the data at the original fps is wrong
    # It might be rounding errors, like 30 is actualy 29.99999999999..
    mod.cache_file.frame_offset = -0.0001



    # Only create materials, and geonode if it's a new object
    if not old_instancers:
        
        # MATERIAL #
        mat_name = f"B2H_Packed"
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        mat_nodes = mat.node_tree.nodes
        principled = mat_nodes["Principled BSDF"]
        
        # Add attribute node diaplayColor
        node = mat_nodes.new('ShaderNodeAttribute')
        node.attribute_name = "displayColor"  # Set attribute name
        node.location = (-200,300)
        node.attribute_type = 'INSTANCER'
        # Only link if displayColor attribute is found
        if ob.data.attributes and ob.data.attributes.find('displayColor') != -1:
            mat.node_tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
            mat.node_tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])

        # Set material
        ob.data.materials.append(mat)


        # Set unpacked materials, for easy adjusting
        if all_materials:
            for name in all_materials:
                _mat = bpy.data.materials.get(name)
                if _mat:
                    ob.data.materials.append(_mat)



        # GEOMETRY NODES  #
        geo_modifier = ob.modifiers.new(name="GeometryNodes", type='NODES')
        
        node_group = bpy.data.node_groups.get("B2H Packed Primitives")
        if not node_group:
            node_group = buildPackedGeoNode()
            
        # Assign node group to modifier
        geo_modifier.node_group = node_group
        set_modifier_input(geo_modifier, "Socket_2", new_collection)
        set_modifier_input(geo_modifier, "Socket_4", mat)
        
        # Enable if Cd found
        if ob.data.attributes and ob.data.attributes.find('displayColor') != -1:
            set_modifier_input(geo_modifier, "Socket_3", True)
        else:
            set_modifier_input(geo_modifier, "Socket_3", False)

    else:
        # Refresh the object data

        for old_ob, old_mod in zip(old_instancers, old_modifiers):
            
            old_data = old_ob.data
            old_data_name = old_data.name
            old_materials = old_ob.data.materials

            old_ob.data = ob.data

            if old_materials:
                old_ob.data.materials.clear()
                for _mat in old_materials:
                    old_ob.data.materials.append(_mat)

            
            bpy.data.batch_remove([old_data])
            old_ob.data.name = old_data_name
            old_mod.cache_file = mod.cache_file
        
        # Remove the new object
        bpy.data.batch_remove([ob])
        
        

def import_volume(command):
        
    
    filepath = get(command, 'data.file_path')
    start_frame = math.floor(get(command, 'data.frame_range.start'))
    end_frame = math.floor(get(command, 'data.frame_range.end'))
    is_single_frame = get(command, 'data.is_single_frame')
    is_new_object = get(command, 'data.is_new_object')
    
        
    
    # Find existing objects with the same volume path
    found_objects = False
    if not is_new_object:
        # Loop over all objects
        for ob in bpy.data.objects:
            # Check if object is volume and filepath is the our filepath
            if ob.type == 'VOLUME':
                if os.path.normpath(bpy.path.abspath(ob.data.filepath)) == filepath:
                    
                    print("Found exsiting volume object")
                    # Found a new object, let's refresh

                    ob.data.filepath = ""
                    bpy.context.view_layer.update()
                    ob.data.filepath = filepath
                    
                    found_objects = True
            
    
    if found_objects:
        # Update the scene
        bpy.context.view_layer.update()
        return
    
    
    print("FILEPATH:", filepath)
    bpy.ops.object.volume_import(
        filepath=filepath,
        )
    
        
    objects = bpy.context.selected_objects
    
    if not objects:
        print("ERROR: No volumes imported")
        return False
    
    # Assuming only one volume could be imported
    ob = objects[0]
    
    ob.name = 'Volume'
    
    # Reset location
    bpy.context.object.location = (0,0,0)
    
    # Set VDB sequence
    if not is_single_frame:
        ob.data.is_sequence = True
        ob.data.frame_duration = end_frame - start_frame + 1
        ob.data.frame_start = start_frame
        ob.data.frame_offset = start_frame - 1
        ob.data.sequence_mode = 'CLIP'
        
    
    mat_name = f"{ob.name}"
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new('ShaderNodeOutputMaterial')
    output.location = (300, 0)
    volume = nodes.new('ShaderNodeVolumePrincipled')
    volume.location = (0, 0)
    volume.inputs[0].default_value = (1,1,1,1) # Set to white
    links.new(volume.outputs['Volume'], output.inputs['Volume'])

    if not ob.data.materials:
        ob.data.materials.append(mat)
    else:
        ob.data.materials[0] = mat

    #principled = mat_nodes["Principled Volume"]
    
    
    # Set material
    #ob.data.materials.append(mat)
    
    # Unselect object
    ob.select_set(False)
    
    
    
    
        


    
def get(data, path, default=None):
    """ Safely get a value from nested dictionary/list using dot notation with array indices. """
    
    if data is None:
        return default
        
    if isinstance(path, str):
        keys = path.split('.')
    else:
        keys = path
        
    for key in keys:
        try:
            if isinstance(key, str) and key.isdigit():
                key = int(key)
                
            if isinstance(data, (list, tuple)) and isinstance(key, int):
                if 0 <= key < len(data):
                    data = data[key]
                else:
                    return default
            elif isinstance(data, dict):
                data = data.get(key)
            else:
                return default
                
            if data is None:
                return default
                
        except (IndexError, TypeError, ValueError):
            return default
            
    return data


def buildCurvesGeoNode():

    node_group = bpy.data.node_groups.new(type="GeometryNodeTree", name="B2H Curves")
        
    # Create and setup interface
    input_socket = node_group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    output_socket = node_group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    
    resolution_socket = node_group.interface.new_socket(
        name="Resolution",
        description="Number of columns on the profile curve",
        in_out='INPUT', 
        socket_type='NodeSocketInt'
    )
    resolution_socket.min_value = 3
    resolution_socket.max_value = 32
    #resolution_socket.soft_min_value = 4
    #resolution_socket.soft_max_value = 32
    resolution_socket.default_value = 5
    resolution_socket.force_non_field = True

    scale_socket = node_group.interface.new_socket(
        name="Scale",
        description="Multiplier on the radius (pscale)",
        in_out='INPUT', 
        socket_type='NodeSocketFloat'
    )
    scale_socket.min_value = 0
    scale_socket.max_value = 20
    #scale_socket.soft_min_value = 0
    #scale_socket.soft_max_value = 10
    scale_socket.default_value = 1
    scale_socket.subtype = 'FACTOR'
    scale_socket.force_non_field = True
    
    shade_smooth_socket = node_group.interface.new_socket(
        name="Shade Smooth",
        description="Shade Smooth",
        in_out='INPUT', 
        socket_type='NodeSocketBool'
    )
    shade_smooth_socket.default_value = True
    shade_smooth_socket.force_non_field = True

    fill_caps_socket = node_group.interface.new_socket(
        name="End Caps",
        description="Fill Cap the end of the curve",
        in_out='INPUT', 
        socket_type='NodeSocketBool'
    )
    fill_caps_socket.default_value = False
    fill_caps_socket.force_non_field = True

    material_socket = node_group.interface.new_socket("Material", in_out='INPUT', socket_type='NodeSocketMaterial')
    
    


    # Create input/output nodes
    input_node = node_group.nodes.new('NodeGroupInput')
    input_node.location = (-400,0)
    output_node = node_group.nodes.new('NodeGroupOutput')
    output_node.location = (600,0)
    
    # Add and connect Curve to Mesh
    curve_to_mesh = node_group.nodes.new('GeometryNodeCurveToMesh')
    # Add Curve Circle
    curve_circle = node_group.nodes.new('GeometryNodeCurvePrimitiveCircle')
    curve_circle.location = (-200,-150)
    # Add Set Shade Smooth
    shade_smooth = node_group.nodes.new('GeometryNodeSetShadeSmooth')
    shade_smooth.location = (200,0)
    # Set material node
    set_material = node_group.nodes.new('GeometryNodeSetMaterial')
    set_material.location = (400, 0)
    
    
    # Link nodes
    node_group.links.new(input_node.outputs[input_socket.name], curve_to_mesh.inputs["Curve"])
    node_group.links.new(curve_to_mesh.outputs["Mesh"], shade_smooth.inputs['Geometry'])
    
    
    node_group.links.new(input_node.outputs[resolution_socket.name], curve_circle.inputs["Resolution"])
    node_group.links.new(curve_circle.outputs["Curve"], curve_to_mesh.inputs["Profile Curve"])
    
    node_group.links.new(input_node.outputs[scale_socket.name], curve_circle.inputs["Radius"])
    node_group.links.new(input_node.outputs[fill_caps_socket.name], curve_to_mesh.inputs["Fill Caps"])
    
    node_group.links.new(input_node.outputs[shade_smooth_socket.name], shade_smooth.inputs["Shade Smooth"])

    node_group.links.new(shade_smooth.outputs["Geometry"], set_material.inputs['Geometry'])
    node_group.links.new(input_node.outputs[material_socket.name], set_material.inputs["Material"])
    node_group.links.new(set_material.outputs["Geometry"], output_node.inputs[output_socket.name])
    
    return node_group


def buildCurvesGeoNode2():
    b2h_curves = bpy.data.node_groups.new(type = 'GeometryNodeTree', name = "B2H Curves")

    b2h_curves.color_tag = 'NONE'
    b2h_curves.description = ""    


    #b2h_curves interface
    #Socket Geometry
    geometry_socket = b2h_curves.interface.new_socket(name = "Geometry", in_out='OUTPUT', socket_type = 'NodeSocketGeometry')
    geometry_socket.attribute_domain = 'POINT'

    #Socket Geometry
    geometry_socket_1 = b2h_curves.interface.new_socket(name = "Geometry", in_out='INPUT', socket_type = 'NodeSocketGeometry')
    geometry_socket_1.attribute_domain = 'POINT'

    #Socket Scale
    scale_socket = b2h_curves.interface.new_socket(name = "Scale", in_out='INPUT', socket_type = 'NodeSocketFloat')
    scale_socket.default_value = 1.0
    scale_socket.min_value = 0.0
    scale_socket.max_value = 20.0
    scale_socket.subtype = 'FACTOR'
    scale_socket.attribute_domain = 'POINT'
    scale_socket.force_non_field = True
    scale_socket.description = "Multiplier on the radius (pscale)"

    #Socket Curve to Mesh
    curve_to_mesh_socket = b2h_curves.interface.new_socket(name = "Sweep", in_out='INPUT', socket_type = 'NodeSocketBool')
    curve_to_mesh_socket.default_value = False
    curve_to_mesh_socket.attribute_domain = 'POINT'
    curve_to_mesh_socket.force_non_field = True
    curve_to_mesh_socket.description = "Sweep the curves with actual geometry"

    #Socket Resolution
    resolution_socket = b2h_curves.interface.new_socket(name = "Resolution", in_out='INPUT', socket_type = 'NodeSocketInt')
    resolution_socket.default_value = 5
    resolution_socket.min_value = 3
    resolution_socket.max_value = 32
    resolution_socket.subtype = 'NONE'
    resolution_socket.attribute_domain = 'POINT'
    resolution_socket.force_non_field = True
    resolution_socket.description = "Number of columns on the profile curve"

    #Socket Shade Smooth
    shade_smooth_socket = b2h_curves.interface.new_socket(name = "Shade Smooth", in_out='INPUT', socket_type = 'NodeSocketBool')
    shade_smooth_socket.default_value = True
    shade_smooth_socket.attribute_domain = 'POINT'
    shade_smooth_socket.force_non_field = True
    shade_smooth_socket.description = "Shade Smooth"

    #Socket End Caps
    end_caps_socket = b2h_curves.interface.new_socket(name = "End Caps", in_out='INPUT', socket_type = 'NodeSocketBool')
    end_caps_socket.default_value = False
    end_caps_socket.attribute_domain = 'POINT'
    end_caps_socket.force_non_field = True
    end_caps_socket.description = "Fill Cap the end of the curve"

    #Socket Material
    material_socket = b2h_curves.interface.new_socket(name = "Material", in_out='INPUT', socket_type = 'NodeSocketMaterial')
    material_socket.attribute_domain = 'POINT'


    #initialize b2h_curves nodes
    #node Group Input
    group_input = b2h_curves.nodes.new("NodeGroupInput")
    group_input.name = "Group Input"

    #node Group Output
    group_output = b2h_curves.nodes.new("NodeGroupOutput")
    group_output.name = "Group Output"
    group_output.is_active_output = True

    #node Curve to Mesh
    curve_to_mesh = b2h_curves.nodes.new("GeometryNodeCurveToMesh")
    curve_to_mesh.name = "Curve to Mesh"

    #node Curve Circle
    curve_circle = b2h_curves.nodes.new("GeometryNodeCurvePrimitiveCircle")
    curve_circle.name = "Curve Circle"
    curve_circle.hide = True
    curve_circle.mode = 'RADIUS'
    #Radius
    curve_circle.inputs[4].default_value = 1.0

    #node Set Shade Smooth
    set_shade_smooth = b2h_curves.nodes.new("GeometryNodeSetShadeSmooth")
    set_shade_smooth.name = "Set Shade Smooth"
    set_shade_smooth.domain = 'FACE'
    #Selection
    set_shade_smooth.inputs[1].default_value = True

    #node Set Material
    set_material = b2h_curves.nodes.new("GeometryNodeSetMaterial")
    set_material.name = "Set Material"
    #Selection
    set_material.inputs[1].default_value = True

    #node Set Curve Radius
    set_curve_radius = b2h_curves.nodes.new("GeometryNodeSetCurveRadius")
    set_curve_radius.name = "Set Curve Radius"
    #Selection
    set_curve_radius.inputs[1].default_value = True

    #node Radius
    radius = b2h_curves.nodes.new("GeometryNodeInputRadius")
    radius.name = "Radius"

    #node Math
    math = b2h_curves.nodes.new("ShaderNodeMath")
    math.name = "Math"
    math.hide = True
    math.operation = 'MULTIPLY'
    math.use_clamp = False

    #node Switch
    switch = b2h_curves.nodes.new("GeometryNodeSwitch")
    switch.name = "Switch"
    switch.input_type = 'GEOMETRY'





    #Set locations
    group_input.location = (-1070.3681640625, -22.345272064208984)
    group_output.location = (765.7984619140625, 11.685195922851562)
    curve_to_mesh.location = (-6.463165283203125, 105.94974517822266)
    curve_circle.location = (-180.78964233398438, -81.6148681640625)
    set_shade_smooth.location = (172.38323974609375, 106.00166320800781)
    set_material.location = (565.7984619140625, 11.685195922851562)
    set_curve_radius.location = (-468.5692138671875, 90.4789810180664)
    radius.location = (-876.8484497070312, 116.18270874023438)
    math.location = (-706.3277587890625, 80.20171356201172)
    switch.location = (356.881591796875, -113.36476135253906)

    #Set dimensions
    group_input.width, group_input.height = 140.0, 100.0
    group_output.width, group_output.height = 140.0, 100.0
    curve_to_mesh.width, curve_to_mesh.height = 140.0, 100.0
    curve_circle.width, curve_circle.height = 140.0, 100.0
    set_shade_smooth.width, set_shade_smooth.height = 140.0, 100.0
    set_material.width, set_material.height = 140.0, 100.0
    set_curve_radius.width, set_curve_radius.height = 140.0, 100.0
    radius.width, radius.height = 140.0, 100.0
    math.width, math.height = 140.0, 100.0
    switch.width, switch.height = 140.0, 100.0

    #initialize b2h_curves links
    #set_curve_radius.Curve -> curve_to_mesh.Curve
    b2h_curves.links.new(set_curve_radius.outputs[0], curve_to_mesh.inputs[0])
    #curve_to_mesh.Mesh -> set_shade_smooth.Geometry
    b2h_curves.links.new(curve_to_mesh.outputs[0], set_shade_smooth.inputs[0])
    #group_input.Resolution -> curve_circle.Resolution
    b2h_curves.links.new(group_input.outputs[3], curve_circle.inputs[0])
    #curve_circle.Curve -> curve_to_mesh.Profile Curve
    b2h_curves.links.new(curve_circle.outputs[0], curve_to_mesh.inputs[1])
    #group_input.End Caps -> curve_to_mesh.Fill Caps
    b2h_curves.links.new(group_input.outputs[5], curve_to_mesh.inputs['Fill Caps'])
    #Add Scale input to CurveToMesh (only for Blender 4.5+)
    if 'Scale' in curve_to_mesh.inputs:
        b2h_curves.links.new(radius.outputs[0], curve_to_mesh.inputs['Scale'])
    #group_input.Shade Smooth -> set_shade_smooth.Shade Smooth
    b2h_curves.links.new(group_input.outputs[4], set_shade_smooth.inputs[2])
    #group_input.Material -> set_material.Material
    b2h_curves.links.new(group_input.outputs[6], set_material.inputs[2])
    #set_material.Geometry -> group_output.Geometry
    b2h_curves.links.new(set_material.outputs[0], group_output.inputs[0])
    #group_input.Geometry -> set_curve_radius.Curve
    b2h_curves.links.new(group_input.outputs[0], set_curve_radius.inputs[0])
    #radius.Radius -> math.Value
    b2h_curves.links.new(radius.outputs[0], math.inputs[0])
    #group_input.Scale -> math.Value
    b2h_curves.links.new(group_input.outputs[1], math.inputs[1])
    #math.Value -> set_curve_radius.Radius
    b2h_curves.links.new(math.outputs[0], set_curve_radius.inputs[2])
    #group_input.Curve to Mesh -> switch.Switch
    b2h_curves.links.new(group_input.outputs[2], switch.inputs[0])
    #set_curve_radius.Curve -> switch.False
    b2h_curves.links.new(set_curve_radius.outputs[0], switch.inputs[1])
    #set_shade_smooth.Geometry -> switch.True
    b2h_curves.links.new(set_shade_smooth.outputs[0], switch.inputs[2])
    #switch.Output -> set_material.Geometry
    b2h_curves.links.new(switch.outputs[0], set_material.inputs[0])
    return b2h_curves

def buildParticlesGeoNode():

    node_group = bpy.data.node_groups.new(type="GeometryNodeTree", name="B2H Particles")
        
    # Create and setup interface
    input_socket = node_group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    output_socket = node_group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    material_socket = node_group.interface.new_socket("Material", in_out='INPUT', socket_type='NodeSocketMaterial')


    scale_socket = node_group.interface.new_socket(
        name="Scale",
        description="Multiplier for particle radius/size",
        in_out='INPUT', 
        socket_type='NodeSocketFloat'
    )
 
    scale_socket.min_value = 0.0
    scale_socket.max_value = 10.0
    scale_socket.default_value = 1.0
    scale_socket.subtype = 'FACTOR'
    scale_socket.force_non_field = True




    # Create input/output nodes
    input_node = node_group.nodes.new('NodeGroupInput')
    input_node.location = (-400, 0)
    output_node = node_group.nodes.new('NodeGroupOutput')
    output_node.location = (400, 0)
    
    # Add Set Point Radius node
    set_point_radius = node_group.nodes.new('GeometryNodeSetPointRadius')
    set_point_radius.location = (0, 0)
    
    # Add Named Attribute node to read existing radius/pscale
    named_attribute = node_group.nodes.new('GeometryNodeInputRadius')
    #named_attribute.name = "Get Radius"
    #named_attribute.data_type = 'FLOAT'
    #named_attribute.inputs[0].default_value = "pscale"  # Common Houdini attribute for particle scale
    named_attribute.location = (-400, -150)
    
    # Add Math node for scaling
    math_multiply = node_group.nodes.new('ShaderNodeMath')
    math_multiply.operation = 'MULTIPLY'
    math_multiply.location = (-200, -150)
    
    # Add material node
    set_material = node_group.nodes.new('GeometryNodeSetMaterial')
    set_material.location = (200, 0)
    
    # Link nodes
    # Input geometry to set point radius
    node_group.links.new(input_node.outputs[input_socket.name], set_point_radius.inputs["Points"])
    
    # Get existing radius and multiply by scale
    node_group.links.new(named_attribute.outputs["Radius"], math_multiply.inputs[0])
    node_group.links.new(input_node.outputs[scale_socket.name], math_multiply.inputs[1])
    
    # Set the scaled radius
    node_group.links.new(math_multiply.outputs["Value"], set_point_radius.inputs["Radius"])
    
    # Connect to material node
    node_group.links.new(set_point_radius.outputs["Points"], set_material.inputs["Geometry"])
    node_group.links.new(input_node.outputs[material_socket.name], set_material.inputs["Material"])
    
    # Connect to output
    node_group.links.new(set_material.outputs["Geometry"], output_node.inputs[output_socket.name])

    return node_group


def buildPackedGeoNode():
    
    b2h_packed_primitives = bpy.data.node_groups.new(type = 'GeometryNodeTree', name = "B2H Packed Primitives")

    b2h_packed_primitives.color_tag = 'NONE'
    b2h_packed_primitives.description = ""
    

    b2h_packed_primitives.is_modifier = True

    #b2h_packed_primitives interface
    #Socket Geometry
    geometry_socket = b2h_packed_primitives.interface.new_socket(name = "Geometry", in_out='OUTPUT', socket_type = 'NodeSocketGeometry')
    geometry_socket.attribute_domain = 'POINT'

    #Socket Geometry
    geometry_socket_1 = b2h_packed_primitives.interface.new_socket(name = "Geometry", in_out='INPUT', socket_type = 'NodeSocketGeometry')
    geometry_socket_1.attribute_domain = 'POINT'

    #Socket Instance Collection
    instance_collection_socket = b2h_packed_primitives.interface.new_socket(name = "Meshes Collection", in_out='INPUT', socket_type = 'NodeSocketCollection')
    instance_collection_socket.attribute_domain = 'POINT'
    instance_collection_socket.hide_value = True

    #Socket Use Instance Material
    use_instance_material_socket = b2h_packed_primitives.interface.new_socket(name = "Use Instance Material", in_out='INPUT', socket_type = 'NodeSocketBool')
    use_instance_material_socket.default_value = False
    use_instance_material_socket.attribute_domain = 'POINT'
    use_instance_material_socket.force_non_field = True
    use_instance_material_socket.description = "Useful If you have Cd on the packed primitves. Otherwise use the material on each mesh seperatly"

    #Socket Material
    material_socket = b2h_packed_primitives.interface.new_socket(name = "Material", in_out='INPUT', socket_type = 'NodeSocketMaterial')
    material_socket.attribute_domain = 'POINT'


    #initialize b2h_packed_primitives nodes
    #node Group Output
    group_output = b2h_packed_primitives.nodes.new("NodeGroupOutput")
    group_output.name = "Group Output"
    group_output.is_active_output = True

    #node Instance on Points
    instance_on_points = b2h_packed_primitives.nodes.new("GeometryNodeInstanceOnPoints")
    instance_on_points.name = "Instance on Points"
    #Selection
    instance_on_points.inputs[1].default_value = True
    #Pick Instance
    instance_on_points.inputs[3].default_value = True

    #node Collection Info
    collection_info = b2h_packed_primitives.nodes.new("GeometryNodeCollectionInfo")
    collection_info.name = "Collection Info"
    collection_info.transform_space = 'ORIGINAL'
    #Separate Children
    collection_info.inputs[1].default_value = True
    #Reset Children
    collection_info.inputs[2].default_value = True

    #node Named Attribute
    named_attribute = b2h_packed_primitives.nodes.new("GeometryNodeInputNamedAttribute")
    named_attribute.name = "Named Attribute"
    named_attribute.data_type = 'QUATERNION'
    #Name
    named_attribute.inputs[0].default_value = "orient"

    #node Named Attribute.001
    named_attribute_001 = b2h_packed_primitives.nodes.new("GeometryNodeInputNamedAttribute")
    named_attribute_001.name = "Named Attribute.001"
    named_attribute_001.data_type = 'FLOAT_VECTOR'
    #Name
    named_attribute_001.inputs[0].default_value = "scale"

    #node Named Attribute.002
    named_attribute_002 = b2h_packed_primitives.nodes.new("GeometryNodeInputNamedAttribute")
    named_attribute_002.name = "Named Attribute.002"
    named_attribute_002.data_type = 'INT'
    #Name
    named_attribute_002.inputs[0].default_value = "instance_index"

    #node Delete Geometry
    delete_geometry = b2h_packed_primitives.nodes.new("GeometryNodeDeleteGeometry")
    delete_geometry.name = "Delete Geometry"
    delete_geometry.domain = 'POINT'
    delete_geometry.mode = 'ALL'

    #node Named Attribute.003
    named_attribute_003 = b2h_packed_primitives.nodes.new("GeometryNodeInputNamedAttribute")
    named_attribute_003.name = "Named Attribute.003"
    named_attribute_003.data_type = 'INT'
    #Name
    named_attribute_003.inputs[0].default_value = "slot"

    #node Compare
    compare = b2h_packed_primitives.nodes.new("FunctionNodeCompare")
    compare.name = "Compare"
    compare.data_type = 'INT'
    compare.mode = 'ELEMENT'
    compare.operation = 'EQUAL'
    # Blender 4.x exposes per-type sockets (A_INT/B_INT); Blender 5.x has
    # dynamically typed A/B sockets only. Resolve by identifier so both work.
    def _compare_socket(letter):
        for sock in compare.inputs:
            if sock.identifier == f"{letter}_INT":
                return sock
        return compare.inputs[letter]
    compare_a = _compare_socket("A")
    compare_b = _compare_socket("B")
    #B_INT
    compare_b.default_value = -1

    #node Boolean Math
    boolean_math = b2h_packed_primitives.nodes.new("FunctionNodeBooleanMath")
    boolean_math.name = "Boolean Math"
    boolean_math.operation = 'AND'

    #node Group Input.001
    group_input_001 = b2h_packed_primitives.nodes.new("NodeGroupInput")
    group_input_001.name = "Group Input.001"

    #node Group Input
    group_input = b2h_packed_primitives.nodes.new("NodeGroupInput")
    group_input.name = "Group Input"

    #node Set Material
    set_material = b2h_packed_primitives.nodes.new("GeometryNodeSetMaterial")
    set_material.name = "Set Material"
    #Selection
    set_material.inputs[1].default_value = True

    #node Remove Named Attribute
    remove_named_attribute = b2h_packed_primitives.nodes.new("GeometryNodeRemoveAttribute")
    remove_named_attribute.name = "Remove Named Attribute"
    #remove_named_attribute.pattern_mode = 'EXACT'
    #Name
    remove_named_attribute.inputs[-1].default_value = "orient"

    #node Remove Named Attribute.001
    remove_named_attribute_001 = b2h_packed_primitives.nodes.new("GeometryNodeRemoveAttribute")
    remove_named_attribute_001.name = "Remove Named Attribute.001"
    #remove_named_attribute_001.pattern_mode = 'EXACT'
    #Name
    remove_named_attribute_001.inputs[-1].default_value = "scale"

    #node Remove Named Attribute.002
    remove_named_attribute_002 = b2h_packed_primitives.nodes.new("GeometryNodeRemoveAttribute")
    remove_named_attribute_002.name = "Remove Named Attribute.002"
    #remove_named_attribute_002.pattern_mode = 'EXACT'
    #Name
    remove_named_attribute_002.inputs[-1].default_value = "slot"

    #node Group Input.002
    group_input_002 = b2h_packed_primitives.nodes.new("NodeGroupInput")
    group_input_002.name = "Group Input.002"

    #node Switch
    switch = b2h_packed_primitives.nodes.new("GeometryNodeSwitch")
    switch.name = "Switch"
    switch.input_type = 'GEOMETRY'

    #node Reroute
    reroute = b2h_packed_primitives.nodes.new("NodeReroute")
    reroute.name = "Reroute"



    #Set locations
    group_output.location = (2002.7921142578125, 71.26480865478516)
    instance_on_points.location = (537.8146362304688, 71.26480865478516)
    collection_info.location = (228.4493865966797, -44.74281311035156)
    named_attribute.location = (287.0609130859375, -370.11865234375)
    named_attribute_001.location = (326.6112365722656, -521.095703125)
    named_attribute_002.location = (258.94830322265625, -213.77073669433594)
    delete_geometry.location = (-515.4154052734375, 71.26480865478516)
    named_attribute_003.location = (-994.4566040039062, -113.20721435546875)
    compare.location = (-836.5155639648438, -112.8691635131836)
    boolean_math.location = (-670.7918090820312, -116.08551025390625)
    group_input_001.location = (57.196502685546875, -44.74281311035156)
    group_input.location = (-827.5440673828125, 71.26480865478516)
    set_material.location = (1513.13818359375, -110.36173248291016)
    remove_named_attribute.location = (736.8550415039062, 71.26480865478516)
    remove_named_attribute_001.location = (910.707763671875, 71.26480865478516)
    remove_named_attribute_002.location = (-343.1173095703125, 71.26480865478516)
    group_input_002.location = (1299.7186279296875, -110.36173248291016)
    switch.location = (1742.435791015625, 71.26480865478516)
    reroute.location = (1466.7261962890625, -34.56377029418945)

    #Set dimensions
    group_output.width, group_output.height = 140.0, 100.0
    instance_on_points.width, instance_on_points.height = 140.0, 100.0
    collection_info.width, collection_info.height = 140.0, 100.0
    named_attribute.width, named_attribute.height = 140.0, 100.0
    named_attribute_001.width, named_attribute_001.height = 140.0, 100.0
    named_attribute_002.width, named_attribute_002.height = 140.0, 100.0
    delete_geometry.width, delete_geometry.height = 140.0, 100.0
    named_attribute_003.width, named_attribute_003.height = 140.0, 100.0
    compare.width, compare.height = 140.0, 100.0
    boolean_math.width, boolean_math.height = 140.0, 100.0
    group_input_001.width, group_input_001.height = 140.0, 100.0
    group_input.width, group_input.height = 140.0, 100.0
    set_material.width, set_material.height = 140.0, 100.0
    remove_named_attribute.width, remove_named_attribute.height = 127.03411865234375, 100.0
    remove_named_attribute_001.width, remove_named_attribute_001.height = 129.80609130859375, 100.0
    remove_named_attribute_002.width, remove_named_attribute_002.height = 131.042236328125, 100.0
    group_input_002.width, group_input_002.height = 140.0, 100.0
    switch.width, switch.height = 140.0, 100.0
    reroute.width, reroute.height = 16.0, 100.0

    #initialize b2h_packed_primitives links
    #remove_named_attribute_002.Geometry -> instance_on_points.Points
    b2h_packed_primitives.links.new(remove_named_attribute_002.outputs[0], instance_on_points.inputs[0])
    #collection_info.Instances -> instance_on_points.Instance
    b2h_packed_primitives.links.new(collection_info.outputs[0], instance_on_points.inputs[2])
    #named_attribute.Attribute -> instance_on_points.Rotation
    b2h_packed_primitives.links.new(named_attribute.outputs[0], instance_on_points.inputs[5])
    #named_attribute_001.Attribute -> instance_on_points.Scale
    b2h_packed_primitives.links.new(named_attribute_001.outputs[0], instance_on_points.inputs[6])
    #named_attribute_002.Attribute -> instance_on_points.Instance Index
    b2h_packed_primitives.links.new(named_attribute_002.outputs[0], instance_on_points.inputs[4])
    #named_attribute_003.Attribute -> compare.A
    b2h_packed_primitives.links.new(named_attribute_003.outputs[0], compare_a)
    #boolean_math.Boolean -> delete_geometry.Selection
    b2h_packed_primitives.links.new(boolean_math.outputs[0], delete_geometry.inputs[1])
    #compare.Result -> boolean_math.Boolean
    b2h_packed_primitives.links.new(compare.outputs[0], boolean_math.inputs[1])
    #named_attribute_003.Exists -> boolean_math.Boolean
    b2h_packed_primitives.links.new(named_attribute_003.outputs[1], boolean_math.inputs[0])
    #group_input_001.Instance Collection -> collection_info.Collection
    b2h_packed_primitives.links.new(group_input_001.outputs[1], collection_info.inputs[0])
    #group_input.Geometry -> delete_geometry.Geometry
    b2h_packed_primitives.links.new(group_input.outputs[0], delete_geometry.inputs[0])
    #reroute.Output -> set_material.Geometry
    b2h_packed_primitives.links.new(reroute.outputs[0], set_material.inputs[0])
    #instance_on_points.Instances -> remove_named_attribute.Geometry
    b2h_packed_primitives.links.new(instance_on_points.outputs[0], remove_named_attribute.inputs[0])
    #remove_named_attribute.Geometry -> remove_named_attribute_001.Geometry
    b2h_packed_primitives.links.new(remove_named_attribute.outputs[0], remove_named_attribute_001.inputs[0])
    #delete_geometry.Geometry -> remove_named_attribute_002.Geometry
    b2h_packed_primitives.links.new(delete_geometry.outputs[0], remove_named_attribute_002.inputs[0])
    #group_input_002.Material -> set_material.Material
    b2h_packed_primitives.links.new(group_input_002.outputs[3], set_material.inputs[2])
    #switch.Output -> group_output.Geometry
    b2h_packed_primitives.links.new(switch.outputs[0], group_output.inputs[0])
    #reroute.Output -> switch.False
    b2h_packed_primitives.links.new(reroute.outputs[0], switch.inputs[1])
    #set_material.Geometry -> switch.True
    b2h_packed_primitives.links.new(set_material.outputs[0], switch.inputs[2])
    #group_input_002.Use Instance Material -> switch.Switch
    b2h_packed_primitives.links.new(group_input_002.outputs[2], switch.inputs[0])
    #remove_named_attribute_001.Geometry -> reroute.Input
    b2h_packed_primitives.links.new(remove_named_attribute_001.outputs[0], reroute.inputs[0])
    return b2h_packed_primitives

def buildSetMaterialsNode(name, material_names):
    node_group = bpy.data.node_groups.new(type="GeometryNodeTree", name=name)
    node_group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    node_group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    
    # Input/Output nodes (assuming they exist)
    input_node = node_group.nodes.new('NodeGroupInput')
    output_node = node_group.nodes.new('NodeGroupOutput')
    input_node.location = (0, 0)
    output_node.location = (200, 0)
    
    links = node_group.links
    
    prev_material_index = None
    for index, matname in enumerate(material_names):
        #node Set Material Index
        set_material_index = node_group.nodes.new("GeometryNodeSetMaterialIndex")
        set_material_index.name = "Set Material Index"
        #Material Index
        set_material_index.inputs[2].default_value = index
        set_material_index.location[0] = 200*(index+1)
        set_material_index.location[1] = 0
        
        #node Named Attribute
        named_attribute = node_group.nodes.new("GeometryNodeInputNamedAttribute")
        named_attribute.name = "Named Attribute"
        named_attribute.data_type = 'INT'
        #Name
        named_attribute.inputs[0].default_value = f"mat_{matname}"  
        named_attribute.location = (set_material_index.location[0] - 200 ,set_material_index.location[1] - 150) 

        links.new(named_attribute.outputs[0], set_material_index.inputs[1])

        if not prev_material_index:
            links.new(input_node.outputs[0], set_material_index.inputs[0])
        else:
            links.new(prev_material_index.outputs[0], set_material_index.inputs[0])

       
        
        prev_material_index = set_material_index
        
        
    output_node.location[0] = (len(material_names)+1) * 200
    links.new(prev_material_index.outputs[0], output_node.inputs[0])
    
    return node_group

def buildColorFixNode(name):
    
    node_group = bpy.data.node_groups.new(type="GeometryNodeTree", name=name)
    node_group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    node_group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    
    # Input/Output nodes (assuming they exist)
    input_node = node_group.nodes.new('NodeGroupInput')
    output_node = node_group.nodes.new('NodeGroupOutput')
    input_node.location = (-200, 0)
    output_node.location = (200, 0)

    # Named Attribute nodes
    na_color1 = node_group.nodes.new('GeometryNodeInputNamedAttribute')
    na_color1.location = (-600, -100)
    na_color1.data_type = 'FLOAT_VECTOR'
    na_color1.inputs[0].default_value = "color1"

    na_color2 = node_group.nodes.new('GeometryNodeInputNamedAttribute')
    na_color2.location = (-600, -200)
    na_color2.data_type = 'FLOAT_VECTOR'
    na_color2.inputs[0].default_value = "color2"

    # Separate XYZ nodes
    sep_xyz1 = node_group.nodes.new('ShaderNodeSeparateXYZ')
    sep_xyz1.location = (-400, -100)

    sep_xyz2 = node_group.nodes.new('ShaderNodeSeparateXYZ')
    sep_xyz2.location = (-400, -200)

    # Combine Color node
    combine_color = node_group.nodes.new('FunctionNodeCombineColor')
    combine_color.location = (-200, -100)
    


    # Store Named Attribute
    store_attr = node_group.nodes.new('GeometryNodeStoreNamedAttribute')
    store_attr.location = (0, 0)
    store_attr.data_type = 'FLOAT_COLOR'
    store_attr.domain = 'CORNER'
    store_attr.inputs[2].default_value = "displayColor"
    
    # Create all the links
    links = node_group.links
    # Connect color1 to first separate XYZ
    links.new(na_color1.outputs[0], sep_xyz1.inputs[0])
    # Connect color2 to second separate XYZ  
    links.new(na_color2.outputs[0], sep_xyz2.inputs[0])
    
    # Connect separated components to combine RGB
    links.new(sep_xyz1.outputs[0], combine_color.inputs[0])  # R
    links.new(sep_xyz1.outputs[1], combine_color.inputs[1])  # G
    links.new(sep_xyz2.outputs[0], combine_color.inputs[2])  # B
    links.new(sep_xyz2.outputs[1], combine_color.inputs[3])  # A

    # Connect geometry and combine color to store attribute
    links.new(input_node.outputs[0], store_attr.inputs[0])
    links.new(combine_color.outputs[0], store_attr.inputs[3])
    
    # Connect to output
    links.new(store_attr.outputs[0], output_node.inputs[0])
    
    return node_group