import bpy
import math
import pathlib
import re
import os
from mathutils import Matrix
from pathlib import Path

OFFSET = 1.5

data_paths = ['location', 'rotation_euler', 'scale']
array_indexs = [0, 1, 2]

houdini_parms = [
    ['tx', 'tz', 'ty'],
    ['rx', 'rz', 'ry'],
    ['sx', 'sz', 'sy']
]



def get(obj, attr):
    """Retrieve a nested attribute from an object using dot notation."""
    for part in attr.split('.'):
        obj = getattr(obj, part)
    return obj




def import_nodes(hou, nodes):

    # Deselect all
    bpy.ops.object.select_all(action='DESELECT')

    nodes_to_process = set()
    for node in nodes:
        nodes_to_process.add(node)

        current = node
        while current.inputs():
            parent_node = current.inputs()[0]
            nodes_to_process.add(parent_node)
            current = parent_node

    # Helper function to get hierarchy depth
    def get_parent_depth(node):
        depth = 0
        current = node
        while current.inputs():
            current = current.inputs()[0]
            depth += 1
        return depth
    
    # Sort by depth: parents first, then children, then grandchildren
    sorted_nodes = sorted(nodes_to_process, key=get_parent_depth)
    
    # Create/update all objects
    created_objects = {}  # sessionId -> Blender object


    for node in sorted_nodes:
        # Get parent object if exists (already created due to sorting)
        parent_obj = None
        parent_input = node.inputs()
        if parent_input:
            parent_uuid = parent_input[0].sessionId()
            parent_obj = created_objects.get(parent_uuid)
        
        # Create object with parent
        node_type = node.type().name()
        obj = None
        
        if node_type == 'cam':
            obj = create_camera(hou, node, parent_obj)
        elif node_type == 'hlight::2.0':
            obj = create_light(hou, node, parent_obj)
        elif node_type == 'null':
            obj = create_empty(hou, node, parent_obj)
        else:
            print(f"Node of type {node_type} isn't supported.")
            continue
        
        if obj:
            created_objects[node.sessionId()] = obj


    # Select new objects
    objects = list(created_objects.values())
    if objects:
        for ob in objects:
            ob.select_set(True)

        bpy.context.view_layer.objects.active = objects[0]

    # Refresh ui
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)

    print(f"Imported these objects: {objects}")


def create_camera(hou, node, parent_obj=None):
    
    # Unique id for the node, persists even after renaming
    uuid = node.sessionId()

    camera = find_object_with_uuid(uuid, 'CAMERA')

    if not camera: # Create object if not found
        camera_data = bpy.data.cameras.new(node.name())
        camera = bpy.data.objects.new(node.name(), camera_data)
        bpy.context.collection.objects.link(camera)

        camera['houdini_uuid'] = uuid



    # Now we can update the transform
    transform = extract_transform_from_node(hou, node)
    apply_transform_to_object(camera, transform)

    # Update parent
    if parent_obj and camera.parent != parent_obj:
        camera.parent = parent_obj
    elif not parent_obj and camera.parent:
        camera.parent = None



    # Get custom properties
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
        'type': 'projection',
        'resx': 'resx',
        'resy': 'resy',
        'sensor_width': 'aperture',
    }

    extra_parms = extract_parms_from_node(hou, node, property_parm_map)
    for extra_parm in extra_parms:
        apply_parm_to_object(camera, extra_parm)




    return camera

def create_light(hou, node, parent_obj=None):
    
    # Unique id for the node, persists even after renaming
    uuid = node.sessionId()
    light_type = node.parm('light_type').eval()
    is_cone = node.parm('coneenable').eval()

    light_types = {
        0: 'POINT',
        2: 'AREA',
        8: 'SUN',
    }

    light_name = light_types.get(light_type, 'POINT')

    if light_type == 0 and is_cone:
        light_name = 'SPOT'

    print(light_name)
    
    light = find_object_with_uuid(uuid, 'LIGHT')

    if not light: # Create object if not found
        light_data = bpy.data.lights.new(node.name(), type='POINT')
        light = bpy.data.objects.new(node.name(), light_data)
        bpy.context.collection.objects.link(light)

        light['houdini_uuid'] = uuid

    # Now we can update all the nodes properties

    light.data.type = light_name

    transform = extract_transform_from_node(hou, node)
    apply_transform_to_object(light, transform)


    # Update parent
    if parent_obj and light.parent != parent_obj:
        light.parent = parent_obj
    elif not parent_obj and light.parent:
        light.parent = None


    # Get custom properties
    property_parm_map = {
        # Blender Property Name: Houdini Parameter Name
        'energy': 'light_intensity',
        'exposure': 'light_exposure',
        'spot_size': 'coneangle',
        'angle': 'vm_envangle',
        'size': 'areasize1',
        'color': 'tuple:light_color'
    }

    extra_parms = extract_parms_from_node(hou, node, property_parm_map)
    for extra_parm in extra_parms:
        apply_parm_to_object(light, extra_parm)


    return light

def create_empty(hou, node, parent_obj=None):

    # Unique id for the node, persists even after renaming
    uuid = node.sessionId()

    empty = find_object_with_uuid(uuid, 'EMPTY')

    if not empty: # Create object if not found
        empty = bpy.data.objects.new(node.name(), None)
        bpy.context.collection.objects.link(empty)

        empty['houdini_uuid'] = uuid


    # Now we can update all the nodes properties

    transform = extract_transform_from_node(hou, node)
    apply_transform_to_object(empty, transform)


    # Update parent
    if parent_obj and empty.parent != parent_obj:
        empty.parent = parent_obj
    elif not parent_obj and empty.parent:
        empty.parent = None

    return empty


def apply_transform_to_object(obj, transform_data):
    """Apply transform data from Houdini to Blender object"""
    
    parms = ['tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'sx', 'sy', 'sz']
    
    # Map parms to Blender properties
    parm_map = {
        'tx': ('location', 0, 1),
        'ty': ('location', 2, 1),  # Negated
        'tz': ('location', 1, -1),
        'rx': ('rotation_euler', 0, 1),  # Add 90 degrees
        'ry': ('rotation_euler', 2, 1),
        'rz': ('rotation_euler', 1, -1),
        'sx': ('scale', 0, 1),
        'sy': ('scale', 1, 1),
        'sz': ('scale', 2, 1),
    }

    for parm_name in parms:
        if parm_name not in transform_data:
            continue
        parm_data = transform_data[parm_name]
        prop_name, index, multiplier = parm_map[parm_name]
        
        # Clear existing keyframes
        clear_animation_data(obj.animation_data, prop_name, index)
        
        if parm_data['animated']:
            for frame_data in parm_data['frames']:
                frame = frame_data['frame']
                value = frame_data['value'] * multiplier
                if parm_name in ['rx', 'ry', 'rz']:
                    if parm_name == 'rx' and obj.type!='EMPTY':
                        value += 90
                    value = math.radians(value)
                
                getattr(obj, prop_name)[index] = value
                obj.keyframe_insert(data_path=prop_name, index=index, frame=frame)
        else:
            value = parm_data['value'] * multiplier
            if parm_name in ['rx', 'ry', 'rz']:
                if parm_name == 'rx' and obj.type!='EMPTY':
                        value += 90
                value = math.radians(value)
            getattr(obj, prop_name)[index] = value

    
    obj.rotation_mode = transform_data['rOrd']


def extract_transform_from_node(hou, node):

    parms = ['tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'sx', 'sy', 'sz', 'scale']
    data = {}

    # Don't get scale for cameras
    if node.type().name() == 'cam':
        parms = parms[:-4]

    # Get frame range
    start = int(hou.playbar.playbackRange()[0])
    end = int(hou.playbar.playbackRange()[1])

    for parm_name in parms:
        parm = node.parm(parm_name)
        is_animated = len(parm.keyframes()) > 0 or parm.isTimeDependent()
        
        if is_animated:
            frames = []
            for frame in range(start, end + 1):
                frames.append({
                    'frame': frame,
                    'value': parm.evalAtFrame(frame)
                })
            data[parm_name] = {
                'animated': True,
                'frames': frames
            }
        else:
            data[parm_name] = {
                'animated': False,
                'value': parm.eval()
            }



    # Post-process: multiply sx/sy/sz by scale
    if 'scale' in data:
        scale_data = data['scale']
        scale_parms = ['sx', 'sy', 'sz']
        
        for scale_parm in scale_parms:
            if scale_parm not in data:
                continue
            
            parm_data = data[scale_parm]
            
            # Case 1 & 2: scale components are animated
            if parm_data['animated']:
                if scale_data['animated']:
                    # Both animated - multiply frame by frame
                    for i, frame_data in enumerate(parm_data['frames']):
                        frame_data['value'] *= scale_data['frames'][i]['value']
                else:
                    # Scale components animated, scale static
                    static_scale = scale_data['value']
                    for frame_data in parm_data['frames']:
                        frame_data['value'] *= static_scale
            
            # Case 3 & 4: scale components are static
            else:
                if scale_data['animated']:
                    # Scale components static, scale animated - promote to animated
                    static_value = parm_data['value']
                    frames = []
                    for scale_frame in scale_data['frames']:
                        frames.append({
                            'frame': scale_frame['frame'],
                            'value': static_value * scale_frame['value']
                        })
                    data[scale_parm] = {
                        'animated': True,
                        'frames': frames
                    }
                else:
                    # Both static - simple multiplication
                    parm_data['value'] *= scale_data['value']
        
        # Remove scale from data - Blender doesn't need it
        del data['scale']



    rOrd_mapping = {
        0: 'XZY',
        1: 'XYZ',
        2: 'ZXY',
        3: 'ZYX',
        4: 'YXZ',
        5: 'YZX'
    }

    # Get rotation order
    rOrd = node.parm('rOrd').eval()
    data['rOrd'] = rOrd_mapping.get(rOrd, 'XZY')

    return data

def extract_parms_from_node(hou, node, parm_map):

    # Get frame range
    start = int(hou.playbar.playbackRange()[0])
    end = int(hou.playbar.playbackRange()[1])

    data = []
    
    for prop_name, parm_name in parm_map.items():

        # Handle 3 floats tuple parms
        if parm_name.startswith('tuple:'):
            parm = node.parmTuple(parm_name[6:])
            is_animated = any(len(p.keyframes()) > 0 or p.isTimeDependent() for p in parm)
        else:
            parm = node.parm(parm_name)
            is_animated = len(parm.keyframes()) > 0 or parm.isTimeDependent()

        

        if is_animated:
            frames = []
            for frame in range(start, end + 1):
                frames.append({
                    'frame': frame,
                    'value': parm.evalAtFrame(frame)
                })
            data.append({
                'parm': prop_name,
                'animated': True,
                'frames': frames,
                'prop': prop_name,
            })
        else:
            data.append({
                'parm': prop_name,
                'animated': False,
                'value': parm.eval(),
                'prop': prop_name,
            })

    return data

def apply_parm_to_object(obj, data):

    prop_name = data['prop']
    data_path = f'data.{prop_name}'

    # Clear existing keyframes
    for index in range(3): # clear every axis - for tuple parms
        clear_animation_data(obj.data.animation_data, prop_name, index)

    if data['animated']:
        for frame_data in data['frames']:
            frame = frame_data['frame']
            value = frame_data['value']

            # Fix for Perspective prop
            if prop_name == 'type':
                if value == 0:
                    value = 'PERSP'
                else:
                    value = 'ORTHO'

            if prop_name == 'resx':
                bpy.context.scene.render.resolution_x = value
                return
            elif prop_name == 'resy':
                bpy.context.scene.render.resolution_y = value
                return
            
            if prop_name == 'sensor_width':
                obj.data.sensor_fit = 'AUTO'
                aspect_ratio = bpy.context.scene.render.resolution_y / bpy.context.scene.render.resolution_x
                if aspect_ratio > 1:
                    value *= aspect_ratio

            if prop_name == 'spot_size':
                value = math.radians(value)
            
            if prop_name == 'angle':
                value = math.radians(value)

            if prop_name == 'energy':
                value *= 10


            # Split the data_path to get owner and final property
            if '.' in prop_name:
                # For nested paths like 'dof.test'
                prop_owner_path, final_prop = prop_name.rsplit('.', 1)
                prop_owner = obj.data.path_resolve(prop_owner_path)
            else:
                # For simple paths like 'lens'
                prop_owner = obj.data
                final_prop = prop_name
            
            # Set the value
            try:
                setattr(prop_owner, final_prop, value)
                prop_owner.keyframe_insert(data_path=final_prop, frame=frame)
            except:
                pass
            
    else:
        value = data['value']

        # Fix for Perspective prop
        if prop_name == 'type':
            if value == 0:
                value = 'PERSP'
            else:
                value = 'ORTHO'

        if prop_name == 'resx':
            bpy.context.scene.render.resolution_x = value
            return
        elif prop_name == 'resy':
            bpy.context.scene.render.resolution_y = value
            return
        

        if prop_name == 'sensor_width':
            obj.data.sensor_fit = 'AUTO'
            aspect_ratio = bpy.context.scene.render.resolution_y / bpy.context.scene.render.resolution_x
            if aspect_ratio > 1:
                value *= aspect_ratio

        if prop_name == 'spot_size':
                value = math.radians(value)

        if prop_name == 'angle':
                value = math.radians(value)

        if prop_name == 'energy':
                value *= 10

        prop_owner, prop_name = data_path.rsplit('.', 1)
        try:
            setattr(obj.path_resolve(prop_owner), prop_name, value)
        except:
            pass
        

def find_object_with_uuid(uuid, obj_type):
    """
    obj_type: 'CAMERA', 'LIGHT', 'EMPTY',
    """

    for obj in bpy.context.scene.objects:
        if obj.type == obj_type:
            if obj.get("houdini_uuid") == uuid:
                return obj
    
    return None


def clear_animation_data(animation_data, prop_name, index):

    # Check if there is any animation on the object
    if animation_data and animation_data.action:
        if bpy.app.version >= (5, 0, 0):
            slot = animation_data.action_slot
            if slot and animation_data.action.layers:
                try:
                    # Access the specific channelbag for this slot
                    strip = animation_data.action.layers[0].strips[0]
                    channelbag = strip.channelbag(slot)
                    
                    fcurve = channelbag.fcurves.find(prop_name, index=index)
                    if fcurve:
                        channelbag.fcurves.remove(fcurve)
                except (IndexError, AttributeError):
                    pass
        else:
            fcurve = animation_data.action.fcurves.find(prop_name, index=index)
            if fcurve:
                animation_data.action.fcurves.remove(fcurve)
    
