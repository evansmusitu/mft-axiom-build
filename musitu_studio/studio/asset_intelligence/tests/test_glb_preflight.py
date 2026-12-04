import copy,json,struct,unittest,tempfile
from pathlib import Path
from musitu_studio.studio.asset_intelligence.glb_preflight import inspect_glb
from musitu_studio.studio.asset_intelligence.registry import Registry,sha

def fixture():
    bin_data=struct.pack('<9f3H',0,0,0,1,0,0,0,1,0,0,1,2)
    d={'asset':{'version':'2.0'},'buffers':[{'byteLength':len(bin_data)}],
       'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':36,'target':34962},{'buffer':0,'byteOffset':36,'byteLength':6,'target':34963}],
       'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3','min':[0,0,0],'max':[1,1,0]}, {'bufferView':1,'componentType':5123,'count':3,'type':'SCALAR'}],
       'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1}]}], 'nodes':[{'mesh':0}], 'scenes':[{'nodes':[0]}], 'scene':0}
    return d,bin_data

def pack(d,b):
    j=json.dumps(d,separators=(',',':')).encode() if isinstance(d,dict) else d
    j+=b' '*(-len(j)%4);b+=b'\0'*(-len(b)%4)
    chunks=struct.pack('<I4s',len(j),b'JSON')+j+struct.pack('<I4s',len(b),b'BIN\0')+b
    return struct.pack('<4sII',b'glTF',2,12+len(chunks))+chunks

class PreflightTests(unittest.TestCase):
    def test_static_triangle(self):
        raw=pack(*fixture());r=inspect_glb(raw)
        self.assertIsInstance(r,dict)
        self.assertEqual(r['triangles'],1);self.assertEqual(r['vertices'],3)
        self.assertEqual(r['content_sha256'],sha(raw));self.assertEqual(r['bounds_m'],[[0.,0.,0.],[1.,1.,0.]])
        self.assertFalse(r['execution_authorized']);self.assertFalse(r['commercial_approved']);self.assertEqual(r['status'],'PREFLIGHT_ONLY')
    def test_external_uri(self):
        d,b=fixture();d['buffers'][0]['uri']='https://example.invalid/model.bin'
        with self.assertRaises(ValueError):inspect_glb(pack(d,b))
    def test_reject_unsupported_features(self):
        for key,value in [('images',[{'uri':'file:///etc/passwd'}]),('extensionsUsed',['KHR_draco_mesh_compression']),('animations',[]),('extras',{'script':'x'})]:
            d,b=fixture();d[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):inspect_glb(pack(d,b))
    def test_binary_corruption(self):
        raw=pack(*fixture())
        for bad in [raw[:-1],b'BLENDER'+raw,raw[:4]+struct.pack('<I',1)+raw[8:],raw+b'junk',b'x'*65537]:
            with self.subTest(size=len(bad)),self.assertRaises(ValueError):inspect_glb(bad)
    def test_invalid_accessor_and_index(self):
        for changes in [{'count':999999999},{'byteOffset':2},{'sparse':{}},{'count':True}]:
            d,b=fixture();d['accessors'][0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):inspect_glb(pack(d,b))
        d,b=fixture()
        with self.assertRaises(ValueError):inspect_glb(pack(d,b[:-2]+struct.pack('<H',3)))
    def test_nan_and_false_bounds(self):
        d,b=fixture()
        with self.assertRaises(ValueError):inspect_glb(pack(d,struct.pack('<f',float('nan'))+b[4:]))
        d['accessors'][0]['max']=[2,1,0]
        with self.assertRaises(ValueError):inspect_glb(pack(d,b))
    def test_duplicate_json_and_hierarchy(self):
        d,b=fixture();j=json.dumps(d).encode();j=j.replace(b'"version": "2.0"',b'"version":"2.0","version":"2.0"')
        with self.assertRaises(ValueError):inspect_glb(pack(j,b))
        d['nodes'][0]['children']=[0]
        with self.assertRaises(ValueError):inspect_glb(pack(d,b))
    def test_repeatability_and_quarantine(self):
        raw=pack(*fixture());self.assertEqual(inspect_glb(raw),inspect_glb(raw))
        with tempfile.TemporaryDirectory() as t:
            r=Registry(Path(t)/'db','tenant_a')
            try:
                rec=r.add('model',raw,source='synthetic GLB',license_id='CC0-1.0',license_evidence=b'claim',tags=[],dependencies=[])
                self.assertEqual(rec['status'],'QUARANTINED');self.assertRaises(ValueError,r.resolve,rec['asset_id'])
            finally:r.close()
    def test_registered_inspection_tenant_integrity(self):
        from musitu_studio.studio.asset_intelligence.glb_preflight import inspect_registered_model
        raw=pack(*fixture())
        with tempfile.TemporaryDirectory() as t:
            r=Registry(Path(t)/'db','tenant_a');s=Registry(Path(t)/'db','tenant_b')
            try:
                rec=r.add('model',raw,source='synthetic GLB',license_id='CC0-1.0',license_evidence=b'claim',tags=[],dependencies=[])
                aid=rec['asset_id'];out=inspect_registered_model(r,aid)
                self.assertEqual(out['asset_id'],aid);self.assertEqual(out['asset_status'],'QUARANTINED');self.assertEqual(r.get(aid),rec)
                with self.assertRaises(ValueError):inspect_registered_model(s,aid)
                r._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?',(b'bad','tenant_a',rec['license_sha256']))
                with self.assertRaises(ValueError):inspect_registered_model(r,aid)
            finally:s.close();r.close()
    def test_bool_refs_and_range(self):
        for field in ('scene','nodes','meshes'):
            d,b=fixture()
            if field=='scene':d[field]=False
            elif field=='nodes':d[field][0]['mesh']=False
            else:d[field][0]['primitives'][0]['indices']=True
            with self.subTest(field=field),self.assertRaises(ValueError):inspect_glb(pack(d,b))
        d,b=fixture();d['bufferViews'][1]['byteOffset']=32
        with self.assertRaises(ValueError):inspect_glb(pack(d,b))
    def test_32bit_index_profile(self):
        d,b=fixture();d['accessors'][1]['componentType']=5125;d['bufferViews'][1]['byteLength']=12;d['buffers'][0]['byteLength']=48
        self.assertEqual(inspect_glb(pack(d,b[:36]+struct.pack('<3I',0,1,2)))['triangles'],1)
    def test_seeded_mutations_do_not_crash(self):
        import random
        rng=random.Random(2099);raw=pack(*fixture());accepted=rejected=0
        for i in range(500):
            bad=bytearray(raw);pos=rng.randrange(len(bad));bad[pos]^=rng.randrange(1,256)
            try:
                out=inspect_glb(bytes(bad));self.assertFalse(out['execution_authorized']);self.assertFalse(out['commercial_approved']);accepted+=1
            except ValueError:rejected+=1
        self.assertGreater(rejected,0);self.assertEqual(accepted+rejected,500)
