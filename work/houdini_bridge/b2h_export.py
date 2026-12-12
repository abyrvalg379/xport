import bpy
import math
import pathlib
import re
import os
from mathutils import Matrix
from pathlib import Path

# «Только недостающие пейлоады»: export_changed в Demo пересобирает /stage
# по всем персонажам, но уже существующие файлы не перезаписывает.
SKIP_EXISTING_PAYLOADS = False


def payload_write_needed(path):
    from . import bridge_payloads
    return bridge_payloads.write_needed(path, SKIP_EXISTING_PAYLOADS)


OFFSET = 1.5

data_paths = ['location', 'rotation_euler', 'scale']
array_indexs = [0, 1, 2]

houdini_parms = [
    ['tx', 'tz', 'ty'],
    ['rx', 'rz', 'ry'],
    ['sx', 'sz', 'sy']
]

OBJECT_TYPE_ICONS = {
        'MESH': 'OUTLINER_OB_MESH',
        'CURVE': 'OUTLINER_OB_CURVE',
        'CURVES': 'OUTLINER_OB_CURVES',
        'CAMERA': 'OUTLINER_OB_CAMERA',
        'EMPTY': 'OUTLINER_OB_EMPTY',
        'EMPTY_IMAGE': 'IMAGE_REFERENCE',
        
        'POINTCLOUD': 'OUTLINER_OB_POINTCLOUD',
        'VOLUME': 'OUTLINER_OB_VOLUME',
        'LIGHT': 'OUTLINER_OB_LIGHT',
        
        'SURFACE': 'OUTLINER_OB_SURFACE',
        'META': 'OUTLINER_OB_META',
        'FONT': 'OUTLINER_OB_FONT',
        'ARMATURE': 'OUTLINER_OB_ARMATURE',
        'LATTICE': 'OUTLINER_OB_LATTICE',
        'GPENCIL': 'OUTLINER_OB_GREASEPENCIL',
        'SPEAKER': 'OUTLINER_OB_SPEAKER',
        'LIGHT_PROBE': 'OUTLINER_OB_LIGHTPROBE',
        
        
    }


def get(obj, attr):
    """Retrieve a nested attribute from an object using dot notation."""
    for part in attr.split('.'):
        obj = getattr(obj, part)
    return obj




def extract_object_transform(ob, only_location=False) -> dict:

    
    frame_start = bpy.context.scene.frame_start
    frame_end = bpy.context.scene.frame_end
    current_frame = bpy.context.scene.frame_current
    paths = data_paths[:1] if only_location else data_paths
    
    export_animation = bpy.context.scene.bridge.export_animation
    frame_range = range(frame_start, frame_end + 1) if export_animation else [current_frame]
    
    # Collect all values per frame
    all_values = {}
    for path_index, data_path in enumerate(paths):
        for axis in array_indexs:
            parm_name = houdini_parms[path_index][axis]
            all_values[parm_name] = []
    
    # Sample frames
    for frame in frame_range:
        #print("Frame:",frame)
        bpy.context.scene.frame_set(frame)
        world_matrix = ob.matrix_world.copy()
        loc = world_matrix.translation.copy()
        rot = world_matrix.to_euler()
        scale = world_matrix.to_scale()
        
        for path_index, data_path in enumerate(paths):
            for axis in array_indexs:
                parm_name = houdini_parms[path_index][axis]
                
                if path_index == 0:  # location
                    value = loc[axis]
                elif path_index == 1:  # rotation
                    value = rot[axis]
                else:  # scale
                    value = scale[axis]
                
                # Apply conversions
                if axis == 1 and path_index != 2:  # Flip Z-axis (except for scale)
                    value *= -1
                if path_index == 1:  # rotation
                    value = math.degrees(value)
                    if axis == 0 and ob.type in ['CAMERA']:
                        value -= 90
                
                frame_val = frame if export_animation else 0
                all_values[parm_name].append((frame_val, value))
    
    # Restore original frame
    bpy.context.scene.frame_set(current_frame)
    
    # Build final dict
    transform_dict = []

    # Add rotation order
    if not only_location:
        transform_dict.append({
            'parm': 'rOrd',
            'data_path': "",
            'axis': 0,
            'values': [(0, 1)]
        })

    for path_index, data_path in enumerate(paths):
        for axis in array_indexs:
            parm_name = houdini_parms[path_index][axis]
            transform_dict.append({
                'parm': parm_name,
                'data_path': data_path,
                'axis': axis,
                'values': all_values[parm_name]
            })


    
    # After building transform_dict, optimize non-changing values
    for item in transform_dict:
        if len(item['values']) > 1:
            # Check if all values are the same
            first_value = item['values'][0][1]  # Get the actual value (not frame)
            if all(abs(val[1] - first_value) < 0.00001 for val in item['values']):
                # All values are essentially the same, keep only first with frame 0
                item['values'] = [(0, first_value)]
    
    
    
    return transform_dict


def extract_object_transform2(ob, only_location=False) -> dict:

    paths = data_paths[:1] if only_location else data_paths
    transform_dict = []
    
    # Get current frame transform
    world_matrix = ob.matrix_world.copy()
    loc = world_matrix.translation.copy()
    rot = world_matrix.to_euler()
    scale = world_matrix.to_scale()
    
    # Process transform components
    for path_index, data_path in enumerate(paths):
        for axis in array_indexs:
            # Extract component value
            if path_index == 0:  # location
                value = loc[axis]
            elif path_index == 1:  # rotation
                value = rot[axis]
            else:  # scale
                value = scale[axis]
            
            # Apply conversions
            if axis == 1 and path_index != 2:  # Flip Z-axis (except for scale)
                value *= -1
            if path_index == 1:  # rotation
                value = math.degrees(value)
                if axis == 0 and ob.type in ['CAMERA']:
                    value -= 90
            
            transform_dict.append({
                'parm': houdini_parms[path_index][axis],
                'data_path': data_path,
                'axis': axis,
                'values': [(0, value)],
                'is_animated': True
            })
    
    # Add rotation order
    transform_dict.append({
        'parm': 'rOrd',
        'data_path': "",
        'axis': 0,
        'values': [(0, 1)]
    })
    
    return transform_dict


def extract_object_transform3(ob, only_location=False) -> dict:
    import time
    start_time = time.time()
    
    frame_start = bpy.context.scene.frame_start
    frame_end = bpy.context.scene.frame_end
    paths = data_paths[:1] if only_location else data_paths
    transform_dict = []
    
    # Debug timing
    def log_time(label):
        elapsed = time.time() - start_time
        print(f"[DEBUG] {label}: {elapsed:.4f}s")
    
    log_time("Function start")
    
    # Quick check if object has any animation data or animated parents
    def has_animation_potential(obj):
        # Check if object has animation data
        if obj.animation_data:
            # Check for action
            if obj.animation_data.action:
                return True
            # Check for drivers
            if obj.animation_data.drivers:
                return True
        
        # Check if object has constraints that might cause animation
        if obj.constraints:
            for constraint in obj.constraints:
                if constraint.mute == False:
                    return True
        
        # Check if object has a parent that might animate it
        if obj.parent:
            return True
        
        return False
    
    # First, check if the object could be animated at all
    animation_potential = has_animation_potential(ob)
    
    # Set threshold value here so it's accessible throughout the function
    threshold = 0.0001
    
    if not animation_potential:
        # Object has no animation data, constraints or parent - just use current frame
        is_animated = False
        frames_to_process = [frame_start]
        log_time("Animation detection skipped - no animation potential")
    else:
        # Check all frames for animation
        is_animated = False
    
    # Get reference frame matrix
    bpy.context.scene.frame_set(frame_start)
    reference_matrix = ob.matrix_world.copy()
    log_time("Reference matrix fetched")
    
    # Check every frame against the reference frame
    for frame in range(frame_start + 1, frame_end + 1):
        bpy.context.scene.frame_set(frame)
        current_matrix = ob.matrix_world.copy()
        
        # Compare with reference frame
        for i in range(4):
            for j in range(4):
                if abs(current_matrix[i][j] - reference_matrix[i][j]) > threshold:
                    is_animated = True
                    break
            if is_animated:
                break
        if is_animated:
            break  # Exit early if animation is detected
    
    log_time("Animation detection complete (checked all frames)")
    
    log_time(f"Animation detection complete: {is_animated}")
    
    # Set frames to process
    frames_to_process = range(frame_start, frame_end+1) if is_animated else [frame_start]
    
    # Cache transforms to avoid redundant calculations
    cached_transforms = {}
    for frame in frames_to_process:
        bpy.context.scene.frame_set(frame)
        world_matrix = ob.matrix_world.copy()
        cached_transforms[frame] = {
            'loc': world_matrix.translation.copy(),
            'rot': world_matrix.to_euler(),
            'scale': world_matrix.to_scale()
        }
    
    log_time(f"Matrix caching complete for {len(frames_to_process)} frames")
    
    # Process the cached data
    for path_index, data_path in enumerate(paths):
        for axis in array_indexs:
            values = []
            is_component_animated = False
            first_value = None
            
            # Extract values for all frames
            for frame in frames_to_process:
                # Extract component from cached data
                if path_index == 0:  # location
                    value = cached_transforms[frame]['loc'][axis]
                elif path_index == 1:  # rotation
                    value = cached_transforms[frame]['rot'][axis]
                else:  # scale
                    value = cached_transforms[frame]['scale'][axis]
                
                # Apply conversion
                if axis == 1 and path_index != 2:  # Flip Z-axis (except for scale)
                    value *= -1
                if path_index == 1:  # rotation
                    value = math.degrees(value)
                    if axis == 0 and ob.type in ['CAMERA']:
                        value -= 90
                
                # Store first value for comparison
                if first_value is None:
                    first_value = value
                # Check if this component is animated (beyond threshold)
                elif not is_component_animated and abs(value - first_value) > threshold:
                    is_component_animated = True
                
                frame_val = frame if is_animated else 0
                values.append((frame_val, value))
            
            # For non-animated components, use single value
            if is_animated and not is_component_animated:
                values = [(0, values[0][1])]
                
            transform_dict.append({
                'parm': houdini_parms[path_index][axis],
                'data_path': data_path,
                'axis': axis,
                'values': values,
                'is_animated': is_component_animated
            })
    
    log_time("Transform data processing complete")
    
    # Add rotation order
    transform_dict.append({
        'parm': 'rOrd',
        'data_path': "",
        'axis': 0,
        'values': [(0, 1)]
    })
    
    log_time("Function complete")
    return transform_dict
            
def extract_properties(ob_data, map) -> dict:

    frame_start = bpy.context.scene.frame_start
    frame_end = bpy.context.scene.frame_end

    properties_dict = []
    for property, parm_name in map.items():
        values = []
        value = get(ob_data, property)

        # Convert Color objects to tuple
        if str(type(value).__name__) == 'Color':
            value = tuple(value[:3])

        values.append((0, value))

        if bpy.context.scene.bridge.export_animation and ob_data.animation_data and ob_data.animation_data.action:
            # Find all fcurves for this property

            related_fcurves = []

            if bpy.app.version >= (5, 0, 0):
                slot = ob_data.animation_data.action_slot
                if slot and ob_data.animation_data.action.layers:
                    try:
                        strip = ob_data.animation_data.action.layers[0].strips[0]
                        channelbag = strip.channelbag(slot)
                        related_fcurves = [fc for fc in channelbag.fcurves if fc.data_path == property]
                    except (IndexError, AttributeError):
                        pass
            else:
                related_fcurves = [fc for fc in ob_data.animation_data.action.fcurves if fc.data_path == property]
            
            
            if related_fcurves:
                # Check if any fcurve is animated
                is_animated = any(len(fc.keyframe_points) > 1 or fc.driver or len(fc.modifiers) > 0 
                                    for fc in related_fcurves)
                
                if is_animated:
                    values = []
                    for frame in range(frame_start, frame_end+1):
                        if len(related_fcurves) == 1:
                            frame_value = related_fcurves[0].evaluate(frame)
                        else:
                            frame_value = tuple(fc.evaluate(frame) for fc in related_fcurves)
                        
                        values.append((frame, frame_value))
        

        properties_dict.append({
            'parm': parm_name,
            'data_path': property,
            'axis': 0,
            'values': values
        })
    
    return properties_dict



def get_keyframes(obj, property):
    if not obj.animation_data:
        return None
    

    # Check for driver first
    driver_fc = next((d for d in obj.animation_data.drivers if d.data_path == property), None)
    if driver_fc:
        if driver_fc.mute:
            return None
        frame_start = bpy.context.scene.frame_start
        frame_end = bpy.context.scene.frame_end

        keyframes = []
        current_frame = bpy.context.scene.frame_current
        for f in range(frame_start, frame_end + 1):
            bpy.context.scene.frame_set(f)
            value = getattr(obj, property)
            keyframes.append((f, value))
        
        bpy.context.scene.frame_set(current_frame)  # Restore original frame
        return keyframes

        return [(f, driver_fc.evaluate(f)) for f in range(frame_start, frame_end + 1)]
    

    fc = get_fcurve(obj, property)

    if not fc:
        return None
    
    if fc.mute:
        return None
    
    return [(kp.co[0], kp.co[1]) for kp in fc.keyframe_points]



def get_fcurve(obj, property):

    if not obj.animation_data:
        return None
    
    if not obj.animation_data.action:
        return None
    
    fc = None
    
    if bpy.app.version >= (5, 0, 0):
        slot = obj.animation_data.action_slot
        if slot and obj.animation_data.action.layers:
            try:
                strip = obj.animation_data.action.layers[0].strips[0]
                channelbag = strip.channelbag(slot)
                fc = next((fc for fc in channelbag.fcurves if fc.data_path == property), None)
            except (IndexError, AttributeError):
                pass
    else:
        fc = next((fc for fc in obj.animation_data.action.fcurves if fc.data_path == property), None)
    

    return fc


def remove_fcurve(obj, property):
    if obj is None or not obj.animation_data or not obj.animation_data.action:
        return
    
    if bpy.app.version >= (5, 0, 0):
        slot = obj.animation_data.action_slot
        if slot and obj.animation_data.action.layers:
            try:
                strip = obj.animation_data.action.layers[0].strips[0]
                channelbag = strip.channelbag(slot)
                fc = next((fc for fc in channelbag.fcurves if fc.data_path == property), None)
                if fc:
                    channelbag.fcurves.remove(fc)
            except (IndexError, AttributeError) as e:
                print(f"Error: {e}")
    else:
        fc = obj.animation_data.action.fcurves.find(property)
        if fc:
            obj.animation_data.action.fcurves.remove(fc)


def set_node_parms(hou, node, properties_dict):

    for item in properties_dict:
        parm_name = item['parm']
        values = item['values']

        frame, value = values[0]

        if len(values) == 1:
            # Not animated paramater

            if isinstance(value, tuple) and len(value) == 3:
                # For RGB colors, set each component
                if node.parm(parm_name + 'r') is None:
                    continue
                node.parm(parm_name + 'r').set(value[0])
                node.parm(parm_name + 'g').set(value[1])
                node.parm(parm_name + 'b').set(value[2])
            else:
                if node.parm(parm_name) is None:
                    continue
                node.parm(parm_name).set(value)

        else:
            # Animated parameter - set using keyframes
            if node.parm(parm_name) is None:
                return
            if isinstance(values[0][1], tuple) and len(values[0][1]) == 3:
                # Color/RGB - separate keyframes for each component
                r_keys, g_keys, b_keys = [], [], []
                for frame, (r, g, b) in values:
                    for keys, val in [(r_keys, r), (g_keys, g), (b_keys, b)]:
                        key = hou.Keyframe()
                        key.setFrame(frame)
                        key.setValue(val)
                        keys.append(key)
                
                node.parm(parm_name + 'r').setKeyframes(tuple(r_keys))
                node.parm(parm_name + 'g').setKeyframes(tuple(g_keys))
                node.parm(parm_name + 'b').setKeyframes(tuple(b_keys))
            else:
                # Single value
                hkeyframes = []
                for frame, value in values:
                    key = hou.Keyframe()
                    key.setFrame(frame)
                    key.setValue(value)
                    hkeyframes.append(key)
                node.parm(parm_name).setKeyframes(tuple(hkeyframes))

def b2h_uid(ob):
    """Stable unique id for an object: session_uid is just a small
    per-session integer and collides across sessions/objects, which
    made exports overwrite each other's imports."""
    import uuid as _uuid
    if 'b2h_uid' not in ob:
        # 10-digit stable int: fits HDA IntParm spares (b2hId)
        # and makes collision-free file names
        ob['b2h_uid'] = str(_uuid.uuid4().int % 2000000000)
    return ob['b2h_uid']


def extract_transform_stage(ob):
    """Transform track for /stage LOPs: conv @ matrix_world with the
    convention verified for the lights (world basis only - both Blender
    and USD look down local -Z). Sampled per frame when export_animation
    is on; constant tracks collapse to one static value. Returns the
    set_node_parms dict shape (rOrd=0 matches to_euler('XYZ'))."""
    frame_start = bpy.context.scene.frame_start
    frame_end = bpy.context.scene.frame_end
    current = bpy.context.scene.frame_current
    export_animation = bpy.context.scene.bridge.export_animation
    frames = (range(frame_start, frame_end + 1) if export_animation
              else [current])
    # Z-up (Blender) <-> Y-up (Houdini/USD): swap Y/Z
    conv = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
    tracks = {k: [] for k in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz',
                              'sx', 'sy', 'sz')}
    try:
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            mh = conv @ ob.matrix_world
            loc = mh.to_translation()
            rot = mh.to_euler('XYZ')
            scl = mh.to_scale()
            fv = frame if export_animation else 0
            vals = {'tx': loc.x, 'ty': loc.y, 'tz': loc.z,
                    'rx': math.degrees(rot.x), 'ry': math.degrees(rot.y),
                    'rz': math.degrees(rot.z),
                    'sx': scl.x, 'sy': scl.y, 'sz': scl.z}
            for key, val in vals.items():
                tracks[key].append((fv, float(val)))
    finally:
        bpy.context.scene.frame_set(current)
    out = [{'parm': 'rOrd', 'values': [(0, 0)]}]
    for key, series in tracks.items():
        first = series[0][1]
        const = True
        if len(series) > 1:
            const = all(abs(v - first) < 1e-5 for _, v in series[1:])
        out.append({'parm': key,
                    'values': [(0, first)] if const else series})
    return out


def export_cameras(hou, cams, stage_mirror=False):
    
    
    def build_houdini_background_image_expression(filepath, image_user):
        # Get clean filename and path
        path = pathlib.Path(bpy.path.abspath(filepath)).resolve()
        parent = str(path.parent)
        filename = path.name

        # Find all numbers before a dot, take the last one
        matches = re.findall(r'(\d+)\.', filename)
        if not matches:
            return str(path), None

        # Get frame number and its padding
        frame_number = matches[-1]
        padding = len(frame_number)

        # Create Houdini path with frame expression
        frame_expr = f'`padzero({padding}, $FF-{image_user.frame_start}+{image_user.frame_offset}+1)`'
        sequence_name = filename.replace(frame_number, frame_expr)
        
        return f"{parent}/{sequence_name}", int(frame_number)

    
    property_parm_map = {
        # Blender Property Name: Houdini Parameter Name
        'lens': 'focal',
        'shift_x': 'winx',
        'shift_y': 'winy',
        'clip_start': 'near',
        'clip_end': 'far',
        'dof.aperture_fstop': 'fstop',
        'dof.focus_distance': 'focus',
        'ortho_scale': 'orthowidth',
    }

    

    if stage_mirror or bpy.context.scene.bridge.camera_type != 'OBJ':
        # /stage: an /obj cam is invisible to Solaris, so a camera LOP is
        # wanted for the LOP pipeline - stage_mirror covers camera_type
        # 'OBJ' when the export builds /stage (parity with the lights)
        node_level = hou.node('/stage')
        cam_type = 'camera'
    else: # /obj
        node_level = hou.node('/obj')
        cam_type = 'cam'

    
    network_editor = getNetworkEditor(hou)
    network_editor.cd(node_level.path())
    top_right = goodPosition(hou, node_level=node_level.path())

    
    for index, cam in enumerate(cams):
        
        update_progress((index+1)/(len(cams)+1), "Exporting Cameras...")
        
        uuid = int(b2h_uid(cam))
        print('Object uuid:', uuid)

        
        node = None
        for child in node_level.children():
            if child.type().name() == cam_type: # Camera node
                if child.parm('b2hId') and child.parm('b2hId').eval() == uuid: # Found the matching node
                    print(f"Found the uuid: {child.parm('b2hId').eval()}")
                    node = child
                    break
        
        
        # Create new node
        name = safe_houdini_name(cam.name)
        if not node or bpy.context.scene.bridge.new_version:
            node = node_level.createNode(cam_type, name)
            
            if node.name() != name:
                node.setName(f"{name}_1", unique_name=True)

            #node.moveToGoodPosition()
            node.setPosition(top_right)
            top_right[1] -= 1

            
            
            # Store the object uuid
            node.addSpareParmTuple(hou.IntParmTemplate(
                "b2hId", 
                "Bridge uuid", 
                1,
                is_hidden=True,
                help='Used by the bridge to reload objects and not create new ones every export!'))
            
            node.parm("b2hId").set(uuid)
        else:
            # Lets clear all transform animation and reload it
            node.setDisplayFlag(0)
            node.parm('tx').deleteAllKeyframes()
            node.parm('ty').deleteAllKeyframes()
            node.parm('tz').deleteAllKeyframes()
            
            node.parm('rx').deleteAllKeyframes()
            node.parm('ry').deleteAllKeyframes()
            node.parm('rz').deleteAllKeyframes()
            
            node.parm('sx').deleteAllKeyframes()
            node.parm('sy').deleteAllKeyframes()
            node.parm('sz').deleteAllKeyframes()
            

        node.setCurrent(1, clear_all_selected=False)
        network_editor.homeToSelection()
            

        ### Set Transform (location, euler rotation, scale)
        if cam_type == 'camera':
            transform_data = extract_transform_stage(cam)
        else:
            transform_data = extract_object_transform(cam)
        set_node_parms(hou, node, transform_data)
        

        ### Set static properties
        cam_data = cam.data
        if cam_type == 'camera':
            stage_prop_map = {
                'lens': 'focalLength',
                'dof.focus_distance': 'focusDistance',
                'dof.aperture_fstop': 'fStop',
            }
            properties_dict = extract_properties(cam_data, stage_prop_map)
        else:
            properties_dict = extract_properties(cam_data,
                                                 property_parm_map)


        # Camera dimensions (not present on the /stage camera LOP)
        res_x = bpy.context.scene.render.resolution_x
        res_y = bpy.context.scene.render.resolution_y
        for _pn, _val in (('resx', res_x), ('resy', res_y)):
            _p = node.parm(_pn)
            if _p is not None:
                try:
                    _p.set(_val)
                except Exception:
                    pass

        # Camera type
        camera_type = cam_data.type
        _p = node.parm('projection')
        if _p is not None:
            try:
                _p.set(0 if camera_type == 'PERSP' else 1)
            except Exception:
                # /stage camera LOP uses a string menu
                try:
                    _p.set('perspective' if camera_type == 'PERSP'
                           else 'orthographic')
                except Exception:
                    pass


        ### Set Animateable properties
        set_node_parms(hou, node, properties_dict)


        # Calculate Aperture correctly
        sensor_fit = cam_data.sensor_fit
        sensor_width = cam_data.sensor_width
        sensor_height = cam_data.sensor_height

        if sensor_fit == 'HORIZONTAL':
            aperture = sensor_width
        elif sensor_fit == 'VERTICAL':
            aperture = sensor_height * res_x / res_y
        elif sensor_fit == 'AUTO':
            aperture = sensor_width
            if res_x < res_y:
                aperture *= res_x / res_y # Still need to figure out why this is needed
        if cam_type == 'camera':
            # USD camera: explicit horizontal aperture (vertical comes
            # from the aperture=setratio expression via aspect fields),
            # lens shift as aperture offsets, clip as clippingRange pair.
            _ah = float(aperture)
            for _pn, _val in (
                    ('horizontalAperture', _ah),
                    ('horizontalApertureOffset',
                     float(cam_data.shift_x) * _ah),
                    ('verticalApertureOffset',
                     float(cam_data.shift_y) * _ah * res_y / res_x)):
                _p = node.parm(_pn)
                if _p is not None:
                    try:
                        _p.set(_val)
                    except Exception:
                        pass
            for _pn, _val in (('aspectratiox', float(res_x)),
                              ('aspectratioy', float(res_y))):
                _p = node.parm(_pn)
                if _p is not None:
                    try:
                        _p.set(_val)
                    except Exception:
                        pass
            _pt = node.parmTuple('clippingRange')
            if _pt is not None:
                try:
                    _pt.set((float(cam_data.clip_start),
                             float(cam_data.clip_end)))
                except Exception:
                    pass
        else:
            _p = node.parm('aperture')
            if _p is not None:
                try:
                    _p.set(aperture)
                except Exception:
                    pass



        node.setDisplayFlag(1)



        # Set Background Image
        if node.parm('vm_background') is not None and \
                len(cam_data.background_images) > 0:
          try:
            background_image = cam_data.background_images[0]
            if background_image.source == 'IMAGE':
                image = background_image.image
                if image:
                    image_type = image.source
                    if image_type == 'SEQUENCE':
                        image_user = background_image.image_user
                        hpath = build_houdini_background_image_expression(image.filepath, image_user)
                        node.parm('vm_background').set(hpath[0])


                    else:
                        abspath = bpy.path.abspath(image.filepath)
                        path = str(pathlib.Path(abspath).resolve())
                        node.parm('vm_background').set(path)

                    show_image = background_image.show_background_image
                    show_all_images = cam_data.show_background_images
                    node.parm("vm_bgenable").set(show_image and show_all_images)
          except Exception:
              # /stage camera LOP has no background-image parms
              pass

def export_empties(hou, empties, as_nulls=False, combine_nulls=False):
    
    bpy.context.scene.bridge.export_message = "Exporting Empties..."
    
    property_parm_map = {
        # Blender Property Name: Houdini Parameter Name
        'empty_display_size': 'geoscale',
    }

    network_editor = getNetworkEditor(hou)
    
    object_level = hou.node('/obj')
    
    top_right = goodPosition(hou)
    
    if as_nulls:
        
        nodes = []
        for index, empty in enumerate(empties):
            
            update_progress((index+1)/(len(empties)+1), "Exporting Empties...")
            
            uuid = int(b2h_uid(empty))
            print('Object uuid:', uuid)
            
            node = None
            for child in object_level.children():
                if child.type().name() == 'null':
                    if child.parm('b2hId') and child.parm('b2hId').eval() == uuid:
                        # Found the matching node
                        node = child
                        break
        
            
            # Create new node
            name = safe_houdini_name(empty.name)
            if not node or bpy.context.scene.bridge.new_version:
                node = object_level.createNode('null', name)
                
                if node.name() != name:
                    print("node name:", node.name())
                    node.setName(f"{name}_1", unique_name=True)

                #node.moveToGoodPosition()
                node.setPosition(top_right)
                top_right[1] -= 1

                
                # Store the object uuid
                node.addSpareParmTuple(hou.IntParmTemplate(
                    "b2hId", 
                    "Bridge uuid", 
                    1,
                    is_hidden=True,
                    help='Used by the bridge to reload objects and not create new ones every export!'))
            
                node.parm("b2hId").set(uuid)
            else:
                # Lets clear all transform animation and reload it
                node.parm('tx').deleteAllKeyframes()
                node.parm('ty').deleteAllKeyframes()
                node.parm('tz').deleteAllKeyframes()
                
                node.parm('rx').deleteAllKeyframes()
                node.parm('ry').deleteAllKeyframes()
                node.parm('rz').deleteAllKeyframes()
                
                node.parm('sx').deleteAllKeyframes()
                node.parm('sy').deleteAllKeyframes()
                node.parm('sz').deleteAllKeyframes()
                
            
            node.setCurrent(1, clear_all_selected=False)
            network_editor.homeToSelection()
            # Set (or update) the transform and properties of the nulls
            

            ### Set Transform (location, euler rotation, scale)
            transform_data = extract_object_transform(empty)
            set_node_parms(hou, node, transform_data)


            ### Set Animateable properties
            properties_dict = extract_properties(empty, property_parm_map)

            # Scale the empty display size by 2 to match Houdini
            for item in properties_dict:
                if item['data_path'] == 'empty_display_size':
                    item['values'][0] = (item['values'][0][0], item['values'][0][1] * 2)
                    break

            set_node_parms(hou, node, properties_dict)
            
            nodes.append(node)
         
         
        # Combine all created nulls to a subnetwork   
        if combine_nulls:
            subnet = object_level.collapseIntoSubnet(nodes, subnet_name=f"{len(empties)}_Empties")
            subnet.setPosition(top_right)
            top_right[1] -= 1

            subnet.setCurrent(1, clear_all_selected=False)
            network_editor.homeToSelection()


        
            
            
    # Export as a sop add node with points
    else:


        # idempotent re-export: refresh the existing points geo instead
        # of stacking points1, points2, ... on every export
        import re as _re
        for _old in list(object_level.children()):
            if _old.type().name() == 'geo' and \
                    _re.match(r'^points\d*$', _old.name()):
                _old.destroy()
        points = object_level.createNode('geo', 'points')
        #points.moveToGoodPosition()
        points.setPosition(top_right)

        points.setCurrent(1, clear_all_selected=False)
        network_editor.homeToSelection()
        
        add_node = points.createNode('add')
        
        #add_node.setSelected(1)
        
        for index, empty in enumerate(empties):
            
            add_node.parm("points").insertMultiParmInstance(index)
            
            transform_data = extract_object_transform(empty, only_location=True)
            
            # Rename t paramter to pt{index}
            for item in transform_data:
                if item['parm'] in ['tx', 'ty', 'tz']:
                    item['parm'] = item['parm'].replace('t', f'pt{index}')

            
            set_node_parms(hou, add_node, transform_data)
            
            # Set name attribute to the Empty object name
        

        #points.setCurrent(1, clear_all_selected=False)
        #network_editor.cd('/obj')
        #network_editor.homeToSelection()

        return
        
        
def export_empty_images(hou, empties):    
    
    
    object_level = hou.node('/obj')
    
    top_right = goodPosition(hou)
        
    for index, empty in enumerate(empties):
        
        update_progress((index+1)/(len(empties)+1), "Exporting Image References...")
        
        uuid = int(b2h_uid(empty))
        print('Object uuid:', uuid)
        
        node = None
        for child in object_level.children():
            if child.type().name() == 'cop2plane':
                if child.parm('b2hId') and child.parm('b2hId').eval() == uuid:
                    # Found the matching node
                    node = child
                    break
    

        # Create new node
        name = safe_houdini_name(empty.name)
        if not node or bpy.context.scene.bridge.new_version:
            node = object_level.createNode('cop2plane', name)
            
            if node.name() != name:
                node.setName(f"{name}_1", unique_name=True)

            #node.moveToGoodPosition()
            node.setPosition(top_right)
            top_right[1] -= 1
            
            # Store the object uuid
            node.addSpareParmTuple(hou.IntParmTemplate(
                "b2hId", 
                "Bridge uuid", 
                1,
                is_hidden=True,
                help='Used by the bridge to reload objects and not create new ones every export!'))
        
            
            node.parm("b2hId").set(uuid)
        else:
                # Lets clear all transform animation and reload it
                node.parm('tx').deleteAllKeyframes()
                node.parm('ty').deleteAllKeyframes()
                node.parm('tz').deleteAllKeyframes()
                
                node.parm('rx').deleteAllKeyframes()
                node.parm('ry').deleteAllKeyframes()
                node.parm('rz').deleteAllKeyframes()
                
                node.parm('sx').deleteAllKeyframes()
                node.parm('sy').deleteAllKeyframes()
                node.parm('sz').deleteAllKeyframes()
            
            
            
        
        # Set (or update) the transform and properties of the nulls
        

        ### Set Transform (location, euler rotation, scale)
        transform_data = extract_object_transform(empty)
        set_node_parms(hou, node, transform_data)


        
        # Set the image filepath
        filepath = bpy.path.abspath(empty.data.filepath)
        opacity = empty.color[3]
        display_size = empty.empty_display_size
        
        node.parm('scale').set(display_size)
        
        node.parm('copfile').set(filepath)
        node.parm('alpha').set(opacity)
        node.parm('orient').set('top')
        
        ### Set Animateable properties
        # properties_dict = extract_properties(empty, property_parm_map)

        # Scale the empty display size by 2 to match Houdini
        # for item in properties_dict:
        #     if item['data_path'] == 'empty_display_size':
        #         item['values'][0] = (item['values'][0][0], item['values'][0][1] * 2)
        #         break

        # set_node_parms(hou, node, properties_dict)
                
            
def export_lights(hou, lights):
    

    bpy.context.scene.bridge.export_message = "Exporting Lights..."
    
    property_parm_map = {
        # Blender Property Name: Houdini Parameter Name
        'energy': 'light_intensity',
        'color': 'light_color',
    }
    
    object_level = hou.node('/obj')

    network_editor = getNetworkEditor(hou)
    
    top_right = goodPosition(hou)
    
    for index, light in enumerate(lights):
        
        update_progress((index+1)/(len(lights)+1), "Exporting Lights...")
        
        uuid = int(b2h_uid(light))
        
        node = None
        for child in object_level.children():
            if child.parm('b2hId') and child.parm('b2hId').eval() == uuid: # Found the matching node
                print(f"Found the uuid: {child.parm('b2hId').eval()}")
                node = child
                break
        
        
        # Create new node
        if not node or bpy.context.scene.bridge.new_version:

            name = safe_houdini_name(light.name)
            node = object_level.createNode('hlight::2.0', name)
            
            if node.name() != name:
                node.setName(f"{name}_1", unique_name=True)

            #node.moveToGoodPosition()
            node.setPosition(top_right)
            top_right[1] -= 1
            
            # Store the object uuid
            node.addSpareParmTuple(hou.IntParmTemplate(
                "b2hId", 
                "Bridge uuid", 
                1,
                is_hidden=True,
                help='Used by the bridge to reload objects and not create new ones every export!'))
            
            node.parm("b2hId").set(uuid)
        else:
            # Lets clear all transform animation and reload it
            node.parm('tx').deleteAllKeyframes()
            node.parm('ty').deleteAllKeyframes()
            node.parm('tz').deleteAllKeyframes()
            
            node.parm('rx').deleteAllKeyframes()
            node.parm('ry').deleteAllKeyframes()
            node.parm('rz').deleteAllKeyframes()

            node.parm('light_colorr').deleteAllKeyframes()
            node.parm('light_colorg').deleteAllKeyframes()
            node.parm('light_colorb').deleteAllKeyframes()

            node.parm('light_intensity').deleteAllKeyframes()

            node.parm("coneangle").deleteAllKeyframes()

            node.parm("vm_envangle").deleteAllKeyframes()

            node.parm("areasize1").deleteAllKeyframes()
            node.parm("areasize2").deleteAllKeyframes()
            
        

        node.setCurrent(1, clear_all_selected=False)
        network_editor.homeToSelection()


        ### Set Transform (location, euler rotation, scale)
        transform_data = extract_object_transform(light)

        # Rotate -90 degrees on X axis for lights
        for item in transform_data:
            if item['parm'] == 'rx':
                for i, (frame, value) in enumerate(item['values']):
                    item['values'][i] = (frame, value - 90)


        set_node_parms(hou, node, transform_data)




        if light.data.type == 'POINT': # POINT
            node.parm("light_type").set(0)
        elif light.data.type == 'SUN': # SUN
            node.parm("light_type").set(8)
            
            props = extract_properties(light.data, {'angle':'vm_envangle'})

            # Convert angle from radians to degrees
            for item in props:
                if item['data_path'] == 'angle':
                    # Convert all values from radians to degrees
                    converted_values = []
                    for frame, value in item['values']:
                        converted_values.append((frame, math.degrees(value)))
                    item['values'] = converted_values
                    break

            set_node_parms(hou, node, props)
        elif light.data.type == 'AREA': # AREA
            node.parm("light_type").set(2)

            shape = light.data.shape
   
            if shape == 'SQUARE':
                props = extract_properties(light.data, {'size': 'areasize1'})
            else:  # RECTANGLE
                props = extract_properties(light.data, {'size': 'areasize1', 'size_y': 'areasize2'})
            
            # Get scale values from transform data
            scale_x_values = None
            scale_y_values = None
            for item in transform_data:
                if item['parm'] == 'sx':
                    scale_x_values = item['values']
                elif item['parm'] == 'sy':
                    scale_y_values = item['values']
            
            # Apply scale multiplication
            areasize1_values = None
            for item in props:
                if item['parm'] == 'areasize1':  # size * scale.x
                    scale_values = scale_x_values
                elif item['parm'] == 'areasize2':  # size_y * scale.y
                    scale_values = scale_y_values
                else:
                    continue
                    
                # If property is not animated but scale is, use scale's animation
                if len(item['values']) == 1 and len(scale_values) > 1:
                    size_val = item['values'][0][1]
                    combined_values = [(frame, size_val * scale_val) for frame, scale_val in scale_values]
                else:
                    # Normal case - combine frame by frame
                    combined_values = []
                    for (frame, size_val) in item['values']:
                        scale_val = 1.0
                        for (s_frame, s_val) in scale_values:
                            if s_frame == frame or s_frame == 0:
                                scale_val = s_val
                        combined_values.append((frame, size_val * scale_val))
                
                item['values'] = combined_values
                
                if item['parm'] == 'areasize1':
                    areasize1_values = combined_values.copy()

            # For square, set areasize2 to match areasize1
            if shape == 'SQUARE':
                areasize2_item = {
                'parm': 'areasize2',
                'data_path': '',
                'axis': 0,
                'values': areasize1_values
                }
                props.append(areasize2_item)
            
            set_node_parms(hou, node, props)
            


            


        elif light.data.type == 'SPOT': # CONE
            node.parm("light_type").set(0)
            node.parm("coneenable").set(1)
            
            props = extract_properties(light.data, {'spot_size':'coneangle'})

            # Convert angle from radians to degrees
            for item in props:
                if item['data_path'] == 'spot_size':
                    # Convert all values from radians to degrees
                    converted_values = []
                    for frame, value in item['values']:
                        converted_values.append((frame, math.degrees(value)))
                    item['values'] = converted_values
                    break

            set_node_parms(hou, node, props)
        

        ### Set global properties
        
        global_properties = extract_properties(light.data, property_parm_map)

        if light.data.type == 'POINT':
            node.parm("light_type").set(0)
        elif light.data.type == 'SUN':
            node.parm("light_type").set(8)
        elif light.data.type == 'AREA':
            node.parm("light_type").set(2)
        elif light.data.type == 'SPOT':
            node.parm("light_type").set(0)
            node.parm("coneenable").set(1)

        print(global_properties)
        ### Set Animateable properties
        set_node_parms(hou, node, global_properties)


                    
        
        
def export_lights_stage(connection, lights):
    """B2H: mirror Blender lights as light::2.0 LOPs in /stage.

    OBJ hlight (export_lights) is invisible to Solaris, so LOP renders
    need these authored in /stage. All Houdini-side work runs in ONE
    connection.execute() with plain data embedded in the code string
    (same pattern as sync_viewport): heavy netref loops over parmTuples
    proved fragile through rpyc. The Blender-side caller re-scans
    /stage for our userData-marked light LOPs to wire them into the
    merge. Transforms and light values are sampled per frame
    (export_animation) and applied as keyframes - parent-driven
    animation mirrors exactly like the /obj hlight does.
    """
    if not lights or connection is None:
        return
    ltmap = {'POINT': 'point',
             'SUN': 'UsdLuxDistantLight',
             'AREA': 'UsdLuxRectLight',
             'SPOT': 'point'}
    # Z-up (Blender) <-> Y-up (Houdini/USD): swap Y/Z. ONLY the world
    # frame is converted - both Blender and USD lights emit along their
    # LOCAL -Z, so the local basis must NOT be re-wrapped (a trailing
    # conv.inverted() rotates the emission ~90 degrees off).
    conv = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
    log_path = os.path.join(os.path.expanduser('~'), 'b2h_log.txt')
    new_version = bool(bpy.context.scene.bridge.new_version)
    export_anim = bool(bpy.context.scene.bridge.export_animation)
    frame_start = bpy.context.scene.frame_start
    frame_end = bpy.context.scene.frame_end
    frame_current = bpy.context.scene.frame_current
    frame_range = (range(frame_start, frame_end + 1) if export_anim
                   else [frame_current])

    payload = []
    try:
        for lo in lights:
            try:
                ld = lo.data
                # Sample every frame (parents/constraints bake into
                # matrix_world), then collapse constant tracks to a
                # single entry so only real motion gets keyframes.
                raw = {}
                for frame in frame_range:
                    bpy.context.scene.frame_set(frame)
                    mh = conv @ lo.matrix_world
                    loc = mh.to_translation()
                    rot = mh.to_euler('XYZ')
                    scl = mh.to_scale()
                    sample = {
                        't': (float(loc.x), float(loc.y), float(loc.z)),
                        'r': (math.degrees(rot.x), math.degrees(rot.y),
                              math.degrees(rot.z)),
                        's': (float(scl.x), float(scl.y), float(scl.z)),
                        'energy': float(ld.energy if ld.type == 'SUN'
                                        else ld.energy / 12.57),
                        'color': tuple(float(c) for c in ld.color),
                        'size': float(getattr(ld, 'size', 0.0) or 0.0),
                        'size_y': float(getattr(ld, 'size_y', 0.0) or 0.0),
                    }
                    if ld.type == 'SUN':
                        sample['angle'] = math.degrees(ld.angle)
                    fval = frame if export_anim else 0
                    for key, val in sample.items():
                        raw.setdefault(key, []).append((fval, val))
                tracks = {}
                for key, series in raw.items():
                    first = series[0][1]

                    def _same(a, b):
                        if isinstance(a, float):
                            return abs(a - b) < 1e-5
                        return all(abs(x - y) < 1e-5 for x, y in zip(a, b))

                    const = all(_same(v, first) for _, v in series[1:]) \
                        if len(series) > 1 else True
                    tracks[key] = [(0, first)] if const else series
                payload.append({
                    'name': safe_houdini_name(lo.name),
                    # b2h_uid stores a DIGIT STRING; the b2hId
                    # spare parm is an IntParm - cast or the stale-cleanup
                    # int-vs-str mismatch destroys our own fresh nodes
                    'uuid': int(b2h_uid(lo)),
                    'lt': ltmap.get(ld.type, 'point'),
                    'tracks': tracks,
                    'new_version': new_version,
                })
            except Exception:
                continue
    finally:
        bpy.context.scene.frame_set(frame_current)
    if not payload:
        return

    # Stale tracking: the scene remembers which light uids this file
    # exported before. A LOP is stale only when its uid was exported
    # from THIS file earlier and the object is gone now - selection
    # independent and safe for other scenes sharing the Houdini session.
    current_ids = []
    try:
        for _o in bpy.data.objects:
            if _o.type == 'LIGHT':
                try:
                    current_ids.append(int(b2h_uid(_o)))
                except Exception:
                    continue
    except Exception:
        current_ids = [p['uuid'] for p in payload]
    prev_ids = []
    try:
        prev_ids = [int(_x) for _x in
                    bpy.context.scene.get('b2h_light_ids', [])]
    except Exception:
        prev_ids = []
    deleted_ids = [_i for _i in prev_ids if _i not in current_ids]
    try:
        bpy.context.scene['b2h_light_ids'] = current_ids
    except Exception:
        pass
    payload = {'lights': payload, 'deleted_ids': deleted_ids}

    code = _LIGHTS_STAGE_REMOTE.replace('__PAYLOAD__', repr(payload))
    code = code.replace('__LOGPATH__', repr(log_path))
    try:
        connection.execute(code)
    except Exception:
        pass


_LIGHTS_STAGE_REMOTE = r"""
import hou as _hou

def _ls_log(_msg, _path=__LOGPATH__):
    try:
        with open(_path, 'a') as _f:
            _f.write('\n' + _msg)
    except Exception:
        pass

_payload = __PAYLOAD__
_lights = _payload['lights']
_deleted = set(_payload.get('deleted_ids', []))
_stage = _hou.node('/stage')
if _stage is None:
    _stage = _hou.node('/').createNode('stage', 'stage')

def _ls_find_pair(_node, _prefix):
    # Mangled names (xn__inputs...): match by prefix + '_' (the '_'
    # guard auto-excludes longer stems like colorTemperature); labels
    # repeat between folders, so never match by label.
    _ctrl = _val = None
    for _pt in _node.parmTuples():
        _nm = _pt.name()
        if not _nm.startswith(_prefix + '_'):
            continue
        if '_control_' in _nm:
            _ctrl = _pt
        elif _val is None:
            _val = _pt
    return _ctrl, _val

def _ls_apply(_pt, _track):
    # _pt: hou.ParmTuple; _track: [(frame, val), ...] with val scalar
    # or tuple matching the tuple size. One sample = static set,
    # several = keyframes per component (constant tracks arrive
    # pre-collapsed by the client). Old keyframes are cleared first.
    try:
        _comps = list(_pt.parms())
    except Exception:
        _comps = list(_pt)
    for _p in _comps:
        try:
            _p.deleteAllKeyframes()
        except Exception:
            pass
    if len(_track) == 1:
        _v = _track[0][1]
        try:
            _pt.set(_v if isinstance(_v, tuple) else (_v,))
        except Exception:
            pass
        return
    for _i, _p in enumerate(_comps):
        _keys = []
        for _f, _v in _track:
            _k = _hou.Keyframe()
            _k.setFrame(_f)
            _k.setValue(_v[_i] if isinstance(_v, tuple) else _v)
            _keys.append(_k)
        _p.setKeyframes(_keys)

_seen = set()
for _lo in _lights:
    try:
        _name = _lo['name']
        _uuid = _lo['uuid']
        _seen.add(_uuid)
        _node = None
        for _child in _stage.children():
            if _child.type().name() != 'light::2.0':
                continue
            _p = _child.parm('b2hId')
            if _p is not None and _p.eval() == _uuid:
                _node = _child
                break
        if _node is not None and _lo['new_version']:
            _node.destroy()
            _node = None
        if _node is None:
            _old = _stage.node(_name)
            if _old is not None and _old.userData('b2h') == '1':
                _old.destroy()
            _node = _stage.createNode('light::2.0', _name)
            if _node.name() != _name:
                _node.setName(_name + '_1', unique_name=True)
            _node.addSpareParmTuple(_hou.IntParmTemplate(
                'b2hId', 'Bridge uuid', 1, is_hidden=True,
                help='Used by the bridge'))
            _node.parm('b2hId').set(_uuid)
            _node.setUserData('b2h', '1')
        elif _node.name() != _name:
            _node.setName(_name, unique_name=True)

        _node.parm('primpath').set('/lights/' + _node.name())
        _node.parm('lighttype').set(_lo['lt'])

        _tr = _lo['tracks']
        _ctrl, _val = _ls_find_pair(_node, 'xn__inputsintensity')
        if _ctrl is not None:
            _ctrl.set(('set',))
        if _val is not None and 'energy' in _tr:
            _ls_apply(_val, _tr['energy'])
        _ctrl, _val = _ls_find_pair(_node, 'xn__inputscolor')
        if _ctrl is not None:
            _ctrl.set(('set',))
        if _val is not None and 'color' in _tr:
            _ls_apply(_val, _tr['color'])
        if _lo['lt'] == 'UsdLuxRectLight':
            _ctrl, _val = _ls_find_pair(_node, 'xn__inputswidth')
            if _ctrl is not None:
                _ctrl.set(('set',))
            if _val is not None and 'size' in _tr:
                _ls_apply(_val, _tr['size'])
            _ctrl, _val = _ls_find_pair(_node, 'xn__inputsheight')
            if _ctrl is not None:
                _ctrl.set(('set',))
            if _val is not None and 'size_y' in _tr:
                _ls_apply(_val, _tr['size_y'])
        if 'angle' in _tr:
            _ctrl, _val = _ls_find_pair(_node, 'xn__inputsangle')
            if _ctrl is not None:
                _ctrl.set(('set',))
            if _val is not None:
                _ls_apply(_val, _tr['angle'])

        _tp = _rp = _sp = _ordp = None
        for _pt in _node.parmTuples():
            _nm = _pt.name()
            if _nm == 't':
                _tp = _pt
            elif _nm == 'r':
                _rp = _pt
            elif _nm == 's':
                _sp = _pt
            elif _nm == 'rOrd':
                _ordp = _pt
        if _tp is not None and 't' in _tr:
            _ls_apply(_tp, _tr['t'])
        if _rp is not None and 'r' in _tr:
            _ls_apply(_rp, _tr['r'])
        if _sp is not None and 's' in _tr:
            _ls_apply(_sp, _tr['s'])
        if _ordp is not None:
            _ordp.set((0,))

        _node.cook(force=True)

        # Self-check vs the current-frame value
        _iv = None
        _ivp = _ls_find_pair(_node, 'xn__inputsintensity')[1]
        if _ivp is not None:
            try:
                _iv = _ivp.eval()[0]
            except Exception:
                _iv = None
        _etr = _tr.get('energy', [])
        if len(_etr) == 1:
            _req = _etr[0][1]
            _ok = _iv is not None and abs(_iv - _req) < 0.01
            _ls_log('light stage check %s: %s int=%r (req %r)' % (
                'OK' if _ok else 'FAIL', _lo['name'], _iv, _req))
        else:
            _ls_log('light stage check OK(anim): %s int=%r (keys x%d)' % (
                _lo['name'], _iv, len(_etr)))
    except Exception as _e:
        _ls_log('light stage err: %s (%s)' % (
            _e, _lo.get('name', '?')))

for _child in list(_stage.children()):
    try:
        if _child.type().name() != 'light::2.0':
            continue
        if _child.userData('b2h') != '1':
            continue
        _p = _child.parm('b2hId')
        # only OUR light LOPs whose uid was exported from this Blender
        # file before and is gone now (deleted_ids); other scenes and
        # not-selected lights survive
        if _p is None or _p.eval() in _deleted:
            _child.destroy()
    except Exception as _e:
        _ls_log('light stage cleanup err: %s' % _e)
"""


def _net_item_is_node(item):
    """compat (hrpyc): HOM enums can't cross rpyc; compare by string repr."""
    try:
        return str(item.networkItemType()).endswith('.Node')
    except Exception:
        return False


def export_meshes(hou, meshes, folder_path):
    
    print("EXPORT MESHES")
    bpy.context.scene.bridge.export_message = "Exporting Meshes..."
    
    object_level = hou.node('/obj')
    network_editor = getNetworkEditor(hou)
    
    found_objects = 0
    is_merged = len(meshes) > 1 and bpy.context.scene.bridge.mesh_type == "MESH"
    
    filepaths = []
    
    # First loop over all objects
    # builds filepath and exports using USD
    # and finds and refreshes nodes with same filepath
    for index, mesh in enumerate(meshes):
        
        update_progress((index+1)/(len(meshes)+1), "Exporting Meshes...")
        
        uuid = int(b2h_uid(mesh))
        
        
        # Build export filepath
        if not bpy.context.scene.bridge.new_version:
            filePath = os.path.join(folder_path, f"Mesh_{uuid}.usd")
        else:
            version = 1
            filePath = os.path.join(folder_path, f"{mesh.name}.{version}.usd")
            while os.path.isfile(filePath):
                filePath = os.path.join(folder_path, f"{mesh.name}.{version}.usd")
                version += 1
            
            
        
        # Use realtive path to $HIP whenever a direct commonpath is available
        hip_directory = os.path.dirname(hou.hipFile.path())
        if not hou.hipFile.isNewFile() and is_descendant(hip_directory, filePath):
            relativePath = "$HIP/" + os.path.relpath(filePath, hip_directory)
        else:
            relativePath = filePath
            
        filepaths.append(relativePath)
        
        
        
        # Fix material names if they have unsupported houdini formats
        if bpy.context.scene.bridge.export_materials:
            for mat in mesh.data.materials:
                if mat:
                    safe_name = safe_houdini_name(mat.name, is_material=True)
                    if mat.name != safe_name:
                        print(f"Renamed material {mat.name} to: {safe_name}")
                        mat.name = safe_name
                    
        
        
        # Select object for export
        mesh.select_set(True)


        # Capture render hidden values
        hide_render = None
        if bpy.context.scene.bridge.export_animation:
            hide_render = get_keyframes(mesh, 'hide_render')


        # Handle viewport hidden
        viewport_fc = get_fcurve(mesh, 'hide_viewport')
        unmute_viewport = False

        if viewport_fc:
            if not viewport_fc.mute:
                viewport_fc.mute = True
                unmute_viewport = True

        
        if payload_write_needed(filePath):
            bpy.ops.wm.usd_export(
                filepath=filePath,
                selected_objects_only=True,
                convert_orientation=True,
                export_subdivision='TESSELLATE',
                export_animation=bpy.context.scene.bridge.export_animation,
                export_materials=bpy.context.scene.bridge.export_materials,
                convert_world_material=False,
                export_armatures=False,
                export_shapekeys=False,
                export_lights=False, 
                export_cameras=False, 
                export_curves=True,
                export_volumes=False,
            )
        else:
            print('BRIDGE changed-only: reuse %s' % os.path.basename(filePath))

        # Restore hide viewport
        if unmute_viewport:
            viewport_fc.mute = False

                
        mesh.select_set(False)
        
        
        
        def find_nodes(current_node):
            matching_nodes = []
            
            if not current_node:
                return matching_nodes
            
            # Normalize the input filePath once
            norm_file_path = os.path.normpath(os.path.abspath(filePath))
            
            for child in current_node.children():
                if child.type().name() == 'usdimport':
                    node_path = os.path.normpath(os.path.abspath(child.parm('filepath1').eval()))
                    if node_path == norm_file_path:
                        matching_nodes.append(child)
                    
                if child.type().name() in ['subnet', 'geo']:
                    matching_nodes.extend(find_nodes(child))
                    
            return matching_nodes
        
        
        if bpy.context.scene.bridge.new_version:
            refresh_nodes = None
        else:
            refresh_nodes = find_nodes(hou.node('/obj'))
        
        
        
        if refresh_nodes:

            obj_containers = get_obj_level_ancestors(refresh_nodes)
            for container in obj_containers:
                container.setCurrent(1)
            
            network_editor.homeToSelection()


            for usdimport in refresh_nodes:

                # Reload all usd paramters
                usdimport.parm('filepath1').set(relativePath)
                usdimport.parm('primpattern').deleteAllKeyframes()
                usdimport.parm('primpattern').set("")
                usdimport.parm('primpattern').set("%type:Boundable")
                usdimport.parm('purpose').set('default')

                if not bpy.context.scene.bridge.export_animation:
                    usdimport.parm('importtime').deleteAllKeyframes()
                else:
                    usdimport.parm('importtime').setExpression('$F')

                usdimport.parm('reload').pressButton()

                usdimport.setCurrent(1)

                # Set visibily by animating the primpattern. when it's empty it will not output anything thus "hidden"
                if hide_render:
                    hkeyframes = []
                    for frame, value in hide_render:
                        
                        if value == 0:
                            expression = '"%type:Boundable"'
                        else:
                            expression = '""'

                        key = hou.StringKeyframe()
                        key.setFrame(frame)
                        key.setExpression(expression)
                        hkeyframes.append(key)
                    
                    usdimport.parm('primpattern').setKeyframes(tuple(hkeyframes))



                materials = mesh.data.materials if bpy.context.scene.bridge.export_materials else []
                materials = [m for m in materials if m is not None] # Remove empty material slots


                # Get current output connections
                output_connections = usdimport.outputConnections()
                materialnode = None
                
                if materials:
                    if len(output_connections) > 1:
                        # Multiple outputs - create material + dot
                        materialnode = usdimport.parent().createNode('material', 'materials')
                        materialnode.setPosition((usdimport.position()[0], usdimport.position()[1]-1.0))
                        materialnode.addSpareParmTuple(hou.IntParmTemplate(
                            "b2h", "Bridge", 1, is_hidden=True,
                            help='Used by the bridge to refresh the right material node!'))
                        materialnode.parm('num_materials').removeMultiParmInstance(0)
                        
                        # Create dot and reconnect all outputs
                        dot = usdimport.parent().createNetworkDot()
                        dot.setPosition((usdimport.position()[0] + usdimport.size()[0]/2, usdimport.position()[1] - 2))
                        
                        for conn in output_connections:
                            conn.outputItem().setInput(conn.outputIndex(), dot)
                        
                        # Chain: usdimport → materialnode → dot
                        materialnode.setInput(0, usdimport)
                        dot.setInput(0, materialnode)
                        
                    else:
                        # Single/no output - check for existing material node
                        if output_connections:
                            connected_node = output_connections[0].outputItem()
                            if (_net_item_is_node(connected_node) and 
                                connected_node.type().name() == 'material' and 
                                connected_node.parm('b2h')):
                                materialnode = connected_node
                        
                        if not materialnode:
                            # Create new material node
                            materialnode = usdimport.parent().createNode('material', 'materials')
                            materialnode.setPosition((usdimport.position()[0], usdimport.position()[1]-1.0))
                            materialnode.addSpareParmTuple(hou.IntParmTemplate(
                                "b2h", "Bridge", 1, is_hidden=True,
                                help='Used by the bridge to refresh the right material node!'))
                            materialnode.parm('num_materials').removeMultiParmInstance(0)
                            
                            # Insert into chain
                            materialnode.setInput(0, usdimport)
                            if output_connections:
                                target_node = output_connections[0].outputItem()
                                target_input = output_connections[0].inputIndex()
                                target_node.setInput(target_input, materialnode)
                        else:
                            # Clear existing materials
                            num_materials = materialnode.parm('num_materials').eval()
                            for i in range(num_materials):
                                materialnode.parm('num_materials').removeMultiParmInstance(0)
                    
                    # Add materials on the node
                    mat_level = hou.node('/mat')
                    mat_items = mat_level.allItems()
                    mat_top_right = [0,0]
                    if mat_items:
                        mat_max_x = max((item.position()[0] + item.size()[0] for item in mat_items), default=0)
                        mat_max_y = max((item.position()[1] for item in mat_items), default=0)
                        mat_top_right = [mat_max_x + OFFSET, mat_max_y]
                        
                    for i, material in enumerate(materials):
                        shader = mat_level.node(material.name)
                        if not shader:
                            shader = mat_level.createNode('principledshader::2.0', material.name)
                            shader.setPosition(mat_top_right)
                            shader.parmTuple('basecolor').set((0.5,0.5,0.5))
                            mat_top_right[0] += 2
                            
                        materialnode.parm('num_materials').insertMultiParmInstance(i)
                        materialnode.parm(f'group{i+1}').set(f'@usdmaterialpath=/root/_materials/{material.name}')
                        materialnode.parm(f'shop_materialpath{i+1}').set(f'/mat/{material.name}')

                    
                    if usdimport.isDisplayFlagSet():
                        materialnode.setDisplayFlag(1)
                        materialnode.setRenderFlag(1)
                
                else:
                    # No materials - remove material node if it exists
                    if output_connections:
                        connected_node = output_connections[0].outputItem()
                        if (_net_item_is_node(connected_node) and 
                            connected_node.type().name() == 'material' and 
                            connected_node.parm('b2h')):
                            connected_node.destroy()


                

            found_objects += 1
        
        
    
    # Outside the loop, return if all refresh filepaths were found
    # no need to build any sops
    if found_objects == len(meshes):
        return []
    
    
    


    container_node = None
    merge_node = None
        
    # This loops builds container nodes (geometry nodes)
    # builds materials
    # merge node
    for index, mesh in enumerate(meshes):
        
        mesh_name = safe_houdini_name(mesh.name)
        
        if is_merged:
            name = 'Meshes'
        else:
            name = mesh_name
            
        
        # Create container node if needed
        if not container_node or not is_merged:
            
            container_node = object_level.createNode('geo', name)
            
            if container_node.name() != name:
                container_node.setName(f"{name}_1", unique_name=True)
            
            top_right = goodPosition(hou)
            container_node.setPosition(top_right)
            container_node.setCurrent(1, clear_all_selected=False)
            network_editor.homeToSelection()

            
            if is_merged and not merge_node:
                merge_node = container_node.createNode('merge', 'merge')
                merge_node.setPosition((0, -2))
                
        
        
        
        # Create material nodes
        materials = mesh.data.materials if bpy.context.scene.bridge.export_materials else []
        materials = [m for m in materials if m is not None] # Remove empty material slots
        if materials:
        
            # Create Material node
            materialnode = container_node.createNode('material', 'materials')
            materialnode.setPosition((index*2.5, -1.0))

            materialnode.addSpareParmTuple(hou.IntParmTemplate(
                    "b2h", 
                    "Bridge", 
                    1,
                    is_hidden=True,
                    help='Used by the bridge to refresh the right material node!'))
            materialnode.parm('num_materials').removeMultiParmInstance(0)

            mat_level = hou.node('/mat')
            mat_items = mat_level.allItems()
            mat_top_right = [0,0]
            if mat_items:
                mat_max_x = max((item.position()[0] + item.size()[0] for item in mat_items), default=0)
                mat_max_y = max((item.position()[1] for item in mat_items), default=0)
                mat_top_right = [mat_max_x + OFFSET, mat_max_y]
                
                
            for i, material in enumerate(materials):
                
                shader = mat_level.node(material.name)
                if not shader:
                    shader = mat_level.createNode('principledshader::2.0', material.name)
                    shader.setPosition(mat_top_right)
                    shader.parmTuple('basecolor').set((0.5,0.5,0.5))
                    mat_top_right[0] += 2
                    
                materialnode.parm('num_materials').insertMultiParmInstance(i)
                materialnode.parm(f'group{i+1}').set(f'@usdmaterialpath=/root/_materials/{material.name}')
                materialnode.parm(f'shop_materialpath{i+1}').set(f'/mat/{material.name}')
            
            
            
        
        # Create usdimport node
        usdimport = container_node.createNode('usdimport', 'usdimport')
        usdimport.setName(mesh_name)
        usdimport.setPosition((index*2.5, 0))
        usdimport.parm('primpattern').set('%type:Boundable')
        usdimport.parm('input_unpack').set(1)
        usdimport.parm('unpack_geomtype').set('polygons')
        # compat: Blender exports default-purpose prims; import them all
        # (proxy-only default yields empty geometry in Houdini 20.5)
        usdimport.parm('purpose').set('default')
        # compat: force a reload cook so the node doesn't cache an empty cook
        # from before the USD file finished writing
        usdimport.parm('reload').pressButton()

        if not bpy.context.scene.bridge.export_animation:
            usdimport.parm('importtime').deleteAllKeyframes()
        
        usdimport.parm('filepath1').set(filepaths[index])
        
        if materials:
            materialnode.setInput(0, usdimport)

        # Set visibily by animating the primpattern. when it's empty it will not output anything thus "hidden"
        if hide_render:
            hkeyframes = []
            for frame, value in hide_render:
                
                if value == 0:
                    expression = '"%type:Boundable"'
                else:
                    expression = '""'

                key = hou.StringKeyframe()
                key.setFrame(frame)
                key.setExpression(expression)
                hkeyframes.append(key)
            
            usdimport.parm('primpattern').setKeyframes(tuple(hkeyframes))
    
    
    if is_merged:
        unconnected_nodes = []
        for node in container_node.children():
            if not node.outputs() and node.name() != "merge":
                unconnected_nodes.append(node)
        
        
        avg_x = sum(node.position()[0] for node in unconnected_nodes) / len(unconnected_nodes)
        min_y = min(node.position()[1] for node in unconnected_nodes)
        merge_node.setPosition((avg_x, min_y - 2.0))
        
        for node in unconnected_nodes:
            merge_node.setNextInput(node)
        
    
    # container_node.setCurrent(1, clear_all_selected=False)
    # network_editor.homeToSelection()
                      
              
              

def export_curves(hou, curves, folder_path):
    
    print("EXPORT CURVES")
    bpy.context.scene.bridge.export_message = "Exporting Curves..."
    
    object_level = hou.node('/obj')
    network_editor = getNetworkEditor(hou)
    
    #top_right = goodPosition(hou)

    found_objects = 0
    is_merged = len(curves) > 1 and bpy.context.scene.bridge.curve_type == "CURVE"

    filepaths = []
    
    # First loop over all objects
    # builds filepath and exports using USD
    # and finds and refreshes nodes with same filepath
    for index, curve in enumerate(curves):
        
        update_progress((index+1)/(len(curves)+1), "Exporting Curves...")
        
        uuid = int(b2h_uid(curve))
        

        # Build export filepath
        if not bpy.context.scene.bridge.new_version:
            filePath = os.path.join(folder_path, f"Curves_{uuid}.usd")
        else:
            version = 1
            filePath = os.path.join(folder_path, f"{curve.name}.{version}.usd")
            while os.path.isfile(filePath):
                filePath = os.path.join(folder_path, f"{curve.name}.{version}.usd")
                version += 1
        

        # Use realtive path to $HIP whenever a direct commonpath is available
        hip_directory = os.path.dirname(hou.hipFile.path())
        if not hou.hipFile.isNewFile() and is_descendant(hip_directory, filePath):
            relativePath = "$HIP/" + os.path.relpath(filePath, hip_directory)
        else:
            relativePath = filePath
            
        filepaths.append(relativePath)


        # Fix material names if they have unsupported houdini formats
        if bpy.context.scene.bridge.export_materials:
            for mat in curve.data.materials:
                if mat:
                    safe_name = safe_houdini_name(mat.name, is_material=True)
                    if mat.name != safe_name:
                        print(f"Renamed material {mat.name} to: {safe_name}")
                        mat.name = safe_name



        # Select object for export
        curve.select_set(True)

        # Capture render hidden values
        hide_render = None
        if bpy.context.scene.bridge.export_animation:
            hide_render = get_keyframes(curve, 'hide_render')

        
        # Handle viewport hidden
        viewport_fc = get_fcurve(curve, 'hide_viewport')
        unmute_viewport = False

        if viewport_fc:
            if not viewport_fc.mute:
                viewport_fc.mute = True
                unmute_viewport = True

        
        if payload_write_needed(filePath):
            bpy.ops.wm.usd_export(
                filepath=filePath,
                selected_objects_only=True,
                convert_orientation=True,
                #export_textures=False,
                export_materials=bpy.context.scene.bridge.export_materials,
                convert_world_material=False,
                export_animation=bpy.context.scene.bridge.export_animation,
            )
        else:
            print('BRIDGE changed-only: reuse %s' % os.path.basename(filePath))

        # Restore hide viewport
        if unmute_viewport:
            viewport_fc.mute = False
        

        curve.select_set(False)



        def find_nodes(current_node):
            matching_nodes = []
            
            if not current_node:
                return matching_nodes
            
            # Normalize the input filePath once
            norm_file_path = os.path.normpath(os.path.abspath(filePath))
            
            for child in current_node.children():
                if child.type().name() == 'usdimport':
                    node_path = os.path.normpath(os.path.abspath(child.parm('filepath1').eval()))
                    if node_path == norm_file_path:
                        matching_nodes.append(child)
                    
                if child.type().name() in ['subnet', 'geo']:
                    matching_nodes.extend(find_nodes(child))
                    
            return matching_nodes
        

        if bpy.context.scene.bridge.new_version:
            refresh_nodes = None
        else:
            refresh_nodes = find_nodes(hou.node('/obj'))
        


        if refresh_nodes:
            obj_containers = get_obj_level_ancestors(refresh_nodes)
            
            # Now you can work with the containers
            for container in obj_containers:
                container.setCurrent(1)
            
            network_editor.homeToSelection()


            for usdimport in refresh_nodes:
                usdimport.parm('filepath1').set(relativePath)
                usdimport.parm('primpattern').deleteAllKeyframes()
                usdimport.parm('primpattern').set("")
                usdimport.parm('primpattern').set("%type:Boundable")

                if not bpy.context.scene.bridge.export_animation:
                    usdimport.parm('importtime').deleteAllKeyframes()
                else:
                    usdimport.parm('importtime').setExpression('$F')

                usdimport.parm('reload').pressButton()

                # Set visibily by animating the primpattern. when it's empty it will not output anything thus "hidden"
                if hide_render:
                    hkeyframes = []
                    for frame, value in hide_render:
                        
                        if value == 0:
                            expression = '"%type:Boundable"'
                        else:
                            expression = '""'

                        key = hou.StringKeyframe()
                        key.setFrame(frame)
                        key.setExpression(expression)
                        hkeyframes.append(key)
                    
                    usdimport.parm('primpattern').setKeyframes(tuple(hkeyframes))


                materials = curve.data.materials if bpy.context.scene.bridge.export_materials else []
                materials = [m for m in materials if m is not None] # Remove empty material slots


                # Get current output connections
                output_connections = usdimport.outputConnections()
                materialnode = None
                
                if materials:
                    if len(output_connections) > 1:
                        # Multiple outputs - create material + dot
                        materialnode = usdimport.parent().createNode('material', 'materials')
                        materialnode.setPosition((usdimport.position()[0], usdimport.position()[1]-1.0))
                        materialnode.addSpareParmTuple(hou.IntParmTemplate(
                            "b2h", "Bridge", 1, is_hidden=True,
                            help='Used by the bridge to refresh the right material node!'))
                        materialnode.parm('num_materials').removeMultiParmInstance(0)
                        
                        # Create dot and reconnect all outputs
                        dot = usdimport.parent().createNetworkDot()
                        dot.setPosition((usdimport.position()[0] + usdimport.size()[0]/2, usdimport.position()[1] - 2))
                        
                        for conn in output_connections:
                            conn.outputItem().setInput(conn.outputIndex(), dot)
                        
                        # Chain: usdimport → materialnode → dot
                        materialnode.setInput(0, usdimport)
                        dot.setInput(0, materialnode)
                        
                    else:
                        # Single/no output - check for existing material node
                        if output_connections:
                            connected_node = output_connections[0].outputItem()
                            if (_net_item_is_node(connected_node) and 
                                connected_node.type().name() == 'material' and 
                                connected_node.parm('b2h')):
                                materialnode = connected_node
                        
                        if not materialnode:
                            # Create new material node
                            materialnode = usdimport.parent().createNode('material', 'materials')
                            materialnode.setPosition((usdimport.position()[0], usdimport.position()[1]-1.0))
                            materialnode.addSpareParmTuple(hou.IntParmTemplate(
                                "b2h", "Bridge", 1, is_hidden=True,
                                help='Used by the bridge to refresh the right material node!'))
                            materialnode.parm('num_materials').removeMultiParmInstance(0)
                            
                            # Insert into chain
                            materialnode.setInput(0, usdimport)
                            if output_connections:
                                target_node = output_connections[0].outputItem()
                                target_input = output_connections[0].inputIndex()
                                target_node.setInput(target_input, materialnode)
                        else:
                            # Clear existing materials
                            num_materials = materialnode.parm('num_materials').eval()
                            for i in range(num_materials):
                                materialnode.parm('num_materials').removeMultiParmInstance(0)
                    
                    # Add materials on the node
                    mat_level = hou.node('/mat')
                    mat_items = mat_level.allItems()
                    mat_top_right = [0,0]
                    if mat_items:
                        mat_max_x = max((item.position()[0] + item.size()[0] for item in mat_items), default=0)
                        mat_max_y = max((item.position()[1] for item in mat_items), default=0)
                        mat_top_right = [mat_max_x + OFFSET, mat_max_y]
                        
                    for i, material in enumerate(materials):
                        shader = mat_level.node(material.name)
                        if not shader:
                            shader = mat_level.createNode('principledshader::2.0', material.name)
                            shader.setPosition(mat_top_right)
                            shader.parmTuple('basecolor').set((0.5,0.5,0.5))
                            mat_top_right[0] += 2
                            
                        materialnode.parm('num_materials').insertMultiParmInstance(i)
                        materialnode.parm(f'group{i+1}').set(f'@usdmaterialpath=/root/_materials/{material.name}')
                        materialnode.parm(f'shop_materialpath{i+1}').set(f'/mat/{material.name}')

                    
                    if usdimport.isDisplayFlagSet():
                        materialnode.setDisplayFlag(1)
                        materialnode.setRenderFlag(1)
                
                else:
                    # No materials - remove material node if it exists
                    if output_connections:
                        connected_node = output_connections[0].outputItem()
                        if (_net_item_is_node(connected_node) and 
                            connected_node.type().name() == 'material' and 
                            connected_node.parm('b2h')):
                            connected_node.destroy()
                

            found_objects += 1

    # Outside the loop, return if all refresh filepaths were found
    # no need to build any sops
    if found_objects == len(curves):
        return []



    container_node = None
    merge_node = None

    
    # This loops builds container nodes (geometry nodes)
    # builds materials
    # merge node
    for index, curve in enumerate(curves):
        
        curve_name = safe_houdini_name(curve.name)
        
        if is_merged:
            name = 'Curves'
        else:
            name = curve_name



        # Create container node if needed
        if not container_node or not is_merged:
            
            container_node = object_level.createNode('geo', name)
            
            if container_node.name() != name:
                container_node.setName(f"{name}_1", unique_name=True)
            
            top_right = goodPosition(hou)
            container_node.setPosition(top_right)
            container_node.setCurrent(1, clear_all_selected=False)
            network_editor.homeToSelection()

            
            if is_merged and not merge_node:
                merge_node = container_node.createNode('merge', 'merge')
                merge_node.setPosition((0, -2))




        # Create material nodes
        materials = curve.data.materials if bpy.context.scene.bridge.export_materials else []
        materials = [m for m in materials if m is not None] # Remove empty material slots
        if materials:
        
            # Create Material node
            materialnode = container_node.createNode('material', 'materials')
            materialnode.setPosition((index*2.5, -1.0))

            materialnode.addSpareParmTuple(hou.IntParmTemplate(
                    "b2h", 
                    "Bridge", 
                    1,
                    is_hidden=True,
                    help='Used by the bridge to refresh the right material node!'))
            materialnode.parm('num_materials').removeMultiParmInstance(0)
            
            mat_level = hou.node('/mat')
            mat_items = mat_level.allItems()
            mat_top_right = [0,0]
            if mat_items:
                mat_max_x = max((item.position()[0] + item.size()[0] for item in mat_items), default=0)
                mat_max_y = max((item.position()[1] for item in mat_items), default=0)
                mat_top_right = [mat_max_x + OFFSET, mat_max_y]
                
                
            for i, material in enumerate(materials):
                
                shader = mat_level.node(material.name)
                if not shader:
                    shader = mat_level.createNode('principledshader::2.0', material.name)
                    shader.setPosition(mat_top_right)
                    shader.parmTuple('basecolor').set((0.5,0.5,0.5))
                    mat_top_right[0] += 2
                    
                materialnode.parm('num_materials').insertMultiParmInstance(i)
                materialnode.parm(f'group{i+1}').set(f'@usdmaterialpath=/root/_materials/{material.name}')
                materialnode.parm(f'shop_materialpath{i+1}').set(f'/mat/{material.name}')




        # Create usdimport node
        usdimport = container_node.createNode('usdimport', 'usdimport')
        usdimport.setName(curve_name)
        usdimport.setPosition((index*2.5, 0))
        usdimport.parm('primpattern').set('%type:Boundable')
        usdimport.parm('input_unpack').set(1)
        usdimport.parm('unpack_geomtype').set('polygons')

        if not bpy.context.scene.bridge.export_animation:
            usdimport.parm('importtime').deleteAllKeyframes()
        
        usdimport.parm('filepath1').set(filepaths[index])
        
        if materials:
            materialnode.setInput(0, usdimport)


        # Set visibily by animating the primpattern. when it's empty it will not output anything thus "hidden"
        if hide_render:
            hkeyframes = []
            for frame, value in hide_render:
                
                if value == 0:
                    expression = '"%type:Boundable"'
                else:
                    expression = '""'

                key = hou.StringKeyframe()
                key.setFrame(frame)
                key.setExpression(expression)
                hkeyframes.append(key)
            
            usdimport.parm('primpattern').setKeyframes(tuple(hkeyframes))
        

    
    if is_merged:
        unconnected_nodes = []
        for node in container_node.children():
            if not node.outputs() and node.name() != "merge":
                unconnected_nodes.append(node)
        
        
        avg_x = sum(node.position()[0] for node in unconnected_nodes) / len(unconnected_nodes)
        min_y = min(node.position()[1] for node in unconnected_nodes)
        merge_node.setPosition((avg_x, min_y - 2.0))
        
        for node in unconnected_nodes:
            merge_node.setNextInput(node)


        # # Usd doesn't like updating when it's the same file overwritten
        # # So my solution is to move the playbar one frame before and one frame after
        # current_frame = hou.frame()
        # hou.setFrame(current_frame-1)
        # import time
        # time.sleep(0.1)
        # hou.setFrame(current_frame)
            

            
        
        
# compat (0.5.3): python-SOP code for the rig-editing chain (see
# export_armatures). Propagates each edited joint's delta down the
# skeleton: new_child = parent_delta * rest_child. Rest state comes from
# the rest_transform/rest_P snapshot attrs (written by rest_snap UPSTREAM
# of the posing nodes — do not read the live transform here, it is always
# equal to "current" and nothing would propagate).
RIG_PROPAGATE_CODE = r'''
node = hou.pwd()
geo = node.geometry()
pts = geo.points()
n = len(pts)
paths = [p.stringAttribValue('path') for p in pts]
index = {}
for i, pp in enumerate(paths):
    index[pp] = i
parent = []
for pp in paths:
    if len(pp) > 1 and '/' in pp[1:]:
        parent.append(index.get(pp.rsplit('/', 1)[0], -1))
    else:
        parent.append(-1)

IDENT = hou.Matrix4([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])

def full_matrix(pt):
    m3 = hou.Matrix3(pt.attribValue('transform'))
    M = hou.Matrix4(m3)
    t = pt.attribValue('P')
    M.setAt(0, 3, t[0]); M.setAt(1, 3, t[1]); M.setAt(2, 3, t[2])
    return M

def rest_matrix(pt):
    m3 = hou.Matrix3(pt.attribValue('rest_transform'))
    M = hou.Matrix4(m3)
    t = pt.attribValue('rest_P')
    M.setAt(0, 3, t[0]); M.setAt(1, 3, t[1]); M.setAt(2, 3, t[2])
    return M

rest_M = [rest_matrix(p) for p in pts]
cur_M = [full_matrix(p) for p in pts]
children = [[] for _ in range(n)]
roots = []
for i, par in enumerate(parent):
    if par >= 0:
        children[par].append(i)
    else:
        roots.append(i)
order = []
seen = set()
dq = list(roots)
while dq:
    i = dq.pop(0)
    if i in seen:
        continue
    seen.add(i)
    order.append(i)
    dq.extend(children[i])
for i in range(n):
    if i not in seen:
        order.append(i)

def closeM(a, b, eps=1e-5):
    for r in range(4):
        for c in range(4):
            if abs(a.at(r, c) - b.at(r, c)) > eps:
                return False
    return True

delta_acc = [IDENT] * n
new_M = [None] * n
for i in order:
    par = parent[i]
    pd = delta_acc[par] if par >= 0 else IDENT
    # compose the ancestor delta with the joint's CURRENT transform —
    # composing with rest would wipe the joint's own authored pose
    new_M[i] = pd * cur_M[i]
    delta_acc[i] = new_M[i] * rest_M[i].inverted()

for i, p in enumerate(pts):
    M = new_M[i]
    t = (M.at(0, 3), M.at(1, 3), M.at(2, 3))
    flat = [M.at(r, c) for r in range(3) for c in range(3)]
    p.setAttribValue('transform', flat)
    p.setPosition(t)
'''

# compat (0.6.1): wrangle-сниппеты rig-цепи вынесены из export_armatures —
# один источник правды для /obj-контейнера и цепи ВНУТРИ sopnet/geo
# компонентного билдера /stage (фикс «персонаж без анимации»).
SNIP_REST_SNAP = '3@rest_transform = 3@transform;\nv@rest_P = @P;'
SNIP_SKEL_ONLY = (
    'if (s@fbx_node_type != "Skeleton") {\n'
    '    removepoint(0, @ptnum);\n'
    '}\n'
    'if (!match("mixamorig:*", s@name)) removepoint(0, @ptnum);')
SNIP_REST_CLEAN = 'if (!match("mixamorig:*", s@name)) removepoint(0, @ptnum);'

# порог «скелет жив» — тот же, что в test_b2h_assembly_houdini.py §2
STAGE_RIG_MIN_JOINTS = 25


def build_stage_rig_chain(geo_net, payload_path):
    """Строит kinefx-цепь деформации внутри переданной SOP-сети.

    Источник — тот же FBX-пейлоад, что читает file1; fbxcharacterimport
    применяет юнит-/оси-конверсию сам, поэтому xform_units (×0.01) в этой
    ветке НЕ участвует. Create-if-missing: ре-экспорт только переставляет
    fbxfile/reload и перепроводку, ноды не пересоздаются.

    Возвращает dict {'fbx','rest_clean','skel','rigpose','rig_propagate',
    'bonedeform'} либо None, если построить не удалось (вызывающий
    откатывается на File-ветку). Работает и через remote-нетреф (hou из
    hrpyc) — тем же способом, что export_armatures.
    """
    def _node(name, ntype):
        n = geo_net.node(name)
        if n is not None and n.type().name() != ntype:
            try:
                n.destroy()
            except Exception:
                return None
            n = None
        if n is None:
            n = geo_net.createNode(ntype, name)
        return n

    try:
        fbx = _node('fbxcharacterimport', 'kinefx::fbxcharacterimport')
        rest_snap = _node('rest_snap', 'attribwrangle')
        skel_only = _node('skel_only', 'attribwrangle')
        rest_clean = _node('rest_clean', 'attribwrangle')
        rigpose = _node('rigpose', 'kinefx::rigpose')
        rig_propagate = _node('rig_propagate', 'python')
        bonedeform = _node('bonedeform', 'bonedeform')
        if None in (fbx, rest_snap, skel_only, rest_clean, rigpose,
                    rig_propagate, bonedeform):
            return None

        fbx.parm('fbxfile').set(payload_path)
        # пейлоад перезаписывается на каждом экспорте — сбросить кэш чтения
        try:
            fbx.parm('reload').pressButton()
        except Exception:
            pass

        # фиксированные позиции: кучу не размазываем, layoutChildren не зовём
        fbx.setPosition((3.5, 0))
        rest_snap.setPosition((3.5, -0.8))
        skel_only.setPosition((3.5, -1.5))
        rigpose.setPosition((3.5, -2.2))
        rig_propagate.setPosition((4.5, -3.0))
        rest_clean.setPosition ((2.0, -1.5))
        bonedeform.setPosition((2.0, -3.0))

        rest_snap.parm('snippet').set(SNIP_REST_SNAP)
        skel_only.parm('snippet').set(SNIP_SKEL_ONLY)
        rest_clean.parm('snippet').set(SNIP_REST_CLEAN)
        rig_propagate.parm('python').set(RIG_PROPAGATE_CODE)

        rest_snap.setInput(0, fbx, 2)       # иерархия FBX (rest-снапшот)
        skel_only.setInput(0, rest_snap)
        rest_clean.setInput(0, fbx, 1)      # kinefx-скелет, плоские имена
        rigpose.setInput(0, skel_only)
        rig_propagate.setInput(0, rigpose)
        bonedeform.setInput(0, fbx, 0)      # кожа (capture)
        bonedeform.setInput(1, rest_clean)  # rest: Ctrl_-free
        bonedeform.setInput(2, rig_propagate)
        return {'fbx': fbx, 'rest_clean': rest_clean, 'skel': skel_only,
                'rigpose': rigpose, 'rig_propagate': rig_propagate,
                'bonedeform': bonedeform}
    except Exception as e:
        print("BRIDGE build_stage_rig_chain failed: %s" % e)
        return None


def stage_rig_chain_ok(chain):
    """Валидация построенной цепи: живой скелет + bonedeform без ошибок.

    Покрывает задеградированный FBX (bake_anim=False — скелет без
    kinefx-суставов) и armature-ветку без мешей: вызывающий в таком
    случае откатывается на File-путь (file1 → xform_units).
    """
    if not chain:
        return False, 'chain not built'
    try:
        chain['rest_clean'].cook(force=True)
        n_pts = len(chain['rest_clean'].geometry().points())
    except Exception as e:
        return False, 'skel cook: %s' % e
    if n_pts < STAGE_RIG_MIN_JOINTS:
        return False, 'skeleton too small (%d < %d)' % (n_pts,
                                                        STAGE_RIG_MIN_JOINTS)
    try:
        chain['bonedeform'].cook(force=True)
        errs = list(chain['bonedeform'].errors())
    except Exception as e:
        return False, 'bonedeform cook: %s' % e
    if errs:
        return False, 'bonedeform: %s' % errs[0]
    return True, '%d joints' % n_pts


# ── раскладка внутренней сети компонента (0.6.1, читаемость) ─────────────
# ПРАВИЛО (фикс юзера 09.11, эталон — его схема): в Houdini дерево строится
# СВЕРХУ ВНИЗ строго — рядами по Y, поток данных идёт вниз. Раньше узлы
# ложились поверх ВСТРОЕННЫХ заметок HDA (Required/Optional, y≈[-12,+0.75])
# и друг на друга — «паутина».
# Раскладка (ряды через 2.0, всё НАД заметками, y ≥ 2):
#   y=16: file1(2)                     fbxcharacterimport(8)
#   y=14: xform_units(2)                                  rest_snap(12)
#   y=12:                              rest_clean(9.5)     skel_only(12)
#   y=10:                                                   rigpose(12)
#   y=8:                                                    rig_propagate(12)
#   y=6:                              bonedeform(8)
#   y=4:                              polyreduce1(10.5)
#   y=2:  default(2)        proxy(8)               simproxy(13.5)
# Левая колонка = fallback (file1→xform_units→default, мёртва при живой
# цепи); правая = фильтры скелета; центр = деформация/прокси; USD-ветка
# занимает левую верхнюю ячейку (file1 в ней уничтожается).
# Ставится на КАЖДЫЙ экспорт — раскладка детерминированная, как проводка.
STAGE_GEO_LAYOUT = {
    # левая колонка: fallback-ветка + главный выход
    'file1': (2.0, 16.0),
    'xform_units': (2.0, 14.0),
    'default': (2.0, 2.0),
    # центр/верх: фид пейлоада
    'fbxcharacterimport': (8.0, 16.0),
    # правая колонка: фильтры скелета и поза (сверху вниз)
    'rest_snap': (12.0, 14.0),
    'skel_only': (12.0, 12.0),
    'rigpose': (12.0, 10.0),
    'rig_propagate': (12.0, 8.0),
    # rest-ветка между центром и правой колонкой
    'rest_clean': (9.5, 12.0),
    # центр/низ: деформация и прокси
    'bonedeform': (8.0, 6.0),
    'polyreduce1': (10.5, 4.0),
    'proxy': (8.0, 2.0),
    'simproxy': (13.5, 2.0),
    # USD-ветка (Mesh_*.usd): file1 в ней уничтожен — левая верхняя ячейка
    'usd_payload': (2.0, 16.0),
    # BAKED (0.7.0): abc_payload — Alembic-ветка (alembic-SOP, frame=$F);
    # xform_anim — трансформ-ключи FBX-не-скелетных веток
    'abc_payload': (2.0, 16.0),
    'xform_anim': (2.0, 12.0),
}


def layout_stage_geo_net(geo_net):
    """Раскладка узлов `sopnet/geo` по STAGE_GEO_LAYOUT (идемпотентно).

    Правило: в Houdini дерево строится сверху вниз строго (рядами по Y).
    Ставит позиции только для узлов, которые существуют, — работает и для
    FBX-ветки (цепь), и для USD-ветки (usdimport), и для File-фолбэка.
    """
    moved = 0
    for _name, _xy in STAGE_GEO_LAYOUT.items():
        _n = geo_net.node(_name)
        if _n is None:
            continue
        try:
            _n.setPosition(_xy)
            moved += 1
        except Exception:
            pass
    return moved


def armature_payload_name(arm):
    """v0.8.7: версионное имя пейлоада рига. Версия живёт в custom prop
    объекта ('b2h_v', int; нет = 1) и в ИМЕНИ ФАЙЛА (не в именах примов —
    студийный контракт требует чистых путей /characters/...).
    'Export changed' сравнивает имена файлов: hip vs диск."""
    v = arm.get('b2h_v') or 1
    return '%s_v%03d.fbx' % (arm.name, v)


def export_armatures(hou, armature_groups, folder_path):

    print("EXPORT ARMATURES")
    bpy.context.scene.bridge.export_message = "Exporting Armatures..."

    # compat (0.5.3): the kinefx Rig Pose viewer state saves itself to its
    # node on exit; destroying the container under an active state (the
    # refresh below does) crashes onExit with ObjectWasDeleted and aborts
    # the whole export mid-rebuild, leaving /obj empty. Exit the state
    # cleanly while every node is still alive.
    try:
        if hou.isUIAvailable():
            # гасим Rig Pose во ВСЕХ SceneViewer'ах (их может быть несколько)
            for _sv in hou.ui.paneTabs():
                if _sv.type().name() != 'SceneViewer':
                    continue
                try:
                    if _sv.currentState() == 'kinefx__rigpose':
                        _sv.setCurrentState('select')
                except Exception:
                    pass   # зомби-стейт на удалённой ноде — глотаем
    except Exception:
        pass

    object_level = hou.node('/obj')
    network_editor = getNetworkEditor(hou)

    filepaths = []
    node_types = []
    refreshed = set()

    for index, group in enumerate(armature_groups):

        update_progress((index + 1) / (len(armature_groups) + 1), "Exporting Armatures...")

        arm = group['armature']
        meshes = group['meshes']
        has_meshes = len(meshes) > 0

        # Build export filepath
        if bpy.context.scene.bridge.new_version:
            version = 1
            filepath = os.path.join(folder_path, f"{arm.name}.{version}.fbx")
            while os.path.isfile(filepath):
                version += 1
                filepath = os.path.join(folder_path, f"{arm.name}.{version}.fbx")
        else:
            # v0.8.7: версионное имя (b2h_v, по умолчанию v001). Тот же
            # номер — тот же файл (перезапись, идемпотентно); bump версии
            # → новый файл, 'Export changed' перегоняет по расхождению
            # имени hip vs диск.
            filepath = os.path.join(folder_path, armature_payload_name(arm))

        # Relative path to $HIP
        hip_directory = os.path.dirname(hou.hipFile.path())
        if not hou.hipFile.isNewFile() and is_descendant(hip_directory, filepath):
            relativePath = "$HIP/" + os.path.relpath(filepath, hip_directory)
        else:
            relativePath = filepath

        filepaths.append(relativePath)
        node_types.append('kinefx::fbxcharacterimport' if has_meshes else 'kinefx::fbxanimimport')

        # Fix material names
        if bpy.context.scene.bridge.export_materials:
            for m in meshes:
                for mat in m.data.materials:
                    if mat:
                        safe_name = safe_houdini_name(mat.name, is_material=True)
                        if mat.name != safe_name:
                            print(f"Renamed material {mat.name} to: {safe_name}")
                            mat.name = safe_name

        # Select and export FBX
        arm.select_set(True)
        for m in meshes:
            m.select_set(True)
        bpy.context.view_layer.objects.active = arm

        # compat (0.5.3): "Live Rig" — rest-pose static skeleton. bake_anim
        # must stay ON: with bake_anim=False Blender degrades the FBX
        # skeleton so kinefx gets an empty capture ("No assigned weights").
        # Baking a single frame in REST pose keeps the proven export path
        # (weights + kinefx joints intact) while producing a static,
        # posable skeleton.
        _live_rig = bpy.context.scene.bridge.export_live_rig
        _saved_fs = _saved_fe = _saved_frame = None
        _saved_pose = None
        if _live_rig:
            _saved_fs = bpy.context.scene.frame_start
            _saved_fe = bpy.context.scene.frame_end
            _saved_frame = bpy.context.scene.frame_current
            _saved_pose = arm.data.pose_position
            bpy.context.scene.frame_start = _saved_frame
            bpy.context.scene.frame_end = _saved_frame
            arm.data.pose_position = 'REST'

        try:
            if payload_write_needed(filepath):
                bpy.ops.export_scene.fbx(
                    filepath=filepath,
                    use_selection=True,
                    object_types={'ARMATURE', 'MESH'} if has_meshes else {'ARMATURE'},
                    add_leaf_bones=True,
                    bake_anim=True if _live_rig else bpy.context.scene.bridge.export_animation,
                    #mesh_smooth_type='FACE',
                    bake_anim_simplify_factor=0.0,
                    bake_anim_use_nla_strips=False,
                    bake_anim_use_all_actions=False,
                    bake_anim_force_startend_keying=True if _live_rig else False,

                )
            else:
                print('BRIDGE changed-only: reuse %s'
                      % os.path.basename(filepath))
        finally:
            if _live_rig:
                bpy.context.scene.frame_start = _saved_fs
                bpy.context.scene.frame_end = _saved_fe
                arm.data.pose_position = _saved_pose

        arm.select_set(False)
        for m in meshes:
            m.select_set(False)

        # --- Refresh existing nodes ---

        def find_fbx_nodes(current_node):
            matching = []
            if not current_node:
                return matching
            norm = os.path.normpath(os.path.abspath(filepath))
            for child in current_node.children():
                if child.type().name() in ['kinefx::fbxcharacterimport', 'kinefx::fbxanimimport']:
                    if os.path.normpath(os.path.abspath(child.parm('fbxfile').eval())) == norm:
                        matching.append(child)
                if child.type().name() in ['subnet', 'geo']:
                    matching.extend(find_fbx_nodes(child))
            return matching

        if bpy.context.scene.bridge.new_version:
            refresh_nodes = None
        else:
            refresh_nodes = find_fbx_nodes(hou.node('/obj'))

        if refresh_nodes:
            # compat (0.5.3): in-place refresh re-wired the kinefx chain
            # through a fresh 'materials' node + dots, which mangled the
            # multi-input bonedeform wiring ("Missing attributes from rest
            # skeleton"). The FBX is rewritten on every export anyway, so
            # just destroy the import container — the fresh-import branch
            # below rebuilds it exactly like the first export, and the
            # /stage sopimport is re-pointed by the stage builder.
            obj_containers = get_obj_level_ancestors(refresh_nodes)
            for container in obj_containers:
                if container.type().name() == 'geo':
                    container.destroy()

    if len(refreshed) == len(armature_groups):
        return []

    # --- Create new nodes for non-refreshed groups ---

    for index, group in enumerate(armature_groups):
        if index in refreshed:
            continue

        arm = group['armature']
        meshes = group['meshes']
        has_meshes = len(meshes) > 0
        name = safe_houdini_name(arm.name)

        container_node = object_level.createNode('geo', name)
        if container_node.name() != name:
            container_node.setName(f"{name}_1", unique_name=True)

        top_right = goodPosition(hou)
        container_node.setPosition(top_right)
        container_node.setCurrent(1, clear_all_selected=False)
        network_editor.homeToSelection()

        # FBX import SOP
        node_type = node_types[index]
        fbx_node = container_node.createNode(node_type, node_type.split('::')[-1])
        fbx_node.setPosition((0, 0))
        fbx_node.parm('fbxfile').set(filepaths[index])

        if not has_meshes:
            continue

        # Collect materials
        all_materials = []
        if bpy.context.scene.bridge.export_materials:
            for m in meshes:
                all_materials.extend([mat for mat in m.data.materials if mat])

        last_mesh_output = fbx_node

        if all_materials:
            materialnode = container_node.createNode('material', 'materials')
            materialnode.setPosition((0, -1.5))
            materialnode.addSpareParmTuple(hou.IntParmTemplate(
                "b2h", "Bridge", 1, is_hidden=True,
                help='Used by the bridge to refresh the right material node!'))
            materialnode.parm('num_materials').removeMultiParmInstance(0)
            materialnode.setInput(0, fbx_node, 0)

            mat_level = hou.node('/mat')
            mat_items = mat_level.allItems()
            mat_top_right = [0, 0]
            if mat_items:
                mat_max_x = max((item.position()[0] + item.size()[0] for item in mat_items), default=0)
                mat_max_y = max((item.position()[1] for item in mat_items), default=0)
                mat_top_right = [mat_max_x + OFFSET, mat_max_y]

            for i, material in enumerate(all_materials):
                shader = mat_level.node(material.name)
                if not shader:
                    shader = mat_level.createNode('principledshader::2.0', material.name)
                    shader.setPosition(mat_top_right)
                    shader.parmTuple('basecolor').set((0.5, 0.5, 0.5))
                    mat_top_right[0] += 2

                materialnode.parm('num_materials').insertMultiParmInstance(i)
                materialnode.parm(f'group{i+1}').set(f'@fbx_material_name={material.name}')
                materialnode.parm(f'shop_materialpath{i+1}').set(f'/mat/{material.name}')

            last_mesh_output = materialnode

        # Bonedeform
        bonedeform = container_node.createNode('bonedeform', 'bonedeform')
        bonedeform.setPosition((0.2, -5.2))
        bonedeform.setInput(0, last_mesh_output, 0)
        # in1 (rest_clean) / in2 (rig_propagate) are wired after they are
        # created in the rig-editing chain below
        bonedeform.setDisplayFlag(1)
        bonedeform.setRenderFlag(1)

        # compat (0.5.3): rig-editing chain. bonedeform input 2 = "Deform
        # Point Transforms". The capture is bound to FLAT bone names (no
        # kinefx '/' hierarchy — Mixamo imports arrive flat), so Rig Pose
        # bends every bone in isolation (children don't follow) and
        # renaming the deform stream to build hierarchy breaks the capture
        # silently. Instead: snapshot the rest transforms, let the artist
        # pose on SKEL — which sits INSIDE the deform chain, a
        # display-only branch would silently eat the edits — and the
        # python SOP propagates each edited joint's delta down the tree
        # (new_child = parent_delta * rest_child). Verified: rotating one
        # forearm bone moves the whole hand (4527+ pts, bd errors=()).
        rest_snap = container_node.createNode('attribwrangle', 'rest_snap')
        rest_snap.setPosition((1.7, -1.0))
        rest_snap.setInput(0, fbx_node, 2)
        rest_snap.parm('snippet').set(SNIP_REST_SNAP)
        # fbx out2 carries the whole FBX node graph (geo node, armature
        # null, skeleton joints, _end caps) — without this filter the
        # viewport draws several overlapping "skeletons". Source rigs also
        # ship control/IK duplicates (Ctrl_*, *_IK_*) sitting at odd spots
        # with zero capture weight — artists see them as a second skeleton
        # that "does nothing". Keep the mixamorig deform bones only, in
        # BOTH streams consistently (rest and pose), so bonedeform inputs
        # stay matched.
        skel_only = container_node.createNode('attribwrangle', 'skel_only')
        skel_only.setPosition((1.7, -1.7))
        skel_only.setInput(0, rest_snap)
        skel_only.parm('snippet').set(SNIP_SKEL_ONLY)
        rest_clean = container_node.createNode('attribwrangle', 'rest_clean')
        rest_clean.setPosition((-1.6, -1.2))
        rest_clean.setInput(0, fbx_node, 1)
        rest_clean.parm('snippet').set(SNIP_REST_CLEAN)
        bonedeform.setInput(1, rest_clean)    # rest: flat names, Ctrl_-free
        # compat (0.5.3): the Rig Pose SOP node — the artist's single
        # editing entry (its restattrib default is rest_transform, which
        # rest_snap writes). After the build the artist is dropped
        # straight into the Rig Pose state on this node: bones displayed,
        # handles live, zero UI hunting.
        rigpose_node = container_node.createNode('kinefx::rigpose', 'rigpose')
        rigpose_node.setPosition((1.7, -2.4))
        rigpose_node.setInput(0, skel_only)
        rig_propagate = container_node.createNode('python', 'rig_propagate')
        rig_propagate.setPosition((2.7, -3.6))
        rig_propagate.setInput(0, rigpose_node)
        rig_propagate.parm('python').set(RIG_PROPAGATE_CODE)
        bonedeform.setInput(2, rig_propagate)
        bonedeform.setInput(1, rest_clean)

        # compat (0.5.3): hang the Rig Pose state automatically. The
        # stage import is pinned to bonedeform, so this display flip is
        # viewport-only and safe.
        try:
            if hou.isUIAvailable():
                rigpose_node.setDisplayFlag(True)
                bonedeform.setDisplayFlag(False)
                _sv = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
                if _sv is not None:
                    _sv.setCurrentNode(rigpose_node)
                    _sv.enterCurrentNodeState()
        except Exception:
            pass



# ── kinefx Rig Pose onExit hardening (2026-11-08) ────────────────────────
# Гоча п.20/30: вью-стейт kinefx__rigpose при выходе пишет себя в свою ноду
# (_saveStateParm → setUserData). Если нода была уничтожена под активным
# стейтом (ручное удаление, File→New, зомби-стейт) — hou.ObjectWasDeleted
# роняет onExit. Это код SideFX — не чинится, но exception можно глотать:
# оборачиваем onExit класса стейта ПРЯМО В Houdini (connection.execute —
# код должен выполняться в процессе Houdini, rpyc-прокси не подходит).
_RIGPOSE_PATCH_REMOTE = r"""
def _b2h_patch_rigpose():
    import sys as _sys
    import hou as _hou
    _mod = None
    for _nm in ('kinefx__rig_pose',
                'kinefx.viewer_states.kinefx__rig_pose',
                'viewer_states.kinefx__rig_pose'):
        _mod = _sys.modules.get(_nm)
        if _mod is not None:
            break
    if _mod is None:
        try:
            import kinefx.viewer_states.kinefx__rig_pose as _m
            _mod = _m
        except Exception:
            return 'module-not-loaded'
    _cls = None
    for _v in list(vars(_mod).values()):
        if (isinstance(_v, type)
                and hasattr(_v, '_saveStateParm')
                and hasattr(_v, 'onExit')):
            _cls = _v
            break
    if _cls is None:
        return 'class-not-found'
    if getattr(_cls, '_b2h_safe_exit', False):
        return 'already'
    _orig = _cls.onExit
    def _safe_exit(self, *args, **kwargs):
        try:
            return _orig(self, *args, **kwargs)
        except _hou.ObjectWasDeleted:
            pass
    _cls.onExit = _safe_exit
    _cls._b2h_safe_exit = True
    return 'patched:' + _cls.__name__
_b2h_rigpose_patch_result = _b2h_patch_rigpose()
"""


def ensure_rigpose_patch(connection):
    """Install the onExit hardening in the Houdini session (idempotent).
    Cheap: one connection.execute with a marker check inside."""
    try:
        res = connection.execute(_RIGPOSE_PATCH_REMOTE)
        result = None
        try:
            result = res.get('_b2h_rigpose_patch_result')
        except Exception:
            result = str(res)[:60]
        print("BRIDGE rigpose hardening: %s" % result)
        try:
            with open(os.path.join(os.path.expanduser('~'),
                                   'b2h_log.txt'), 'a') as _f:
                _f.write('\nrigpose hardening: %s' % result)
        except Exception:
            pass
    except Exception as e:
        print("BRIDGE rigpose hardening failed:", e)


def sync_viewport(context, hou, connection=None):
    """Sync Blender viewport to Houdini"""

    bpy.context.scene.bridge.export_message = "Syncing view..."


    # Get the spaceView3D from the context
    if not context.space_data or context.space_data.type != 'VIEW_3D':
        print("BRIDGE - No 3D viewport found, will not sync perspectives")
        return False

    spaceView3D = context.space_data

    region_3d = spaceView3D.region_3d


    # Don't sync ortho side views, it's buggy.
    if region_3d.is_orthographic_side_view:
        print("Side viewport detected, not syncing")
        return False

    # The actual matrix of the viewport, even if it's through a camera
    view_matrix = region_3d.view_matrix.inverted()
    m = [[view_matrix[i][j] for j in range(4)] for i in range(4)]

    # Camera intrinsics
    cam = {}
    if region_3d.view_perspective == 'CAMERA':
        camera = spaceView3D.camera
        cam['focal'] = camera.data.lens
        cam['clip'] = (camera.data.clip_start, camera.data.clip_end)
        cam['persp'] = camera.data.type == 'PERSP'
        cam['ortho_width'] = camera.data.ortho_scale

        res_x = bpy.context.scene.render.resolution_x
        res_y = bpy.context.scene.render.resolution_y
        sensor_fit = camera.data.sensor_fit
        sensor_width = camera.data.sensor_width
        sensor_height = camera.data.sensor_height
        if sensor_fit == 'HORIZONTAL':
            aperture = sensor_width
        elif sensor_fit == 'VERTICAL':
            aperture = sensor_height * res_x / res_y
        else:  # AUTO
            aperture = sensor_width
            if res_x < res_y:
                aperture *= res_x / res_y
        cam['aperture'] = aperture
    else:
        cam['focal'] = spaceView3D.lens / 1.5
        cam['clip'] = (spaceView3D.clip_start, spaceView3D.clip_end)
        cam['persp'] = region_3d.view_perspective == 'PERSP'
        cam['ortho_width'] = region_3d.view_distance
        cam['aperture'] = 36

    frame = context.scene.frame_current

    # compat (hrpyc): HOM enums (paneTabType, geometryViewportType) and
    # by-value types (Matrix3/Vector3) cannot cross rpyc as call arguments.
    # Run the whole Houdini-side block in one remote execute() with plain
    # data (matrix rows, camera dict, frame) embedded in the code string.
    if connection is None:
        print("BRIDGE - viewport sync needs an rpyc connection")
        return False

    code = '''
import hou


def _b2h_sync():
    m = %(matrix)r
    cam = %(cam)r
    frame = %(frame)d

    scene_viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
    if not scene_viewer:
        return False
    if scene_viewer.viewportLayout() != hou.geometryViewportLayout.Single:
        print("Multiple viewports found, aborting sync")
        return False
    viewport = scene_viewer.curViewport()
    if (viewport.camera()
            or viewport.type() != hou.geometryViewportType.Perspective):
        print("Unsupported viewport, can't sync")
        return False

    stashCam = viewport.defaultCamera().stash()

    h_matrix = hou.Matrix4()
    for i in range(4):
        for j in range(4):
            h_matrix.setAt(j, i, m[i][j])

    # Rotate -90 on X: Z-up (Blender) -> Y-up (Houdini)
    result_matrix = h_matrix * hou.hmath.buildRotate(-90, 0, 0)
    explode = result_matrix.explode(transform_order='str',
                                    rotate_order='xyz')
    translates = explode['translate']
    rotates = explode['rotate']
    rotates = hou.hmath.buildRotate(
        rotates[0], rotates[1], rotates[2]).inverted().extractRotationMatrix3()

    stashCam.setPivot([0, 0, 0])
    stashCam.setRotation(rotates)
    stashCam.setTranslation(translates)

    stashCam.setFocalLength(cam['focal'])
    stashCam.setClipPlanes(tuple(cam['clip']))
    stashCam.setAperture(cam['aperture'])
    if cam['persp']:
        stashCam.setPerspective(True)
    else:
        stashCam.setPerspective(False)
        stashCam.setOrthoWidth(cam['ortho_width'])

    viewport.setDefaultCamera(stashCam)
    hou.setFrame(frame)
    return True


_hou_b2h_sync_result = _b2h_sync()
''' % {'matrix': m, 'cam': cam, 'frame': frame}

    try:
        connection.execute(code)
    except Exception as e:
        print("BRIDGE - viewport sync failed: %s" % e)
        return False
    return True



def safe_houdini_name(name, is_material=False):
    
    if not name:
        return "_noname"
    
    # Fix for Bezier curves with default name BézierCurve
    safe = name.replace('é', 'e').replace('É', 'E')
    
    # Replace invalid chars with underscore
    if is_material: # Houdini groups can't have periods .
        safe = re.sub(r'[^a-zA-Z0-9_]', '_', safe)
    else:
        safe = re.sub(r'[^a-zA-Z0-9._-]', '_', safe)
    
    # Ensure doesn't start with dot or dash
    if safe[0] in '.-':
        safe = '_' + safe
        
    # Ensure contains at least one letter/underscore
    if not any(c.isalpha() or c == '_' for c in safe):
        safe += '_'
        
    return safe


def is_descendant(parent_path, child_path):
    parent = os.path.normpath(parent_path)
    child = os.path.normpath(child_path)
    
    try:
        common = os.path.commonpath([parent, child])
    except ValueError:
        return False
    
    return common == parent and parent != child


def goodPosition(hou, node_level='/obj'):
    
    object_level = hou.node(node_level)
    
    max_x = max((item.position()[0] + item.size()[0] for item in object_level.allItems()), default=0)
    max_y = max((item.position()[1] for item in object_level.allItems()), default=0)
    top_right = [max_x, max_y]
    top_right[0] += OFFSET
    
    return top_right


def frame_node(hou, network_editor, nodes, padding=1.0, transition_time=0.3):
    """Frame a list of nodes without affecting selection"""
    if not nodes or not network_editor:
        return
    
    # Start with the first node's bounds
    first_node = nodes[0]
    pos = first_node.position()
    size = first_node.size()
    
    min_x = pos[0]
    min_y = pos[1] - size[1]  # Y goes down from position
    max_x = pos[0] + size[0]
    max_y = pos[1]
    
    # Check all other nodes and expand bounds if needed
    for node in nodes[1:]:  # Skip first node since we already used it
        pos = node.position()
        size = node.size()
        
        node_min_x = pos[0]
        node_min_y = pos[1] - size[1]
        node_max_x = pos[0] + size[0] 
        node_max_y = pos[1]
        
        # Expand bounds to include this node
        if node_min_x < min_x:
            min_x = node_min_x
        if node_min_y < min_y:
            min_y = node_min_y
        if node_max_x > max_x:
            max_x = node_max_x
        if node_max_y > max_y:
            max_y = node_max_y

    # Calculate center position of all nodes
    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2
    center_pos = hou.Vector2(center_x, center_y)
    
    # Create bounds with padding
    bounds = hou.BoundingRect(
        min_x - padding,  # left
        min_y - padding,  # bottom
        max_x + padding,  # right
        max_y + padding   # top
    )
    network_editor.setCursorPosition(center_pos)
    network_editor.setVisibleBounds(bounds, transition_time=transition_time)

def frame_node2(hou, network_editor, node, padding=1.0, transition_time=0.3):

    # Get node position and size
    pos = node.position()
    size = node.size()
    
    # Calculate bounds using position and size
    bounds = hou.BoundingRect(
        pos[0] - padding,                    # left
        pos[1] - size[1] - padding,          # bottom (Y goes down from position)
        pos[0] + size[0] + padding,          # right
        pos[1] + padding                     # top
    )
    network_editor.setVisibleBounds(bounds, transition_time=transition_time)


def get_objects_by_type(obs):
    """Group selected objects by their type"""
    type_order = {'CAMERA': 1, 'EMPTY': 2, 'MESH': 0}
    grouped_objects = {}
    
    for obj in obs:
        obj_type = obj.type
        if obj_type == 'EMPTY' and obj.empty_display_type == 'IMAGE':
            obj_type = 'EMPTY_IMAGE'
        if obj_type not in grouped_objects:
            grouped_objects[obj_type] = []
        grouped_objects[obj_type].append(obj)

    
    if 'ARMATURE' in grouped_objects:
        armature_groups = []
        for arm in grouped_objects['ARMATURE']:
            associated = []
            remaining = []
            for m in grouped_objects.get('MESH', []):
                if any(mod.type == 'ARMATURE' and mod.object == arm for mod in m.modifiers):
                    associated.append(m)
                else:
                    remaining.append(m)
            grouped_objects['MESH'] = remaining
            armature_groups.append({'armature': arm, 'meshes': associated})

        if not grouped_objects.get('MESH'):
            grouped_objects.pop('MESH', None)
        grouped_objects['ARMATURE'] = armature_groups
    
    return dict(sorted(grouped_objects.items(), key=lambda x: type_order.get(x[0], 999)))




def update_progress(factor, message):
        bpy.context.scene.bridge.export_progress = factor
        bpy.context.scene.bridge.export_message = message
        try:
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        except Exception:
            # background/headless mode has no window to redraw
            pass




def getNetworkEditor(hou):
    for pane in hou.ui.curDesktop().paneTabs():
                if type(pane).__name__ == 'hou.NetworkEditor':
                    return pane
    return None


def get_obj_level_ancestors(found_nodes):
    """
    Get all unique object-level nodes that are ancestors to the found nodes.
    """
    obj_level_ancestors = set()
    
    for node in found_nodes:
        current = node
        
        # Walk up the hierarchy
        while current:
            # Check if this node's parent is /obj (meaning this node is at obj level)
            if current.parent() and current.parent().path() == '/obj':
                obj_level_ancestors.add(current)
                break
            current = current.parent()
    
    return list(obj_level_ancestors)


# ══════════════════════════════════════════════════════════════════════════
# BAKED (0.7.0) — пресет «Запечённая анимация» (FBX / Alembic)
# ══════════════════════════════════════════════════════════════════════════
# Пейлоады пишутся в <geo/b2h>/bake/<label>.fbx|.abc — отдельная папка,
# без коллизий со стандартными payload'ами COMPONENT (<arm>.fbx,
# Mesh_*.usd). Ветки — как в COMPONENT: ARMATURE-группа (arm + skinned-
# меши) = одна ветка, MESH — по объекту.
#
# Семантика форматов (эмпирика work/_probe 2026-11-10):
#  * Alembic — evaluated-геометрия по кадрам (скин/модификаторы/трансформы
#    запечены в точки). Ридер — alembic-SOP (`abc_payload`) с пармой
#    frame=$F: File SOP и alembic-SOP с дефолтным литералом frame=1.0
#    читают ОДИН кадр (проверено на diag-кеше и прод-кеше man02!).
#    loadmode='unpack' — сразу полигоны; юниты метры, оси Y-up
#    конвертирует экспортер (xform_units НЕ нужен); fps-SOP = fps Blender.
#  * FBX — скелет с запечёнными ключами (kinefx-цепь build_stage_rig_chain,
#    юниты/оси конвертирует fbxcharacterimport). НЕ-скелетные объекты:
#    File SOP×FBX = СТАТИКА (трансформ экспорт-кадра запечён в точки,
#    шейп-кеи не играют) → трансформ-ключи на xform SOP ОТНОСИТЕЛЬНО
#    экспорт-кадра (baked_relative_track); деформ-анимация не-скелетных
#    мешей в FBX не переносится — предупреждение (для неё Alembic).
#
# Имена нод — b2h_baked_*/baked_*: без коллизий с COMPONENT-деревом в
# одной сцене (COMPONENT ищет cgeo по geovariantname == label).
BAKED_BAKE_DIR = 'bake'


def collect_baked_branches(objects):
    """Ветки BAKED из get_objects_by_type: ARMATURE-группа (arm + skinned-
    меши) = одна ветка, MESH — по объекту.
    Возвращает [{'label','kind','objs','meshes'}] (kind: armature|mesh)."""
    branches = []
    for grp in objects.get('ARMATURE', []):
        arm = grp['armature']
        nm = arm.name
        label = safe_houdini_name(
            nm[:-4] if nm.lower().endswith('_rig') else nm)
        branches.append({'label': label, 'kind': 'armature',
                         'objs': [arm] + list(grp['meshes']),
                         'meshes': list(grp['meshes'])})
    for mesh in objects.get('MESH', []):
        branches.append({'label': safe_houdini_name(mesh.name),
                         'kind': 'mesh',
                         'objs': [mesh], 'meshes': [mesh]})
    return branches


def collect_material_specs(meshes):
    """Спецификации материалов мешей: [{'name', 'files': {slot: path}}].
    Общий сбор для COMPONENT и BAKED (единственный источник правды).
    UDIM (10.11.2026, «экспорт не понимает UDIM»): для TILED-изображений
    в mtlx уходит ШАБЛОН с <UDIM>-токеном (Karma/mtlximage резолвит тайлы
    сам); валидация — по наличию тайлов через glob, т.к. простой
    os.path.exists по пути с <UDIM> всегда False и текстура молча
    выпадала (серый материал).
    Separate Color (12.12.2026): roughness/metallic могут идти
    TEX_IMAGE -> SEPARATE_COLOR -> BSDF — карта берётся из исходной
    TEX_IMAGE (mtlximage читает файл целиком)."""
    import glob as _glob

    def _image_file(_img):
        """Путь карты с UDIM-нормализацией; None, если файла/тайлов нет."""
        try:
            fp = bpy.path.abspath(_img.filepath)
        except Exception:
            return None
        fp = fp.replace('\\', '/')
        if '<UDIM>' not in fp and getattr(_img, 'source', '') == 'TILED':
            try:
                _t0 = _img.tiles[0].number
            except Exception:
                _t0 = 1001
            fp = re.sub(r'\.%d(?=\.[^.]+$)' % _t0, '.<UDIM>', fp)
        if '<UDIM>' in fp:
            if not _glob.glob(fp.replace('<UDIM>', '*')):
                return None
        elif not fp or not os.path.exists(fp):
            return None
        return fp

    out = []
    seen = set()
    for ob in meshes:
        for m in ob.data.materials:
            if not m or m.name in seen:
                continue
            seen.add(m.name)
            files = {}
            if m.use_nodes:
                links = list(m.node_tree.links)
                sep_src = {}
                for link in links:
                    if (link.from_node.type == 'TEX_IMAGE'
                            and link.from_node.image
                            and link.to_node.type in ('SEPARATE_COLOR',
                                                      'SEPRGB')):
                        sep_src[link.to_node.name] = link.from_node.image
                for link in links:
                    to = link.to_node
                    sock = link.to_socket.name
                    if link.from_node.type == 'TEX_IMAGE':
                        img = link.from_node.image
                    elif link.from_node.type in ('SEPARATE_COLOR', 'SEPRGB'):
                        img = sep_src.get(link.from_node.name)
                    else:
                        continue
                    if not img:
                        continue
                    fp = _image_file(img)
                    if not fp:
                        continue
                    if (to.type == 'BSDF_PRINCIPLED'
                            and sock == 'Base Color'):
                        files.setdefault('diffuseColor', fp)
                    elif (to.type == 'BSDF_PRINCIPLED'
                            and sock == 'Metallic'):
                        files.setdefault('metallic', fp)
                    elif (to.type == 'BSDF_PRINCIPLED'
                            and sock == 'Roughness'):
                        files.setdefault('roughness', fp)
                    elif (to.type == 'NORMAL_MAP' and sock == 'Color'):
                        files.setdefault('normal', fp)
                    elif (to.type == 'BUMP' and sock == 'Height'):
                        files.setdefault('normal', fp)
            try:
                sn = safe_houdini_name(m.name, is_material=True)
            except Exception:
                sn = m.name
            out.append({'name': sn, 'files': files})
    return out


def find_stage_lib(stage, mat_name):
    """Adoption (10.11.2026): materiallibrary в /stage с ИМЕНЕМ материала
    (например общий `crowds_mat` в ручном дереве юзера) — найдена →
    mtlx пересобирается ВНУТРИ неё; не найдена → caller создаёт свою."""
    if not mat_name or stage is None:
        return None
    for n in stage.children():
        if (n.type().name() == 'materiallibrary'
                and n.name() == mat_name):
            return n
    return None


def find_cm_for_lib(stage, lib):
    """Adoption: componentmaterial, потребляющий эту библиотеку (in1 == lib)
    — есть → свою cm не создаём (структура дерева юзера неприкосновенна)."""
    if lib is None or stage is None:
        return None
    try:
        lib_path = lib.path()
    except Exception:
        return None
    for n in stage.children():
        if n.type().name() != 'componentmaterial':
            continue
        try:
            _i1 = n.input(1)
            if _i1 is not None and _i1.path() == lib_path:
                return n
        except Exception:
            continue
    return None


def _baked_action_fcurves(ob):
    """Все fcurves объекта и его данных (API 4.x и слои 5.x)."""
    out = []
    for holder in (ob, getattr(ob, 'data', None)):
        ad = getattr(holder, 'animation_data', None)
        if ad is None or ad.action is None:
            continue
        if bpy.app.version >= (5, 0, 0):
            slot = ad.action_slot
            if slot and ad.action.layers:
                try:
                    strip = ad.action.layers[0].strips[0]
                    cb = strip.channelbag(slot)
                    if cb:
                        out.extend(cb.fcurves)
                except (IndexError, AttributeError):
                    pass
        else:
            out.extend(ad.action.fcurves)
    return out


def baked_has_deform_anim(ob):
    """Деформ-анимация, которую FBX не несёт через File SOP (проба
    work/_probe 2026-11-10: шейп-кеи и анимация модификаторов не
    играют) — сигнал предупредить и предложить Alembic."""
    try:
        sk = getattr(ob.data, 'shape_keys', None)
        if (sk is not None and sk.animation_data is not None
                and sk.animation_data.action is not None):
            return True
    except Exception:
        pass
    for fc in _baked_action_fcurves(ob):
        try:
            if fc.data_path.startswith('modifiers'):
                return True
        except Exception:
            continue
    return False


def baked_relative_track(ob, f_start, f_end):
    """Относительные трансформ-ключи xform SOP для BAKED/FBX не-скелетных
    веток.

    File SOP×FBX запекает трансформ ЭКСПОРТ-КАДРА в точки (проба
    work/_probe 2026-11-10) — ключи пишутся ОТНОСИТЕЛЬНО него:
    R(f) = A(f)·A(f_ref)^-1, f_ref = f_start (export_baked_payloads
    экспортирует с этого кадра). Конвенция трансформов — conv @ matrix_world
    (как extract_transform_stage: Z-up→Y-up, градусы, rOrd=0).
    Возвращает (props, animated): props — форма set_node_parms;
    animated=False → объект статичен, ключи не нужны."""
    current = bpy.context.scene.frame_current
    conv = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
    tracks = {k: [] for k in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz',
                              'sx', 'sy', 'sz')}
    try:
        bpy.context.scene.frame_set(f_start)
        ref_inv = ob.matrix_world.inverted()
        for frame in range(f_start, f_end + 1):
            bpy.context.scene.frame_set(frame)
            mh = conv @ (ob.matrix_world @ ref_inv) @ conv.inverted()
            loc = mh.to_translation()
            rot = mh.to_euler('XYZ')
            scl = mh.to_scale()
            vals = {'tx': loc.x, 'ty': loc.y, 'tz': loc.z,
                    'rx': math.degrees(rot.x), 'ry': math.degrees(rot.y),
                    'rz': math.degrees(rot.z),
                    'sx': scl.x, 'sy': scl.y, 'sz': scl.z}
            for key, val in vals.items():
                tracks[key].append((frame, float(val)))
    finally:
        bpy.context.scene.frame_set(current)
    props = [{'parm': 'rOrd', 'values': [(0, 0)]}]
    animated = False
    for key, series in tracks.items():
        first = series[0][1]
        const = (len(series) == 1
                 or all(abs(v - first) < 1e-5 for _, v in series[1:]))
        if not const:
            animated = True
        props.append({'parm': key,
                      'values': [(0, first)] if const else series})
    return props, animated


def export_baked_payloads(branches, folder_path, fmt):
    """Пишет кеш-пейлоад на ветку в <folder_path>/bake/ (fmt 'FBX'|
    'ALEMBIC'). Заполняет branch['payload'] (абсолютный путь; None —
    ошибка) и для FBX-не-скелетных branch['tkeys'] (относительные
    трансформ-ключи; None — статика). Возвращает log-строки.
    f_start/f_end — из сцены; экспорт всегда идёт С кадра f_start
    (f_ref для tkeys и запечённого трансформа File SOP)."""
    scene = bpy.context.scene
    f_start, f_end = scene.frame_start, scene.frame_end
    bake_dir = os.path.join(folder_path, BAKED_BAKE_DIR)
    os.makedirs(bake_dir, exist_ok=True)
    ext = 'fbx' if fmt == 'FBX' else 'abc'
    log = []
    saved_frame = scene.frame_current
    for bi, br in enumerate(branches):
        label = br['label']
        update_progress((bi + 1) / (len(branches) + 1),
                        'Baking %s...' % label)
        if scene.bridge.new_version:
            version = 1
            payload = os.path.join(bake_dir,
                                   '%s.%d.%s' % (label, version, ext))
            while os.path.isfile(payload):
                version += 1
                payload = os.path.join(bake_dir,
                                       '%s.%d.%s' % (label, version, ext))
        else:
            payload = os.path.join(bake_dir, '%s.%s' % (label, ext))
        # f_ref = f_start: его трансформ File SOP×FBX запекает в точки
        scene.frame_set(f_start)
        bpy.ops.object.select_all(action='DESELECT')
        for ob in br['objs']:
            ob.select_set(True)
        bpy.context.view_layer.objects.active = br['objs'][0]
        try:
            if fmt == 'ALEMBIC':
                bpy.ops.wm.alembic_export(
                    filepath=payload,
                    check_existing=False,
                    selected=True,
                    start=f_start,
                    end=f_end,
                    flatten=False,
                    uvs=True,
                    packuv=False,
                    normals=True,
                    orcos=False,
                    face_sets=True,
                    apply_subdiv=True)
            else:
                _arm = br['kind'] == 'armature'
                bpy.ops.export_scene.fbx(
                    filepath=payload,
                    use_selection=True,
                    object_types={'ARMATURE', 'MESH'} if _arm
                    else {'MESH'},
                    add_leaf_bones=True,
                    bake_anim=True,
                    bake_anim_simplify_factor=0.0,
                    bake_anim_use_nla_strips=False,
                    bake_anim_use_all_actions=False,
                    bake_anim_force_startend_keying=True)
        except Exception as e:
            br['payload'] = None
            log.append('BAKED payload %s: FAIL (%s)' % (label, e))
            continue
        br['payload'] = payload
        br['fps'] = int(scene.render.fps)
        log.append('BAKED payload %s: %s frames %d..%d'
                   % (label, payload.replace('\\', '/'), f_start, f_end))
        br['tkeys'] = None
        if fmt == 'FBX' and br['kind'] == 'mesh':
            for ob in br['objs']:
                if baked_has_deform_anim(ob):
                    log.append(
                        'WARN %s: FBX не несёт деформ-анимацию '
                        '(шейп-кеи/модификаторы) — используйте формат '
                        'Alembic' % label)
                    break
            _props, _anim = baked_relative_track(br['objs'][0],
                                                 f_start, f_end)
            if _anim:
                br['tkeys'] = _props
    scene.frame_set(saved_frame)
    return log


# узлы чужих веток sopnet/geo — зачищаются при смене формата/типа пейлоада
_BAKED_DEAD = ('usd_payload', 'fbxcharacterimport', 'rest_snap',
               'skel_only', 'rest_clean', 'rigpose', 'rig_propagate',
               'bonedeform', 'xform_anim', 'abc_payload', 'unpack1')


def _baked_wire_geo_net(hou, geo_net, br, fmt, log):
    """Проводка sopnet/geo ветки BAKED на каждый экспорт (идемпотентно).
    Alembic: file1 → unpack1 (File SOP = один packed-прим). FBX skinned:
    file1+xform_units (фолбэк) + kinefx-цепь. FBX mesh: file1 →
    xform_units → [xform_anim с tkeys]. Выходы default/proxy/simproxy."""
    label = br['label']
    payload = br['payload']

    def _node(name, ntype):
        n = geo_net.node(name)
        if n is not None and n.type().name() != ntype:
            try:
                n.destroy()
            except Exception:
                return None
            n = None
        if n is None:
            n = geo_net.createNode(ntype, name)
        return n

    src = None
    if fmt == 'ALEMBIC':
        for _dead in _BAKED_DEAD + ('file1', 'xform_units'):
            _dn = geo_net.node(_dead)
            if _dn is not None:
                try:
                    _dn.destroy()
                except Exception:
                    pass
        # ридер — alembic-SOP с frame=$F (САМОЕ важное: File SOP и
        # alembic-SOP с дефолтным литералом frame=1.0 читают один кадр).
        # loadmode='unpack' — сразу полигоны (packed-прим для cgeo не годится)
        ab = _node('abc_payload', 'alembic')
        ab.parm('fileName').set(payload)
        try:
            ab.parm('frame').setExpression('$F')
            ab.parm('fps').set(float(br.get('fps') or 24))
            ab.parm('loadmode').set('unpack')
            ab.parm('includeXform').set(1)
        except Exception:
            pass
        try:
            ab.parm('reload').pressButton()
        except Exception:
            pass
        src = ab
    else:
        _ui = geo_net.node('usd_payload')
        if _ui is not None:
            try:
                _ui.destroy()
            except Exception:
                pass
        f1 = _node('file1', 'file')
        f1.parm('file').set(payload)
        xf = _node('xform_units', 'xform')
        xf.parmTuple('s').set((0.01, 0.01, 0.01))
        xf.setInput(0, f1)
        src = xf
        if br['kind'] == 'armature':
            # kinefx-цепь на ТОМ ЖЕ пейлоаде (как COMPONENT/FBX):
            # fbxcharacterimport конвертирует юниты сам. Валидация →
            # фолбэк на File-ветку (file1 → xform_units).
            for _dead in ('abc_payload', 'xform_anim'):
                _dn = geo_net.node(_dead)
                if _dn is not None:
                    try:
                        _dn.destroy()
                    except Exception:
                        pass
            chain = build_stage_rig_chain(geo_net, payload)
            ok, msg = stage_rig_chain_ok(chain)
            if ok:
                src = chain['bonedeform']
                log.append('kinefx chain %s: ok (%s)' % (label, msg))
            else:
                log.append('kinefx chain %s: FALLBACK to File SOP (%s)'
                           % (label, msg))
        else:
            for _dead in ('abc_payload', 'fbxcharacterimport', 'rest_snap',
                          'skel_only', 'rest_clean', 'rigpose',
                          'rig_propagate', 'bonedeform'):
                _dn = geo_net.node(_dead)
                if _dn is not None:
                    try:
                        _dn.destroy()
                    except Exception:
                        pass
            xa = geo_net.node('xform_anim')
            if br.get('tkeys'):
                if xa is None:
                    xa = geo_net.createNode('xform', 'xform_anim')
                xa.setInput(0, xf)
                try:
                    set_node_parms(hou, xa, br['tkeys'])
                except Exception as e:
                    log.append('tkeys %s: FAIL (%s)' % (label, e))
            elif xa is not None:
                try:
                    xa.destroy()
                except Exception:
                    pass

    pr = _node('polyreduce1', 'polyreduce::2.0')
    try:
        pr.parm('percentage').set(25.0)
    except Exception:
        pass
    pr.setInput(0, src)
    outd = _node('default', 'output')
    outd.setInput(0, src)
    for onm in ('proxy', 'simproxy'):
        on = _node(onm, 'output')
        on.setInput(0, pr)

    # раскладка сверху вниз — на каждый экспорт (правило юзера)
    try:
        layout_stage_geo_net(geo_net)
    except Exception:
        pass


def _baked_materials(stage, cgeo, label, mats, log):
    """materiallibrary + componentmaterial ветки BAKED (mtlx из текстур
    Blender — адаптированная копия логики COMPONENT-ветки b2h_op.py).
    Возвращает cm-ноду или None."""
    mat = label + '_mat'
    if not mats:
        mats = [{'name': mat, 'files': {}}]
    # adoption: cm-сигнал важнее порядка слотов (в слотах персонажей
    # часто лежат легаси-материалы — правило «по первому» махалось)
    lib = None
    for _sp in mats:
        _cand = find_stage_lib(stage, _sp['name'])
        if _cand is None:
            continue
        if find_cm_for_lib(stage, _cand) is not None:
            lib = _cand
            break
        if lib is None:
            lib = _cand
    adopted_lib = lib is not None
    if adopted_lib:
        _acm = find_cm_for_lib(stage, lib)
        if _acm is not None:
            log.append('branch %s: adopted %s (общий материал, cm=%s)'
                       % (label, lib.name(), _acm.name()))
            return None
        bind_mat = lib.name()
        mats = [_sp for _sp in mats if _sp['name'] == bind_mat] or mats
    else:
        bind_mat = mats[0]['name']
    lib_name = 'b2h_baked_mat_' + label
    if lib is None:
        lib = stage.createNode('materiallibrary', lib_name)
        try:
            lib.parm('matpathprefix').set('/ASSET/mtl/')
        except Exception:
            pass
    in_names = {'diffuseColor': 'base_color',
                'metallic': 'metalness',
                'roughness': 'specular_roughness',
                'normal': 'normal'}
    for spec in mats:
        mn = spec['name']
        # adoption: поверхность чужого материала сохраняем (ручные твики),
        # освежаем только текстурные ноды <mn>_<slot>
        sf = lib.node(mn) if adopted_lib else None
        for ch in list(lib.children()):
            try:
                cn = ch.name()
            except Exception:
                continue
            if (cn == mn or cn.startswith(mn + '_')) and ch != sf:
                ch.destroy()
        if sf is None:
            sf = lib.createNode('mtlxstandard_surface', mn)
        for key, fp in spec['files'].items():
            if key not in in_names:
                continue
            tx = lib.createNode('mtlximage', '%s_%s' % (mn, key))
            tx.parm('file').set(fp)
            if key == 'normal':
                try:
                    tx.parm('signature').set('vector3')
                except Exception:
                    pass
                nm2 = lib.createNode('mtlxnormalmap',
                                     '%s_%smap' % (mn, key))
                try:
                    nm2.setInput(nm2.inputIndex('in'), tx)
                    sf.setInput(sf.inputIndex(in_names[key]), nm2)
                except Exception:
                    pass
                continue
            elif key != 'diffuseColor':
                try:
                    tx.parm('signature').set('float')
                except Exception:
                    pass
            try:
                sf.setInput(sf.inputIndex(in_names[key]), tx)
            except Exception:
                pass
        if not spec['files']:
            try:
                sf.parmTuple('base_color').set((0.5, 0.5, 0.5))
            except Exception:
                pass
    try:
        lib.layoutChildren()
    except Exception:
        pass

    cm_name = 'baked_' + label + '_cm'
    cm = None
    for n in stage.children():
        if n.type().name() == 'componentmaterial' and n.name() == cm_name:
            cm = n
            break
    if cm is None:
        cm = stage.createNode('componentmaterial', cm_name)
    try:
        cm.parm('matspecpath1').set('/ASSET/materials/%s' % bind_mat)
    except Exception:
        pass
    if not cm.inputs():
        try:
            cm.parm('variantset').set('mtl')
            cm.parm('nummaterials').set(1)
            cm.parm('primpattern1').set('/ASSET/geo')
            cm.parm('matspecpath1').set('/ASSET/materials/%s' % bind_mat)
        except Exception:
            pass
    cm.setInput(0, cgeo)
    cm.setInput(1, lib)
    # резолв РЕАЛЬНОГО пути материала из композа (как COMPONENT):
    # биндинг на несуществующий прим = «нет текстур»
    try:
        cm.cook(force=True)
        mst = cm.stage()
        real = None
        for p in mst.Traverse():
            if p.GetTypeName() == 'Material' and p.GetName() == bind_mat:
                real = str(p.GetPath())
                break
        if real and cm.parm('matspecpath1').eval() != real:
            cm.parm('matspecpath1').set(real)
            cm.cook(force=True)
            log.append('mat path resolved: %s' % real)
    except Exception:
        pass
    return cm


def build_baked_stage(hou, stage, branches, fmt, hip_dir):
    """Собирает /stage-дерево BAKED: per-ветка cgeo (кеш в sopnet/geo) +
    materiallibrary + componentmaterial → b2h_baked_variants (cgv) →
    b2h_baked (componentoutput). Идемпотентно (reuse по именам);
    layoutChildren НЕ зовётся. Возвращает log-строки."""
    log = []
    # метрики раскладки — как COMPONENT: новые ветки колонками ВЛЕВО от
    # существующих нод, cgeo — в ряд componentgeometry
    try:
        min_x = min((n.position()[0] for n in stage.children()), default=0.0)
    except Exception:
        min_x = 0.0
    top_y = None
    for n in stage.children():
        if n.type().name() == 'componentgeometry':
            try:
                py = n.position()[1]
            except Exception:
                continue
            top_y = py if top_y is None else max(top_y, py)
    if top_y is None:
        try:
            min_y = min((n.position()[1] for n in stage.children()),
                        default=0.0)
        except Exception:
            min_y = 0.0
        top_y = min_y - 4.0
    base_x = min_x - 7.0
    cgv_x = base_x - 3.5 * len(branches)

    cms = []
    for bi, br in enumerate(branches):
        if not br.get('payload'):
            continue
        label = br['label']
        bx = base_x - bi * 7.0
        name = 'baked_' + label
        cgeo = None
        for n in stage.children():
            if n.type().name() != 'componentgeometry':
                continue
            try:
                if n.parm('geovariantname').eval() == name:
                    cgeo = n
                    break
            except Exception:
                continue
        if cgeo is None:
            cgeo = stage.createNode('componentgeometry', name)
            cgeo.setPosition((bx, top_y))
            for pn, pv in (('sourceinput', 0),
                           ('geovariantname', name),
                           ('bindmaterials', 'nobind'),
                           ('topologyhandling', 'animated'),
                           ('authortimesamples', 'auto'),
                           ('enforcemodelkind', 1),
                           ('attribs', '* ^__* ^usd*')):
                try:
                    cgeo.parm(pn).set(pv)
                except Exception:
                    pass
        # §2.1 фикс №3: топология сэмплится вместе с points — на КАЖДЫЙ
        # экспорт (иначе битый proxy в анимированном ассете)
        try:
            cgeo.parm('authortimesamples').set('auto')
            cgeo.parm('topologyhandling').set('animated')
        except Exception:
            pass
        geo_net = cgeo.node('sopnet/geo')
        if geo_net is not None:
            _baked_wire_geo_net(hou, geo_net, br, fmt, log)

        mats = collect_material_specs(br['meshes'])
        cm = _baked_materials(stage, cgeo, label, mats, log)
        if cm is not None:
            try:
                cm.setPosition((bx + 2.0, top_y - 2.0))
            except Exception:
                pass
            cms.append(cm)
        try:
            lib = stage.node('b2h_baked_mat_' + label)
            if lib is not None:
                lib.setPosition((bx + 4.0, top_y))
        except Exception:
            pass
        log.append('branch %s: cgeo=%s payload=%s'
                   % (label, cgeo.path(),
                      br['payload'].replace('\\', '/')))

    if not cms:
        return log

    cgv = None
    for n in stage.children():
        if n.type().name() == 'componentgeometryvariants' \
                and n.name() == 'b2h_baked_variants':
            cgv = n
            break
    if cgv is None:
        cgv = stage.createNode('componentgeometryvariants',
                               'b2h_baked_variants')
        cgv.setPosition((cgv_x, top_y - 4.5))
        try:
            cgv.parm('variantset').set('geo')
            cgv.parm('variantsource').set(0)
            cgv.parm('variantcount').set(1)
            cgv.parm('variantnamesrc').set(0)
        except Exception:
            pass
    try:
        have = set(i.path() for i in cgv.inputs() if i)
    except Exception:
        have = set()
    n_in = len([i for i in cgv.inputs() if i])
    for cm in cms:
        try:
            if cm.path() not in have:
                cgv.setInput(n_in, cm)
                n_in += 1
        except Exception:
            pass

    cout = stage.node('b2h_baked')
    if cout is None or cout.type().name() != 'componentoutput':
        if cout is not None:
            try:
                cout.destroy()
            except Exception:
                pass
        cout = stage.createNode('componentoutput', 'b2h_baked')
        cout.setPosition((cgv_x, top_y - 4.5))
        # пармы — ОБЯЗАТЕЛЬНО до makedirs: hip может лежать в
        # защищённой папке (10.11.2026: bin/untitled.hip → PermissionError
        # съедал все set() и оставлял полуконфигурированную ноду)
        usd_dir = os.path.join(hip_dir, 'usd', 'assets', 'baked')
        usd_path = os.path.join(usd_dir, 'baked.usd')
        try:
            cout.parm('rootprim').set('/baked')
            cout.parm('kind').set('component')
            cout.parm('setassetname').set(1)
            cout.parm('assetname').set('baked')
            cout.parm('setassetidentifier').set(1)
            cout.parm('assetidentifier').set(usd_path)
            cout.parm('lopoutput').set(usd_path)
            cout.parm('savestyle').set('flattenimplicitlayers')
            cout.parm('localize').set(1)
            cout.parm('variantlayers').set(0)
            cout.parm('mode').set(0)
            cout.setDisplayFlag(True)
        except Exception:
            pass
        try:
            os.makedirs(usd_dir, exist_ok=True)
        except Exception as e:
            log.append('WARN: не могу создать %s (%s) — hip в '
                       'защищённой папке? сохраните hip в рабочее место'
                       % (usd_dir, e))
    else:
        # переиспользование: донастраиваем полуконфигурированные ноды
        # (создание при битом hip могло оборваться — 10.11.2026)
        try:
            if cout.parm('rootprim').eval() != '/baked':
                _usd_dir = os.path.join(hip_dir, 'usd', 'assets', 'baked')
                _usd_path = os.path.join(_usd_dir, 'baked.usd')
                cout.parm('rootprim').set('/baked')
                cout.parm('setassetidentifier').set(1)
                cout.parm('assetidentifier').set(_usd_path)
                cout.parm('lopoutput').set(_usd_path)
                log.append('cout b2h_baked: полуконфигурированная нода '
                           'донастроена (rootprim=/baked)')
        except Exception:
            pass
    try:
        cout.setInput(0, cgv)
        log.append('cgv=%s cout=%s' % (cgv.path(), cout.path()))
    except Exception:
        pass
    return log

    
    