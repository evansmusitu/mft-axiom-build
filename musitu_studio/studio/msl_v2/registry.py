"""One closed structural contract, rendered as Draft 2020-12 and enforced locally."""
import math,re

def num(lo,hi,integer=False):return {'type':'integer' if integer else 'number','minimum':lo,'maximum':hi}
def const(v):return {'const':v}
def enum(*v):return {'enum':list(v)}
def arr(item,lo,hi):return {'type':'array','items':item,'minItems':lo,'maxItems':hi}
def obj(**fields):return {'type':'object','properties':fields,'required':list(fields),'additionalProperties':False}
def union(*v):return {'oneOf':list(v)}
ID={'type':'string','pattern':r'^[A-Za-z][A-Za-z0-9_-]{0,47}$(?![\s\S])','maxLength':48}
VEC=arr(num(-1000,1000),3,3); COLOR=arr(num(0,1),3,3); SCALE=arr(num(.001,10),3,3); DIM=arr(num(.001,100),3,3); QUAT=arr(num(-100,100),4,4)
TRANS=dict(id=ID,parent=union(ID,{'type':'null'}),translation_m=VEC,rotation_xyzw=QUAT,scale=SCALE)
GEOMETRY={'box.v1':12,'cylinder.v1':128,'sphere.v1':1024,'plane.v1':2,'torus.v1':768}
NODE=union(obj(op=const('group.v1'),**TRANS),*[obj(op=const(o),**TRANS,dimensions_m=DIM,material=ID) for o in ('box.v1','cylinder.v1','sphere.v1')],obj(op=const('plane.v1'),**TRANS,dimensions_m=arr(num(.001,100),2,2),material=ID),obj(op=const('torus.v1'),**TRANS,major_radius_m=num(.001,100),minor_radius_m=num(.001,100),material=ID),obj(op=const('grid_instances.v1'),**TRANS,prototype=ID,count_x=num(1,128,True),count_y=num(1,128,True),spacing_m=arr(num(.001,100),2,2)))
MAT=obj(id=ID,op=const('principled.v1'),base_color=COLOR,metallic=num(0,1),roughness=num(0,1),emission_color=COLOR,emission_strength=num(0,10))
CAM=dict(id=ID,location_m=VEC,target_m=VEC)
LIGHT=dict(id=ID,location_m=VEC,power_w=num(0,5000),color=COLOR)
TRACK=union(*[obj(target=ID,property=const(p),interpolation=enum('STEP','LINEAR'),keys=arr(obj(tick=num(0,23,True),value=v),1,64)) for p,v in [('translation_m',VEC),('scale',SCALE)]])
SCHEMA={'$schema':'https://json-schema.org/draft/2020-12/schema',**obj(schema=const('musitu.blender.scene.v2'),version=const('2.0.0'),scene_id=ID,seed=num(0,2**32-1,True),fps=obj(num=num(1,120,True),den=num(1,1001,True)),end_tick=num(1,24,True),materials=arr(MAT,1,16),nodes=arr(NODE,1,64),lights=arr(union(obj(op=const('area.v1'),**LIGHT,target_m=VEC,size_m=num(.001,100)),obj(op=const('point.v1'),**LIGHT)),0,6),cameras=arr(union(obj(op=const('perspective.v1'),**CAM,lens_mm=num(10,200)),obj(op=const('ortho.v1'),**CAM,ortho_scale_m=num(.1,200))),1,2),tracks=arr(TRACK,0,128),shots=arr(obj(id=ID,camera=ID,start_tick=num(0,23,True),end_tick=num(1,24,True)),1,2),output_requests=arr(enum('blend','glb','preview_png'),3,3))}
SCHEMA['properties']['output_requests']['uniqueItems']=True

def check(v,s,path='$'):
 def fail():raise ValueError('invalid field '+path)
 if 'oneOf' in s:
  hits=0
  for a in s['oneOf']:
   try:check(v,a,path);hits+=1
   except ValueError:pass
  if hits!=1:fail()
  return
 if 'const' in s and (type(v)!=type(s['const']) or v!=s['const']):fail()
 if 'enum' in s and (type(v) is not str or v not in s['enum']):fail()
 t=s.get('type')
 if t=='object':
  if type(v) is not dict or set(v)!=set(s['required']):fail()
  for k,x in s['properties'].items():check(v[k],x,path+'.'+k)
 elif t=='array':
  if type(v) is not list or not s['minItems']<=len(v)<=s['maxItems']:fail()
  for i,x in enumerate(v):check(x,s['items'],f'{path}[{i}]')
  if s.get('uniqueItems') and len(set(v))!=len(v):fail()
 elif t=='string':
  if type(v) is not str or len(v)>s['maxLength'] or not re.fullmatch(s['pattern'],v):fail()
 elif t=='null':
  if v is not None:fail()
 elif t in ('number','integer'):
  if type(v) not in (int,float) or not math.isfinite(v) or not s['minimum']<=v<=s['maximum']:fail()
  if t=='integer' and type(v) is float and not v.is_integer():fail()
