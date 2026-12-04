import math
from .registry import SCHEMA,check,GEOMETRY
from .normalize import numeric,quaternion

def validate(s):
 check(s,SCHEMA);s=numeric(s)
 ids={s['scene_id']};groups={}
 for k in ('materials','nodes','lights','cameras','shots'):
  groups[k]={}
  for item in s[k]:
   i=item['id']
   if i in ids:raise ValueError('duplicate global id')
   ids.add(i);groups[k][i]=item
 nodes=groups['nodes'];materials=groups['materials'];ordered=[];active=set();done=set()
 def visit(i,depth=1):
  if i not in nodes or i in active or depth>16:raise ValueError('invalid parent graph')
  if i in done:return
  active.add(i);n=nodes[i];p=n['parent']
  if p is not None:
   if p not in nodes or nodes[p]['op']!='group.v1':raise ValueError('parent must be group')
   visit(p,depth+1)
  active.remove(i);done.add(i);ordered.append(n)
 for i in sorted(nodes):visit(i)
 for n in ordered:
  n['rotation_xyzw']=quaternion(n['rotation_xyzw']);op=n['op']
  if op in GEOMETRY and n['material'] not in materials:raise ValueError('material reference')
  if op=='torus.v1' and n['minor_radius_m']>=n['major_radius_m']:raise ValueError('torus radii')
  if op=='grid_instances.v1':
   p=nodes.get(n['prototype'])
   if not p or p['op'] not in GEOMETRY:raise ValueError('invalid prototype')
   # Grid copies prototype local rotation/scale and geometry; not its translation or animation.
   if n['scale'][0]!=n['scale'][1] or n['scale'][1]!=n['scale'][2]:raise ValueError('grid requires uniform scale')
  if n['op']=='group.v1' and len(set(n['scale']))!=1:raise ValueError('group requires uniform scale')
 # Evaluate hierarchy scale/translation bounds conservatively independent of rotations.
 bounds={};depths={}
 for n in ordered:
  depths[n['id']]=depths.get(n['parent'],0)+1
  if depths[n['id']]>16:raise ValueError('parent depth limit')
  ps,pt=bounds.get(n['parent'],(1,0));ws=ps*max(n['scale']);wt=pt+ps*math.hypot(*n['translation_m']);
  if ws>100 or wt>10000:raise ValueError('world transform limit')
  bounds[n['id']]=(ws,wt)
  if n['op']=='grid_instances.v1':
   proto=nodes[n['prototype']];offset=math.hypot((n['count_x']-1)*n['spacing_m'][0],(n['count_y']-1)*n['spacing_m'][1])
   if ws*max(proto['scale'])>100 or wt+ws*offset>10000:raise ValueError('instance world transform limit')
 if not 1<=s['fps']['num']/s['fps']['den']<=60:raise ValueError('fps range')
 seen=set();keys=0
 for t in s['tracks']:
  k=(t['target'],t['property']);n=nodes.get(t['target'])
  if k in seen or not n or n['op'] not in GEOMETRY:raise ValueError('track target/duplicate')
  if any(x.get('prototype')==t['target'] for x in ordered):raise ValueError('animated prototype unsupported')
  ticks=[x['tick'] for x in t['keys']];keys+=len(ticks)
  if ticks!=sorted(set(ticks)) or ticks[0]!=0 or ticks[-1]>=s['end_tick'] or keys>256:raise ValueError('track time/count')
  ps,pt=bounds.get(n['parent'],(1,0))
  for key in t['keys']:
   if t['property']=='scale' and ps*max(key['value'])>100:raise ValueError('animated scale limit')
   if t['property']=='translation_m' and pt+ps*math.hypot(*key['value'])>10000:raise ValueError('animated world limit')
  seen.add(k)
 for a in s['cameras']+s['lights']:
  if 'target_m' in a:
   v=[x-y for x,y in zip(a['target_m'],a['location_m'])]
   if math.hypot(*v)<.001 or math.hypot(*v[:2])<.001:raise ValueError('degenerate look-at')
 shots=sorted(s['shots'],key=lambda x:x['start_tick']);end=0
 for shot in shots:
  if shot['camera'] not in groups['cameras'] or shot['start_tick']!=end or shot['end_tick']<=end:raise ValueError('shot coverage')
  end=shot['end_tick']
 if end!=s['end_tick']:raise ValueError('shot coverage')
 for k in ('materials','lights','cameras'):s[k]=sorted(s[k],key=lambda x:x['id'])
 s['nodes']=ordered;s['tracks']=sorted(s['tracks'],key=lambda x:(x['target'],x['property']));s['shots']=shots;s['output_requests']=sorted(s['output_requests'])
 return s
