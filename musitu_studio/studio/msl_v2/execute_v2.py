"""Native operation mapping candidate. NO live worker or CLI entrypoint.
Only a trusted, separately reviewed sandbox host may construct a BpyBackend.
No output/render method is enabled here; no native execution is qualified.
"""
from .compile_plan import compile_scene
from .registry import GEOMETRY

# This interface consumes *raw scene bytes*, not an externally supplied plan.
def apply_scene(raw, backend):
 p=compile_scene(raw)
 backend.begin(p)
 for m in p['materials']:backend.material(m)
 # All groups/geometry precede instantiation; groups parent only groups.
 for n in p['operations']:
  if n['op'] in ('group.v1','grid_instances.v1'):backend.group(n)
  elif n['op'] in GEOMETRY:backend.primitive(n)
  else:raise ValueError('unregistered operation')
 for n in p['operations']:
  if n['op']=='grid_instances.v1':
   for i in n['instances']:backend.instance(n['id'],i)
 for l in p['lights']:backend.light(l)
 for c in p['cameras']:backend.camera(c)
 for t in p['tracks']:backend.track(t)
 for s in p['shots']:backend.shot(s)
 backend.finish(p)
 return p

class BpyBackend:
 """Reviewed-source candidate; instantiate only inside approved pinned Blender sandbox.
 No provider, network, process, environment access, file export or autoexecution.
 """
 def __init__(self):
  import bpy
  from mathutils import Vector
  if tuple(bpy.app.version)!=(4,5,14):raise RuntimeError('unapproved Blender version')
  self.b=bpy;self.Vector=Vector
 def begin(self,p):
  b=self.b;b.ops.wm.read_factory_settings(use_empty=True);self.s=b.context.scene
  self.objects={};self.materials={};self.s.unit_settings.system='METRIC';self.s.unit_settings.scale_length=1
  self.s['msl_plan_sha256']=p['plan_sha256'];self.s.frame_start=1;self.s.frame_end=p['end_tick']
  r=self.s.render;r.fps=p['fps']['num'];r.fps_base=p['fps']['den'];r.engine='CYCLES';self.s.cycles.device='CPU';self.s.cycles.samples=8
  r.threads_mode='FIXED';r.threads=2;r.resolution_x=320;r.resolution_y=200;r.resolution_percentage=100;r.image_settings.file_format='PNG'
  r.image_settings.color_mode='RGB';r.image_settings.color_depth='8'
  self.s.world=b.data.worlds.new('MSL_world');self.s.world.color=(.05,.05,.05)
 def material(self,m):
  x=self.b.data.materials.new(m['id']);x.use_nodes=True
  bs=x.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*m['base_color'],1);bs.inputs['Metallic'].default_value=m['metallic'];bs.inputs['Roughness'].default_value=m['roughness'];bs.inputs['Emission Color'].default_value=(*m['emission_color'],1);bs.inputs['Emission Strength'].default_value=m['emission_strength'];self.materials[m['id']]=x
 def _transform(self,o,n,parent):
  if parent is not None:o.parent=self.objects[parent]
  o.location=n['translation_m'];x,y,z,w=n['rotation_xyzw'];o.rotation_mode='QUATERNION';o.rotation_quaternion=(w,x,y,z);o.scale=n['scale'];o.name=n['id'];o['msl_id']=n['id'];self.objects[n['id']]=o
 def group(self,n):
  o=self.b.data.objects.new(n['id'],None);self.s.collection.objects.link(o);self._transform(o,n,n['parent'])
 def primitive(self,n):
  b=self.b;op=n['op'];d=n.get('dimensions_m')
  if op=='box.v1':b.ops.mesh.primitive_cube_add(size=1)
  elif op=='cylinder.v1':b.ops.mesh.primitive_cylinder_add(vertices=32,radius=.5,depth=1)
  elif op=='sphere.v1':b.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=.5)
  elif op=='plane.v1':b.ops.mesh.primitive_plane_add(size=1);d=[*d,1]
  elif op=='torus.v1':b.ops.mesh.primitive_torus_add(major_segments=32,minor_segments=12,major_radius=n['major_radius_m'],minor_radius=n['minor_radius_m'])
  else:raise ValueError('unknown primitive')
  o=b.context.object
  if d is not None:
   o.dimensions=d;b.ops.object.transform_apply(location=False,rotation=False,scale=True)
  o.data.materials.append(self.materials[n['material']]);self._transform(o,n,n['parent'])
 def instance(self,parent,i):
  p=self.objects[i['prototype']];o=self.b.data.objects.new(i['id'],p.data);self.s.collection.objects.link(o);self._transform(o,i,parent)
 def _look(self,o,target):o.rotation_euler=(self.Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()
 def light(self,l):
  data=self.b.data.lights.new(l['id'],'AREA' if l['op']=='area.v1' else 'POINT');data.energy=l['power_w'];data.color=l['color'];o=self.b.data.objects.new(l['id'],data);self.s.collection.objects.link(o);o.location=l['location_m'];o['msl_id']=l['id'];self.objects[l['id']]=o
  if l['op']=='area.v1':data.shape='DISK';data.size=l['size_m'];self._look(o,l['target_m'])
 def camera(self,c):
  d=self.b.data.cameras.new(c['id']);o=self.b.data.objects.new(c['id'],d);self.s.collection.objects.link(o);o.location=c['location_m'];self._look(o,c['target_m']);o['msl_id']=c['id'];self.objects[c['id']]=o;d.clip_start=.01;d.clip_end=20000
  if c['op']=='perspective.v1':d.type='PERSP';d.lens=c['lens_mm']
  else:d.type='ORTHO';d.ortho_scale=c['ortho_scale_m']
 def track(self,t):
  o=self.objects[t['target']];prop={'translation_m':'location','scale':'scale'}[t['property']]
  for k in t['keys']:
   if prop=='location':o.location=k['value']
   else:o.scale=k['value']
   o.keyframe_insert(data_path=prop,frame=k['frame'])
  # Blender 4.5 action-slot channelbag API, no dynamic user attribute names.
  a=o.animation_data.action;slot=o.animation_data.action_slot;matched=0
  for layer in a.layers:
   for strip in layer.strips:
    bag=strip.channelbag(slot)
    if bag:
     for fc in bag.fcurves:
      if fc.data_path==prop:
       matched+=1
       for k in fc.keyframe_points:k.interpolation='CONSTANT' if t['interpolation']=='STEP' else 'LINEAR'
  if matched!=3:raise RuntimeError('animation channel mismatch')
 def shot(self,s):
  marker=self.s.timeline_markers.new(s['id'],frame=s['start_tick']+1);marker.camera=self.objects[s['camera']]
 def finish(self,p):
  self.s.camera=self.objects[p['shots'][0]['camera']];self.s.frame_set(1)
