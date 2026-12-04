"""Trusted Blender-side entry for MSL V2 local qualification.

Executed only by ``worker.py`` inside the pinned Blender binary. The scene is
validated and compiled by the existing MSL compiler before any bpy call, and
only the fixed reviewed opcode handlers of ``msl_v2.execute_v2`` touch bpy.
Scene data never becomes code: no exec/eval, drivers, add-on installs, text
datablocks, shell, network or provider access. Fixed output names only.
"""
import sys

# Blender's embedded Python ignores PYTHONDONTWRITEBYTECODE; never write caches into the source tree.
sys.dont_write_bytecode = True

import hashlib
import json
import os
import socket
import time
from pathlib import Path

EVIDENCE_SCHEMA = 'musitu.blender.scene-evidence.v2'
APPROVED_VERSION = (4, 5, 17)
NATIVE_TRIANGLES = {'box.v1': 12, 'cylinder.v1': 124, 'sphere.v1': 960, 'plane.v1': 2, 'torus.v1': 768}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def parse_args(argv):
    args = argv[argv.index('--') + 1:] if '--' in argv else []
    if len(args) != 6 or args[0::2] != ['--scene', '--expected-sha256', '--outdir']:
        raise SystemExit('usage: blender -b --python entry.py -- --scene FILE --expected-sha256 HEX --outdir DIR')
    return Path(args[1]), args[3], Path(args[5])


def approved_backend(bound=None):
    """The transferred handlers, admitted for the owner-verified 4.5.17 LTS binary only."""
    import bpy
    from mathutils import Vector
    from musitu_studio.studio.msl_v2.execute_v2 import BpyBackend

    meshes = dict(bound or {})

    class Blender4517Backend(BpyBackend):
        def primitive(self, n):
            data = meshes.get(n['id'])
            if data is None:
                return super().primitive(n)
            # A bound placeholder: geometry comes from the verified typed arrays of the binding
            # (already centred and fitted inside the box). No importer, no file, no modifier.
            mesh = bpy.data.meshes.new(n['id'])
            mesh.from_pydata([tuple(v) for v in data['vertices']], [], [tuple(t) for t in data['triangles']])
            mesh.update()
            o = bpy.data.objects.new(n['id'], mesh)
            self.s.collection.objects.link(o)
            o.data.materials.append(self.materials[n['material']])
            self._transform(o, n, n['parent'])

        def __init__(self):
            if tuple(bpy.app.version) != APPROVED_VERSION:
                raise RuntimeError('unapproved Blender version')
            self.b = bpy
            self.Vector = Vector

        def begin(self, p):
            super().begin(p)
            # Blender's rate is fps / fps_base, but the pinned glTF exporter
            # (io_scene_gltf2 4.5.51, exp/animation/keyframes.py) writes
            # seconds = frame / (fps * fps_base). The two agree only when
            # fps_base is 1, so an integral rate is stored in that form. The
            # host refuses fractional animated rates before starting Blender.
            num, den = p['fps']['num'], p['fps']['den']
            if num % den == 0:
                self.s.render.fps = num // den
                self.s.render.fps_base = 1.0
            elif p['tracks']:
                raise RuntimeError('fractional frame rate with animation is outside the native profile')

    return Blender4517Backend()


def measure(bpy, plan):
    """Native facts read back from the evaluated scene, not copied from the plan."""
    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    triangles = 0
    per_object = {}
    mesh_names = set()
    for obj in scene.objects:
        if obj.type != 'MESH':
            continue
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        mesh.calc_loop_triangles()
        count = len(mesh.loop_triangles)
        evaluated.to_mesh_clear()
        triangles += count
        per_object[obj.get('msl_id', obj.name)] = count
        mesh_names.add(obj.data.name)
    kinds = {}
    for obj in scene.objects:
        kinds[obj.type] = kinds.get(obj.type, 0) + 1
    return {'objects_by_type': kinds, 'mesh_objects': len(per_object), 'unique_mesh_datablocks': len(mesh_names),
            'evaluated_triangles': triangles, 'triangles_by_id': per_object,
            'materials': len(bpy.data.materials), 'actions': len(bpy.data.actions),
            'text_datablocks': len(bpy.data.texts), 'frame_range': [scene.frame_start, scene.frame_end],
            'fps': [scene.render.fps, scene.render.fps_base]}


def render_settings(bpy):
    scene = bpy.context.scene
    r = scene.render
    c = scene.cycles
    v = scene.view_settings
    return {'engine': r.engine, 'device': c.device, 'samples': c.samples, 'use_adaptive_sampling': bool(c.use_adaptive_sampling),
            'adaptive_threshold': c.adaptive_threshold, 'use_denoising': bool(c.use_denoising), 'denoiser': c.denoiser,
            'threads_mode': r.threads_mode, 'threads': r.threads, 'resolution': [r.resolution_x, r.resolution_y, r.resolution_percentage],
            'file_format': r.image_settings.file_format, 'color_mode': r.image_settings.color_mode,
            'color_depth': r.image_settings.color_depth, 'film_transparent': bool(r.film_transparent),
            'display_device': scene.display_settings.display_device, 'view_transform': v.view_transform, 'look': v.look,
            'exposure': v.exposure, 'gamma': v.gamma, 'seed': c.seed}


def main(argv):
    scene_path, expected, outdir = parse_args(argv)
    started = time.monotonic()
    raw = scene_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise SystemExit('scene digest mismatch')
    if outdir.is_symlink() or not outdir.is_dir() or any(outdir.iterdir()):
        raise SystemExit('output directory must be an existing empty directory')
    evidence_path = outdir.parent / 'evidence.json'
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    import bpy
    from musitu_studio.studio.msl_v2.execute_v2 import apply_scene
    bound, binding_sha256 = {}, None
    binding_path = outdir.parent / 'mesh_binding.json'
    if binding_path.is_file() and not binding_path.is_symlink():
        from musitu_studio.studio.asset_intelligence import mesh_binding
        document = mesh_binding.load(binding_path.read_bytes())
        mesh_binding.check(raw, document)             # recomputed here too; the host's check is not trusted
        bound = {item['node']: item for item in document['nodes']}
        binding_sha256 = document['binding_sha256']

    evidence = {'schema': EVIDENCE_SCHEMA, 'result': 'FAIL', 'input_sha256': expected,
                'blender': {'version': list(bpy.app.version), 'version_string': bpy.app.version_string,
                            'build_hash': bpy.app.build_hash.decode('ascii', 'replace'),
                            'build_date': bpy.app.build_date.decode('ascii', 'replace'),
                            'python': sys.version.split()[0], 'background': bool(bpy.app.background),
                            'factory_startup': bool(bpy.app.factory_startup),
                            'autoexec': bool(bpy.app.autoexec_fail) or bool(bpy.context.preferences.filepaths.use_scripts_auto_execute)},
                'network_interfaces': sorted(name for _, name in socket.if_nameindex()),
                'environment_keys': sorted(os.environ), 'execution_authorized_by_this_file': False}
    try:
        t0 = time.monotonic()
        if binding_sha256 is not None:
            evidence['mesh_binding_sha256'] = binding_sha256
        plan = apply_scene(raw, approved_backend(bound))
        t1 = time.monotonic()
        scene = bpy.context.scene
        if scene.get('msl_plan_sha256') != plan['plan_sha256']:
            raise RuntimeError('plan binding missing from native scene')
        scene.cycles.seed = plan['seed'] % (2 ** 31)
        # No host path, clock or timing metadata inside the image: the preview is
        # then byte-reproducible and does not leak the operator's environment.
        for flag in ('use_stamp', 'use_stamp_date', 'use_stamp_time', 'use_stamp_render_time', 'use_stamp_frame',
                     'use_stamp_frame_range', 'use_stamp_memory', 'use_stamp_hostname', 'use_stamp_camera',
                     'use_stamp_lens', 'use_stamp_scene', 'use_stamp_marker', 'use_stamp_filename',
                     'use_stamp_sequencer_strip', 'use_stamp_note'):
            if hasattr(scene.render, flag):
                setattr(scene.render, flag, False)
        measured = measure(bpy, plan)
        blend = outdir / 'scene.blend'
        glb = outdir / 'scene.glb'
        png = outdir / 'preview.png'
        scene.render.filepath = str(png)
        bpy.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False, compress=False, relative_remap=False)
        t2 = time.monotonic()
        result = bpy.ops.export_scene.gltf(filepath=str(glb), export_format='GLB', export_animations=True,
                                           export_extras=False, export_cameras=False, export_lights=False,
                                           export_yup=True, export_apply=False)
        if 'FINISHED' not in result:
            raise RuntimeError('glTF export did not finish')
        t3 = time.monotonic()
        result = bpy.ops.render.render(write_still=True)
        if 'FINISHED' not in result:
            raise RuntimeError('render did not finish')
        t4 = time.monotonic()
        produced = sorted(p.name for p in outdir.iterdir())
        if produced != ['preview.png', 'scene.blend', 'scene.glb']:
            raise RuntimeError('unexpected output set: ' + ','.join(produced)[:200])
        evidence.update(
            result='PASS', plan_sha256=plan['plan_sha256'], scene_sha256=plan['scene_sha256'], scene_id=plan['scene_id'],
            estimate=plan['estimate'], measured=measured, render=render_settings(bpy),
            seconds={'apply': round(t1 - t0, 4), 'save_blend': round(t2 - t1, 4), 'export_glb': round(t3 - t2, 4),
                     'render': round(t4 - t3, 4), 'total': round(t4 - started, 4)},
            files={p.name: {'bytes': p.stat().st_size, 'sha256': sha256_file(p)} for p in (blend, glb, png)})
    except Exception as exc:  # recorded, then re-raised so Blender exits non-zero
        evidence['error'] = (type(exc).__name__ + ': ' + str(exc))[:500]
        raise
    finally:
        evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + '\n')
        print('MUSITU_SCENE_EVIDENCE=' + json.dumps(evidence, sort_keys=True), flush=True)


if __name__ == '__main__':
    main(sys.argv)
