import unittest,json,struct,zlib,tempfile,copy
from pathlib import Path
from musitu_studio.studio.msl_v2.execute_v2 import apply_scene
from musitu_studio.studio.msl_v2.verify_v2 import png_check,glb_check,inspect_artifacts
from musitu_studio.studio.msl_v2.legacy_v1 import inspect_contract
from musitu_studio.studio.job_schema import load_job
F=Path(__file__).parents[1]/'fixtures'/'orbit_reveal.json'
class MockBackend:
 def __init__(self):self.calls=[];self.ids=set()
 def begin(self,p):self.calls.append('begin')
 def material(self,m):self.calls.append('material');self.ids.add(m['id'])
 def group(self,n):
  if n['parent'] is not None and n['parent'] not in self.ids:raise RuntimeError('parent missing')
  self.calls.append('group');self.ids.add(n['id'])
 def primitive(self,n):
  if n['material'] not in self.ids:raise RuntimeError('material missing')
  self.calls.append(n['op']);self.ids.add(n['id'])
 def instance(self,parent,n):
  if parent not in self.ids or n['prototype'] not in self.ids:raise RuntimeError('reference missing')
  self.calls.append('instance');self.ids.add(n['id'])
 def light(self,n):self.calls.append(n['op']);self.ids.add(n['id'])
 def camera(self,n):self.calls.append(n['op']);self.ids.add(n['id'])
 def track(self,t):self.calls.append(('track',[(k['frame'],k['value']) for k in t['keys']],t['interpolation']))
 def shot(self,s):self.calls.append(('shot',s['camera'],s['start_tick'],s['end_tick']))
 def finish(self,p):self.calls.append('finish')
def png(uniform=False):
 def chunk(t,b):return struct.pack('>I',len(b))+t+b+struct.pack('>I',zlib.crc32(t+b))
 row=b'\0'+(b'\0\0\0'*320 if uniform else bytes(range(240))*4)
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',320,200,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(row*200))+chunk(b'IEND',b'')
def glb(mutation=None):
 j={'asset':{'version':'2.0'},'buffers':[{'byteLength':36}],'bufferViews':[{'buffer':0,'byteLength':36}],'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3'}],'nodes':[{'mesh':0}],'meshes':[{'primitives':[{'attributes':{'POSITION':0}}]}]}
 if mutation:mutation(j)
 d=json.dumps(j).encode();d+=b' '*(-len(d)%4);return struct.pack('<4sIIII',b'glTF',2,28+len(d)+36,len(d),0x4e4f534a)+d+struct.pack('<II',36,0x004e4942)+b'\0'*36
class Tests(unittest.TestCase):
 def test_mock_mapping(self):
  b=MockBackend();p=apply_scene(F.read_bytes(),b);self.assertEqual(b.calls.count('instance'),9);self.assertIn(('track',[(1,[0,0,3]),(8,[0,0,3.2])],'LINEAR'),b.calls);self.assertIn(('shot','camera_a',0,8),b.calls);self.assertEqual(b.calls[0],'begin');self.assertEqual(b.calls[-1],'finish');self.assertFalse(p['execution_authorized'])
 def test_validation_before_handler(self):
  b=MockBackend();s=json.loads(F.read_bytes());s['nodes'][0]['script']='bad'
  with self.assertRaises(ValueError):apply_scene(json.dumps(s).encode(),b)
  self.assertEqual(b.calls,[])
 def test_png(self):
  self.assertEqual(png_check(png())['width'],320)
  for b in [png(True),png()[:-1],b'bad',png()[:50]+b'X'+png()[51:]]:
   with self.subTest(size=len(b)),self.assertRaises(ValueError):png_check(b)
 def test_glb(self):
  self.assertEqual(glb_check(glb())['meshes'],1)
  for f in [lambda j:j['buffers'][0].update(uri='https://x'),lambda j:j['accessors'][0].update(count=99999),lambda j:j['nodes'][0].update(mesh=2),lambda j:j['bufferViews'][0].update(byteLength=100),lambda j:j['meshes'][0]['primitives'][0]['attributes'].update(POSITION=9)]:
   with self.subTest(f=f),self.assertRaises(ValueError):glb_check(glb(f))
 def test_glb_rejects_cyclic_topology_and_wrong_position_type(self):
  for mutation in [lambda j:j['nodes'][0].update(children=[0]),lambda j:j['accessors'][0].update(type='SCALAR'),lambda j:j['meshes'][0]['primitives'][0].update(mode=1)]:
   with self.subTest(mutation=mutation),self.assertRaises(ValueError):glb_check(glb(mutation))
 def test_no_native_claim(self):
  # Artificial format fixtures only: never written to the milestone as render artifacts.
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'scene.blend').write_bytes(b'BLENDER-v999');(p/'scene.glb').write_bytes(glb());(p/'preview.png').write_bytes(png())
   self.assertFalse(inspect_artifacts(p)['native_render_verified']);(p/'preview.png').unlink()
   with self.assertRaises(ValueError):inspect_artifacts(p)
   (p/'preview.png').symlink_to(p/'scene.glb')
   with self.assertRaises(OSError):inspect_artifacts(p)
 def test_v1(self):
  v1=F.parents[3]/'examples'/'approved_demo.json';j=load_job(v1);self.assertEqual(j['schema'],'musitu.blender.job.v1');self.assertEqual(inspect_contract(v1.read_bytes())['route'],'existing-v1-only');self.assertFalse(inspect_contract(v1.read_bytes())['execution_authorized'])
