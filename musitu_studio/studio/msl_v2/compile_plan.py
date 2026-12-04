"""Pure deterministic compiler: no provider, filesystem access or bpy."""
import hashlib
from .parse import parse_scene
from .semantic import validate
from .estimate import estimate
from .normalize import digest

def compile_scene(raw):
 s=validate(parse_scene(raw));budget=estimate(s);nodes={n['id']:n for n in s['nodes']};used={s['scene_id']}|{n['id'] for k in ('nodes','materials','lights','cameras','shots') for n in s[k]}
 ops=[]
 for n in s['nodes']:
  if n['op']=='grid_instances.v1':
   p=nodes[n['prototype']];ops.append({**n,'instances':[]})
   for y in range(n['count_y']):
    for x in range(n['count_x']):
     i='I_'+hashlib.sha256(f"grid.v1:{n['id']}:{x}:{y}".encode()).hexdigest()[:40]
     if i in used:raise ValueError('derived ID collision')
     used.add(i);ops[-1]['instances'].append({'id':i,'prototype':p['id'],'translation_m':[x*n['spacing_m'][0],y*n['spacing_m'][1],0],'rotation_xyzw':p['rotation_xyzw'],'scale':p['scale']})
  else:ops.append(n)
 tracks=[{**t,'keys':[{**k,'frame':k['tick']+1} for k in t['keys']]} for t in s['tracks']]
 plan={'schema':'musitu.blender.plan.v2','compiler':'2.0.0-offline.1','scene_sha256':digest(s),'scene_id':s['scene_id'],'seed':s['seed'],'fps':s['fps'],'end_tick':s['end_tick'],'materials':s['materials'],'operations':ops,'lights':s['lights'],'cameras':s['cameras'],'tracks':tracks,'shots':s['shots'],'output_requests':s['output_requests'],'estimate':budget,'profile':'offline-contract-only','execution_authorized':False}
 return {**plan,'plan_sha256':digest(plan)}
