"""Bounded preflight for a narrow GLB 2.0 static mesh profile.
No file I/O, decompression, external resolution, native imports or approval.
Not a general glTF conformance validator or a sanitizer for Blender.
"""
import math
import struct
from .registry import LIMIT, require, sha
from ..msl_v2.parse import parse_scene

PROFILE='musitu.studio.glb-static-preflight.v1'
MAX_VERTICES=4096
MAX_INDICES=12288
MAX_COORDINATE=10000

def obj(value,required,optional=()):
    require(type(value) is dict and set(required)<=value.keys()<=set(required)|set(optional),'unsupported GLB object fields')
    return value

def array(value,n):
    require(type(value) is list and len(value)==n,'GLB array length');return value

def integer(value,lo,hi):
    require(type(value) is int and lo<=value<=hi,'GLB integer bounds');return value

def vec(value):
    require(type(value) is list and len(value)==3 and all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=MAX_COORDINATE for x in value),'GLB coordinate bounds')
    return value

def inspect_glb(raw):
    require(type(raw) is bytes and 28<=len(raw)<=LIMIT,'GLB size')
    magic,version,total=struct.unpack_from('<4sII',raw)
    require(magic==b'glTF' and version==2 and total==len(raw),'GLB header')
    jlen,jtype=struct.unpack_from('<I4s',raw,12)
    require(jtype==b'JSON' and 0<jlen<=len(raw)-28 and jlen%4==0,'GLB JSON chunk')
    offset=20+jlen
    blen,btype=struct.unpack_from('<I4s',raw,offset)
    require(btype==b'BIN\0' and blen>0 and blen%4==0 and offset+8+blen==len(raw),'GLB BIN chunk')
    blob=raw[offset+8:]
    d=obj(parse_scene(raw[20:offset]),('asset','buffers','bufferViews','accessors','meshes','nodes','scenes','scene'))
    asset=obj(d['asset'],('version',))
    require(asset['version']=='2.0','GLB asset version')
    buf=obj(array(d['buffers'],1)[0],('byteLength',))
    n=integer(buf['byteLength'],1,blen)
    require(blen-n<=3 and blob[n:]==b'\0'*(blen-n),'GLB padding')
    views=[]
    for v,target in zip(array(d['bufferViews'],2),(34962,34963)):
        v=obj(v,('buffer','byteLength'),('byteOffset','target'))
        integer(v['buffer'],0,0);integer(v.get('target',target),target,target)
        start=integer(v.get('byteOffset',0),0,n-1);length=integer(v['byteLength'],1,n)
        require(start%4==0 and start+length<=n,'GLB view bounds/alignment')
        views.append((start,length))
    require(views[0][0]==0 and views[0][1]==views[1][0] and views[1][0]+views[1][1]==n,'GLB contiguous profile')
    a,b=array(d['accessors'],2)
    a=obj(a,('bufferView','componentType','count','type','min','max'),('byteOffset',))
    b=obj(b,('bufferView','componentType','count','type'),('byteOffset',))
    integer(a['bufferView'],0,0);integer(b['bufferView'],1,1)
    integer(a['componentType'],5126,5126);require(a['type']=='VEC3' and b['type']=='SCALAR','GLB accessor type')
    it=integer(b['componentType'],5123,5125);require(it in (5123,5125),'GLB index type')
    integer(a.get('byteOffset',0),0,0);integer(b.get('byteOffset',0),0,0)
    vertices=integer(a['count'],3,MAX_VERTICES);indices=integer(b['count'],3,MAX_INDICES)
    width=2 if it==5123 else 4
    require(indices%3==0 and views[0][1]==vertices*12 and views[1][1]==indices*width,'GLB accessor size')
    mesh=obj(array(d['meshes'],1)[0],('primitives',))
    prim=obj(array(mesh['primitives'],1)[0],('attributes','indices'),('mode',))
    integer(obj(prim['attributes'],('POSITION',))['POSITION'],0,0);integer(prim['indices'],1,1);integer(prim.get('mode',4),4,4)
    integer(obj(array(d['nodes'],1)[0],('mesh',))['mesh'],0,0)
    integer(array(obj(array(d['scenes'],1)[0],('nodes',))['nodes'],1)[0],0,0);integer(d['scene'],0,0)
    coords=list(struct.iter_unpack('<3f',blob[:views[0][1]]))
    require(all(math.isfinite(x) and abs(x)<=MAX_COORDINATE for p in coords for x in p),'GLB nonfinite/large geometry')
    lo=[min(p[i] for p in coords) for i in range(3)];hi=[max(p[i] for p in coords) for i in range(3)]
    # Exact comparison in the accessor's float32 representation.
    def f32(xs):return [struct.unpack('<f',struct.pack('<f',x))[0] for x in vec(xs)]
    require(f32(a['min'])==lo and f32(a['max'])==hi,'GLB position bounds mismatch')
    require(all(x[0]<vertices for x in struct.iter_unpack('<H' if width==2 else '<I',blob[views[1][0]:n])),'GLB index out of range')
    return {'schema':PROFILE,'content_sha256':sha(raw),'bytes':len(raw),'vertices':vertices,'triangles':indices//3,'bounds_m':[lo,hi],'status':'PREFLIGHT_ONLY','execution_authorized':False,'commercial_approved':False}

def inspect_registered_model(registry,asset_id):
    """Read tenant-bound quarantined bytes; never promote or resolve them."""
    rec=registry.get(asset_id)
    require(rec['kind']=='model' and rec['status']=='QUARANTINED' and rec['commercial_approved'] is False,'quarantined model required')
    data=registry._readblob(rec['content_sha256'])
    require(len(data)==rec['bytes'],'content size')
    registry._readblob(rec['license_sha256'])
    return {**inspect_glb(data),'asset_id':asset_id,'asset_status':'QUARANTINED'}
