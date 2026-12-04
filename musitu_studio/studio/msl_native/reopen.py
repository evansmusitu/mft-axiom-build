"""Blender-side independent read-back of a produced ``scene.blend``.

Runs in a second, separate, isolated Blender process with auto-execution
disabled. It only describes what the file contains as typed JSON; every
comparison with the approved plan happens later on the host in pure Python,
so this script cannot approve anything.
"""
import sys

# Blender's embedded Python ignores PYTHONDONTWRITEBYTECODE; never write caches into the source tree.
sys.dont_write_bytecode = True

import hashlib
import json
import socket
from pathlib import Path

SCHEMA = 'musitu.blender.reopen.v2'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def numbers(values):
    return [float(v) for v in values]


def describe(bpy, blend_path):
    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()

    def ident(obj):
        return None if obj is None else obj.get('msl_id', None)

    objects = []
    for obj in sorted(scene.objects, key=lambda o: o.name):
        world = obj.matrix_world
        item = {'name': obj.name, 'msl_id': ident(obj), 'type': obj.type, 'parent': ident(obj.parent),
                'parent_name': None if obj.parent is None else obj.parent.name,
                'location': numbers(obj.location), 'rotation_mode': obj.rotation_mode,
                'rotation_quaternion': numbers(obj.rotation_quaternion), 'rotation_euler': numbers(obj.rotation_euler),
                'scale': numbers(obj.scale), 'data': None if obj.data is None else obj.data.name,
                'world_location': numbers(world.translation),
                'world_minus_z': numbers(world.to_3x3() @ __import__('mathutils').Vector((0, 0, -1))),
                'modifiers': len(obj.modifiers), 'constraints': len(obj.constraints),
                'hide_render': bool(obj.hide_render), 'library': obj.library is not None}
        if obj.type == 'MESH':
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            mesh.calc_loop_triangles()
            xs = [numbers(v.co) for v in mesh.vertices]
            item['mesh'] = {'vertices': len(mesh.vertices), 'polygons': len(mesh.polygons),
                            'triangles': len(mesh.loop_triangles),
                            'bounds_min': [min(p[i] for p in xs) for i in range(3)],
                            'bounds_max': [max(p[i] for p in xs) for i in range(3)],
                            'materials': [None if m is None else m.name for m in obj.data.materials],
                            'users': obj.data.users}
            evaluated.to_mesh_clear()
        elif obj.type == 'LIGHT':
            light = obj.data
            item['light'] = {'type': light.type, 'energy': float(light.energy), 'color': numbers(light.color),
                             'shape': getattr(light, 'shape', None), 'size': float(getattr(light, 'size', 0.0))}
        elif obj.type == 'CAMERA':
            cam = obj.data
            item['camera'] = {'type': cam.type, 'lens': float(cam.lens), 'ortho_scale': float(cam.ortho_scale),
                              'clip_start': float(cam.clip_start), 'clip_end': float(cam.clip_end)}
        curves = []
        data = obj.animation_data
        if data is not None and data.action is not None:
            slot = data.action_slot
            for layer in data.action.layers:
                for strip in layer.strips:
                    bag = strip.channelbag(slot) if slot is not None else None
                    if bag is None:
                        continue
                    for fc in bag.fcurves:
                        curves.append({'data_path': fc.data_path, 'index': fc.array_index,
                                       'extrapolation': fc.extrapolation, 'modifiers': len(fc.modifiers),
                                       'keys': [[float(k.co[0]), float(k.co[1]), k.interpolation] for k in fc.keyframe_points]})
            item['animation'] = {'action': data.action.name, 'drivers': len(data.drivers), 'nla_tracks': len(data.nla_tracks),
                                 'fcurves': sorted(curves, key=lambda c: (c['data_path'], c['index']))}
        objects.append(item)

    materials = []
    for material in sorted(bpy.data.materials, key=lambda m: m.name):
        entry = {'name': material.name, 'use_nodes': bool(material.use_nodes), 'users': material.users}
        if material.use_nodes:
            nodes = material.node_tree.nodes
            entry['node_types'] = sorted(n.bl_idname for n in nodes)
            entry['links'] = len(material.node_tree.links)
            bsdf = nodes.get('Principled BSDF')
            if bsdf is not None:
                entry['principled'] = {
                    'base_color': numbers(bsdf.inputs['Base Color'].default_value)[:3],
                    'metallic': float(bsdf.inputs['Metallic'].default_value),
                    'roughness': float(bsdf.inputs['Roughness'].default_value),
                    'emission_color': numbers(bsdf.inputs['Emission Color'].default_value)[:3],
                    'emission_strength': float(bsdf.inputs['Emission Strength'].default_value),
                    'linked_inputs': sorted(i.name for i in bsdf.inputs if i.is_linked)}
        materials.append(entry)

    r = scene.render
    c = scene.cycles
    v = scene.view_settings
    return {
        'schema': SCHEMA, 'blend_sha256': sha256_file(blend_path),
        'blender': {'version': list(bpy.app.version), 'build_hash': bpy.app.build_hash.decode('ascii', 'replace'),
                    'background': bool(bpy.app.background), 'factory_startup': bool(bpy.app.factory_startup),
                    'scripts_auto_execute': bool(bpy.context.preferences.filepaths.use_scripts_auto_execute)},
        'network_interfaces': sorted(name for _, name in socket.if_nameindex()),
        'scene': {'name': scene.name, 'msl_plan_sha256': scene.get('msl_plan_sha256'),
                  'frame_start': scene.frame_start, 'frame_end': scene.frame_end, 'frame_current': scene.frame_current,
                  'fps': r.fps, 'fps_base': float(r.fps_base), 'camera': ident(scene.camera),
                  'world_color': None if scene.world is None else numbers(scene.world.color),
                  'world_use_nodes': None if scene.world is None else bool(scene.world.use_nodes),
                  'unit_system': scene.unit_settings.system, 'unit_scale': float(scene.unit_settings.scale_length)},
        'render': {'engine': r.engine, 'device': c.device, 'samples': c.samples, 'threads_mode': r.threads_mode,
                   'threads': r.threads, 'resolution': [r.resolution_x, r.resolution_y, r.resolution_percentage],
                   'file_format': r.image_settings.file_format, 'color_mode': r.image_settings.color_mode,
                   'color_depth': r.image_settings.color_depth, 'view_transform': v.view_transform, 'look': v.look,
                   'display_device': scene.display_settings.display_device},
        'objects': objects, 'materials': materials,
        'markers': sorted(({'name': m.name, 'frame': m.frame, 'camera': ident(m.camera)} for m in scene.timeline_markers),
                          key=lambda m: m['frame']),
        'counts': {'scenes': len(bpy.data.scenes), 'objects': len(bpy.data.objects), 'meshes': len(bpy.data.meshes),
                   'materials': len(bpy.data.materials), 'actions': len(bpy.data.actions), 'texts': len(bpy.data.texts),
                   'libraries': len(bpy.data.libraries), 'images': len(bpy.data.images),
                   'node_groups': len(bpy.data.node_groups), 'collections': len(bpy.data.collections),
                   'cameras': len(bpy.data.cameras), 'lights': len(bpy.data.lights), 'worlds': len(bpy.data.worlds),
                   'scene_objects': len(scene.objects)},
    }


def main(argv):
    args = argv[argv.index('--') + 1:] if '--' in argv else []
    if len(args) != 4 or args[0::2] != ['--blend', '--out']:
        raise SystemExit('usage: blender -b --python reopen.py -- --blend FILE --out FILE')
    blend = Path(args[1])
    out = Path(args[3])
    if out.exists():
        raise SystemExit('refusing to overwrite an existing report')
    import bpy
    result = bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    if 'FINISHED' not in result:
        raise SystemExit('could not open blend file')
    out.write_text(json.dumps(describe(bpy, blend), indent=1, sort_keys=True) + '\n')
    print('MUSITU_REOPEN_WRITTEN', flush=True)


if __name__ == '__main__':
    main(sys.argv)
