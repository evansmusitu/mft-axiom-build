"""Closed, mesh-only GLB 2.0 quarantine profile. No native import or I/O."""
import math
import struct
import hashlib
from ..msl_v2.parse import parse_scene
from ..msl_v2.normalize import canonical, numeric

MAX_BYTES = 2 * 1024 * 1024
MAX_VERTICES = 20000
MAX_TRIANGLES = 20000
SANITIZER = 'mesh-only-glb/1'

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def shape(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required) | set(optional), 'unsupported GLB fields')

def uint(v, cap=MAX_BYTES):
    require(type(v) is int and 0 <= v <= cap, 'GLB integer bound')
    return v

def one(x):
    require(type(x) is list and len(x) == 1, 'single mesh profile')
    return x[0]

def sanitize_glb(raw):
    require(type(raw) is bytes and 28 <= len(raw) <= MAX_BYTES, 'GLB byte bound')
    magic, version, size = struct.unpack_from('<4sII', raw)
    require(magic == b'glTF' and version == 2 and size == len(raw), 'GLB header')
    js, kind = struct.unpack_from('<II', raw, 12)
    require(kind == 0x4e4f534a and 0 < js <= 65536 and js % 4 == 0 and 28 + js <= len(raw), 'GLB JSON chunk')
    d = parse_scene(raw[20:20+js])
    bn, kind = struct.unpack_from('<II', raw, 20+js)
    require(kind == 0x004e4942 and bn % 4 == 0 and 28 + js + bn == len(raw), 'GLB BIN chunk')
    binary = raw[28+js:]
    shape(d, ('asset','scene','scenes','nodes','meshes','buffers','bufferViews','accessors'))
    shape(d['asset'], ('version',))
    require(d['asset']['version'] == '2.0' and uint(d['scene']) == 0, 'GLB version/scene')
    scene = one(d['scenes']); shape(scene, ('nodes',)); require(type(scene['nodes']) is list and len(scene['nodes']) == 1 and uint(scene['nodes'][0]) == 0, 'scene root')
    node = one(d['nodes']); shape(node, ('mesh',)); require(uint(node['mesh']) == 0, 'mesh node')
    mesh = one(d['meshes']); shape(mesh, ('primitives',)); primitive = one(mesh['primitives']); shape(primitive, ('attributes','indices'), ('mode',)); require(uint(primitive.get('mode',4)) == 4, 'triangle mode')
    attrs = primitive['attributes']; shape(attrs, ('POSITION',)); require(uint(attrs['POSITION']) == 0 and uint(primitive['indices']) == 1, 'accessor order')
    buf = one(d['buffers']); shape(buf, ('byteLength',)); bl = uint(buf['byteLength']); require(0 <= bn-bl <= 3 and not any(binary[bl:]), 'buffer padding')
    views = d['bufferViews']; access = d['accessors']; require(type(views) is list and len(views) == 2 and type(access) is list and len(access) == 2, 'two packed accessors')
    ranges=[]; decoded=[]
    for i, (v,a) in enumerate(zip(views,access)):
        shape(v, ('buffer','byteLength'), ('byteOffset','target')); require(uint(v['buffer']) == 0, 'view buffer')
        if 'target' in v: require(uint(v['target']) == (34962 if i == 0 else 34963), 'view target')
        off=uint(v.get('byteOffset',0)); length=uint(v['byteLength']); require(off % 4 == 0 and 0 < length <= bl-off, 'view range/alignment')
        shape(a, ('bufferView','componentType','count','type'), ('byteOffset','min','max')); require(uint(a['bufferView']) == i and uint(a.get('byteOffset',0)) == 0, 'accessor offset')
        ct=uint(a['componentType']); count=uint(a['count'],MAX_VERTICES if i==0 else 3*MAX_TRIANGLES)
        require(count>0, 'empty accessor')
        if i==0:
            require(ct==5126 and a['type']=='VEC3' and length==12*count and {'min','max'}<=a.keys(), 'position profile/bounds')
            vals=[list(x) for x in struct.iter_unpack('<3f',binary[off:off+length])]
            require(all(math.isfinite(x) and abs(x)<=1000 for vtx in vals for x in vtx), 'position bounds')
            columns=list(zip(*vals))
        else:
            require(ct in (5123,5125) and a['type']=='SCALAR' and count%3==0 and length==count*(2 if ct==5123 else 4), 'index profile')
            vals=[x[0] for x in struct.iter_unpack('<H' if ct==5123 else '<I',binary[off:off+length])]
            columns=[vals]
        for key, fn in [('min',min),('max',max)]:
            if key in a:
                val=a[key]; require(type(val) is list and len(val)==len(columns) and all(type(x) in (int,float) and x==fn(col) for x,col in zip(val,columns)), 'accessor extrema mismatch')
        ranges.append((off,off+length)); decoded.append(vals)
    require(ranges[0][0]==0 and ranges[0][1]==ranges[1][0] and ranges[1][1]==bl, 'overlap or hidden buffer data')
    pos,idx=decoded
    require(all(i<len(pos) for i in idx),'out-of-range index')
    for a,b,c in zip(idx[::3],idx[1::3],idx[2::3]):
        require(len({a,b,c})==3,'duplicate triangle index')
        u=[x-y for x,y in zip(pos[b],pos[a])]; v=[x-y for x,y in zip(pos[c],pos[a])]
        cross=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
        require(math.hypot(*cross)>1e-12,'degenerate triangle')
    return {'schema':'musitu.studio.sanitized-mesh.v1','sanitizer':SANITIZER,'source_sha256':hashlib.sha256(raw).hexdigest(),'positions':numeric(pos),'indices':idx,'triangles':len(idx)//3}
