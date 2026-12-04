"""Independent offline structural checks. NOT Blender reopen or render qualification.
All paths are trusted local inputs, exact regular-file set, no symlink following.
"""
import hashlib,json,os,stat,struct,zlib,math
from pathlib import Path
LIMIT=64*1024*1024
EXPECTED={'scene.blend','scene.glb','preview.png'}

def require(ok,why):
 if not ok:raise ValueError(why)
def png_check(b):
 require(b[:8]==b'\x89PNG\r\n\x1a\n','PNG signature');i=8;chunks=[];header=None;end=False;seen_data=False
 while i<len(b):
  require(i+12<=len(b),'PNG truncated');n,typ=struct.unpack_from('>I4s',b,i);require(n<=len(b)-i-12,'PNG chunk bound');v=b[i+8:i+8+n];crc=struct.unpack_from('>I',b,i+8+n)[0];require(zlib.crc32(typ+v)==crc,'PNG CRC');i+=n+12
  if typ==b'IHDR':require(header is None and i==33 and n==13,'PNG header');header=struct.unpack('>IIBBBBB',v);require(header in ((320,200,8,2,0,0,0),(320,200,8,6,0,0,0)),'PNG profile')
  elif typ==b'IDAT':require(header is not None and not end,'PNG IDAT');chunks.append(v);seen_data=True
  elif typ==b'IEND':require(n==0 and seen_data and i==len(b),'PNG end');end=True;break
  else:require(typ[0]&32,'unsupported PNG critical chunk')
 require(end,'PNG missing end');stride=320*(3 if header[3]==2 else 4);cap=(stride+1)*200;d=zlib.decompressobj();raw=d.decompress(b''.join(chunks),cap+1);require(len(raw)==cap and d.eof and not d.unused_data and not d.unconsumed_tail,'PNG decompression bound')
 prev=bytearray(stride);first=None;nonuniform=False;channels=stride//320
 for y in range(200):
  row=bytearray(raw[y*(stride+1)+1:(y+1)*(stride+1)]);f=raw[y*(stride+1)];require(f<=4,'PNG filter')
  for x in range(stride):
   a=row[x-channels] if x>=channels else 0;c=prev[x-channels] if x>=channels else 0;b0=prev[x]
   if f==1:v=a
   elif f==2:v=b0
   elif f==3:v=(a+b0)//2
   elif f==4:
    p=a+b0-c;pa,pb,pc=abs(p-a),abs(p-b0),abs(p-c);v=a if pa<=pb and pa<=pc else b0 if pb<=pc else c
   else:v=0
   row[x]=(row[x]+v)&255
  for x in range(0,stride,channels):
   px=bytes(row[x:x+3]);first=px if first is None else first;nonuniform|=px!=first
  prev=row
 require(nonuniform,'uniform preview');return {'width':320,'height':200}

def glb_check(b):
 require(len(b)>=28,'GLB short');magic,version,total=struct.unpack_from('<4sII',b);require(magic==b'glTF' and version==2 and total==len(b),'GLB header')
 size,kind=struct.unpack_from('<II',b,12);require(kind==0x4e4f534a and 0<size<=2*1024*1024 and size%4==0 and 20+size+8<=len(b),'GLB JSON chunk')
 def pairs(items):
  r={}
  for k,v in items:require(k not in r,'GLB duplicate key');r[k]=v
  return r
 def bad(_):raise ValueError('GLB nonfinite')
 try:j=json.loads(b[20:20+size].decode('utf-8'),object_pairs_hook=pairs,parse_constant=bad)
 except (UnicodeError,RecursionError) as e:raise ValueError('GLB JSON') from e
 require(type(j) is dict and type(j.get('asset')) is dict and j['asset'].get('version')=='2.0','GLB asset')
 n,t=struct.unpack_from('<II',b,20+size);require(t==0x004e4942 and n%4==0 and n+28+size==len(b),'GLB BIN chunk')
 def walk(o,depth=0):
  require(depth<=32,'GLB nesting')
  if type(o) is dict:
   require(not ({'uri','extensions','extensionsUsed','extensionsRequired','sparse'}&set(o)),'GLB external/extension/sparse unsupported')
   for v in o.values():walk(v,depth+1)
  elif type(o) is list:
   for v in o:walk(v,depth+1)
  elif type(o) is float:require(math.isfinite(o),'GLB nonfinite')
 walk(j)
 def uint(v):return type(v) is int and 0<=v<=LIMIT
 buffers=j.get('buffers');require(type(buffers) is list and len(buffers)==1 and type(buffers[0]) is dict and uint(buffers[0].get('byteLength')) and 0<=n-buffers[0]['byteLength']<=3,'GLB buffer')
 views=j.get('bufferViews',[]);access=j.get('accessors',[]);require(type(views) is list and type(access) is list and len(views)<=4096 and len(access)<=4096,'GLB accessor count')
 for v in views:
  require(type(v) is dict and type(v.get('buffer')) is int and v['buffer']==0,'GLB view buffer');off=v.get('byteOffset',0);length=v.get('byteLength');require(uint(off) and uint(length) and length>0 and off+length<=buffers[0]['byteLength'],'GLB view range')
 for a in access:
  require(type(a) is dict,'GLB accessor');idx=a.get('bufferView');ct=a.get('componentType');typ=a.get('type');count=a.get('count');off=a.get('byteOffset',0)
  require(type(idx) is int and 0<=idx<len(views) and type(ct) is int and ct in (5120,5121,5122,5123,5125,5126) and type(typ) is str and typ in ('SCALAR','VEC2','VEC3','VEC4','MAT4') and uint(count) and count>0 and uint(off),'GLB accessor fields')
  width={5120:1,5121:1,5122:2,5123:2,5125:4,5126:4}[ct];element=width*{'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4,'MAT4':16}[typ];v=views[idx];stride=v.get('byteStride',element);require(type(stride) is int and element<=stride<=252 and stride%width==0 and off%width==0 and off+(count-1)*stride+element<=v['byteLength'],'GLB accessor range')
 nodes=j.get('nodes');meshes=j.get('meshes');require(type(nodes) is list and type(meshes) is list and 0<len(nodes)<=256 and 0<len(meshes)<=128,'GLB topology')
 mesh_triangles=[]
 for m in meshes:
  mt=0
  require(type(m) is dict and type(m.get('primitives')) is list and 0<len(m['primitives'])<=16,'GLB primitive')
  for p in m['primitives']:
   require(type(p) is dict and type(p.get('attributes')) is dict and 'POSITION' in p['attributes'],'GLB attributes')
   for ix in list(p['attributes'].values())+([p['indices']] if 'indices' in p else []):require(type(ix) is int and 0<=ix<len(access),'GLB primitive reference')
   pos=access[p['attributes']['POSITION']];require(p.get('mode',4)==4 and type(p.get('mode',4)) is int and pos['componentType']==5126 and pos['type']=='VEC3','GLB triangle/position profile')
   require(pos['count']<=300000,'GLB vertex limit')
   count=pos['count']
   if 'indices' in p:
    ind=access[p['indices']];require(ind['type']=='SCALAR' and ind['componentType'] in (5121,5123,5125),'GLB index type');count=ind['count']
   require(count%3==0 and count<=300000,'GLB triangle count');mt+=count//3
  mesh_triangles.append(mt)
 parents={};triangles=mesh_nodes=0
 for ni,node in enumerate(nodes):
  require(type(node) is dict,'GLB node')
  if 'mesh' in node:
   require(type(node['mesh']) is int and 0<=node['mesh']<len(meshes),'GLB mesh reference');triangles+=mesh_triangles[node['mesh']];mesh_nodes+=1
  if 'children' in node:
   require(type(node['children']) is list and all(type(i) is int and 0<=i<len(nodes) for i in node['children']),'GLB child reference')
   for child in node['children']:
    require(child not in parents and child!=ni,'GLB multiple parents/self cycle');parents[child]=ni
 require(0<mesh_nodes<=128 and triangles<=100000,'GLB evaluated geometry budget')
 for ni in range(len(nodes)):
  visited={ni};cur=ni
  while cur in parents:
   cur=parents[cur];require(cur not in visited,'GLB cyclic graph');visited.add(cur)
   require(len(visited)<=32,'GLB graph depth')
 animations=j.get('animations',[]);require(type(animations) is list and len(animations)<=128,'GLB animation count')
 for animation in animations:
  require(type(animation) is dict and type(animation.get('channels')) is list and type(animation.get('samplers')) is list,'GLB animation shape')
  samplers=animation['samplers'];require(len(samplers)<=128 and len(animation['channels'])<=128,'GLB animation count')
  for sampler in samplers:
   require(type(sampler) is dict and sampler.get('interpolation','LINEAR') in ('LINEAR','STEP'),'GLB animation interpolation')
   for k in ('input','output'):require(type(sampler.get(k)) is int and 0<=sampler[k]<len(access),'GLB animation accessor')
   a=access[sampler['input']];v=access[sampler['output']];require(a['type']=='SCALAR' and a['componentType']==5126 and a['count']<=64 and v['count']==a['count'] and v['componentType']==5126,'GLB animation sampler')
  for c in animation['channels']:
   require(type(c) is dict and type(c.get('sampler')) is int and 0<=c['sampler']<len(samplers) and type(c.get('target')) is dict,'GLB animation channel');target=c['target'];require(type(target.get('node')) is int and 0<=target['node']<len(nodes) and target.get('path') in ('translation','scale','rotation'),'GLB animation target')
   require(access[samplers[c['sampler']]['output']]['type']==('VEC4' if target['path']=='rotation' else 'VEC3'),'GLB animation output')
 # No native reopen, evaluated mesh verification or Khronos conformance claim.
 return {'nodes':len(nodes),'meshes':len(meshes),'accessors':len(access),'evaluated_mesh_nodes':mesh_nodes,'declared_triangles':triangles,'animation_clips':len(animations)}

def inspect_artifacts(directory):
 p=Path(directory);require(not p.is_symlink() and p.is_dir(),'artifact directory');require({x.name for x in p.iterdir()}==EXPECTED,'artifact set');out={};total=0
 for name in sorted(EXPECTED):
  fd=os.open(p/name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
  with os.fdopen(fd,'rb') as f:
   st=os.fstat(f.fileno());require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=LIMIT-total,'artifact file bound');b=f.read(st.st_size+1);require(len(b)==st.st_size,'artifact size changed')
  total+=len(b)
  if name.endswith('.png'):meta=png_check(b)
  elif name.endswith('.glb'):meta=glb_check(b)
  else:require(len(b)>=12 and b[:7]==b'BLENDER','BLEND magic only');meta={'native_reopen':'NOT_RUN'}
  out[name]={'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest(),**meta}
 return {'structural_checks':out,'native_render_verified':False,'qualification':'STRUCTURAL_ONLY'}
