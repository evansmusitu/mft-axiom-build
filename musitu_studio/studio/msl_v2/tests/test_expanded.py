import unittest,json,copy,tempfile,hashlib,sys,subprocess
from pathlib import Path
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.proposal import review_proposal
from musitu_studio.studio.msl_v2.execute_v2 import apply_scene
from musitu_studio.studio.msl_v2.registry import SCHEMA
from musitu_studio.studio.enterprise_worker import validate_request
from test_execution_and_artifacts import MockBackend
F=Path(__file__).parents[1]/'fixtures'/'orbit_reveal.json'
class Expanded(unittest.TestCase):
 def setUp(self):self.s=json.loads(F.read_bytes())
 def compile(self):return compile_scene(json.dumps(self.s).encode())
 def test_more_native_mapping(self):
  tower=self.s['nodes'][1]
  for op in ('cylinder.v1','sphere.v1','plane.v1'):
   self.s['nodes'].append({**tower,'id':op.split('.')[0],'op':op,'dimensions_m':[1,2] if op=='plane.v1' else [1,2,3]})
  self.s['lights'].append({'id':'fill','op':'point.v1','location_m':[0,0,4],'power_w':20,'color':[1,1,1]})
  self.s['cameras'].append({'id':'camera_b','op':'ortho.v1','location_m':[3,4,5],'target_m':[0,0,1],'ortho_scale_m':8})
  self.s['shots'][0]['end_tick']=4;self.s['shots'].append({'id':'cut','camera':'camera_b','start_tick':4,'end_tick':8})
  self.s['tracks'].append({'target':'sphere','property':'scale','interpolation':'STEP','keys':[{'tick':0,'value':[1,1,1]},{'tick':7,'value':[2,2,2]}]})
  b=MockBackend();p=apply_scene(json.dumps(self.s).encode(),b);self.assertEqual(p['estimate']['instances'],14)
  for op in ('cylinder.v1','sphere.v1','plane.v1','point.v1','ortho.v1'):self.assertIn(op,b.calls)
  self.assertIn(('shot','camera_b',4,8),b.calls)
 def test_depth_and_grid_world_caps(self):
  root=self.s['nodes'][0];prev='root'
  for i in range(16):
   g={**root,'id':f'g{i:02}','parent':prev};prev=g['id'];self.s['nodes'].append(g)
  with self.assertRaises(ValueError):self.compile()
  self.s=json.loads(F.read_bytes());self.s['nodes'][2].update(count_x=100,count_y=1,spacing_m=[100,1],scale=[10,10,10])
  with self.assertRaises(ValueError):self.compile()
 def test_derived_collision(self):
  i=self.compile()['operations'];name=next(n for n in i if n['op']=='grid_instances.v1')['instances'][0]['id'];self.s['lights'][0]['id']=name
  with self.assertRaises(ValueError):self.compile()
 def test_mix_proposal(self):
  d={'schema':'musitu.studio.scene-proposal.v2','base_revision_digest':'a'*64,'scene':self.s};kw={'expected_base_revision':'a'*64,'expected_scene_id':'orbit_reveal'}
  def go():return review_proposal(json.dumps(d).encode(),**kw)
  r=go();self.assertTrue(r['approval_required']);self.assertFalse(r['execution_authorized']);self.assertEqual(r['plan_sha256'],self.compile()['plan_sha256'])
  d['base_revision_digest']='b'*64
  with self.assertRaises(ValueError):go()
  d['base_revision_digest']='a'*64;d['scene']['device']='GPU'
  with self.assertRaises(ValueError):go()
 def test_v1_worker_validation(self):
  v1=F.parents[3]/'examples'/'approved_demo.json'
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);exe=p/'unexecuted-placeholder';exe.write_bytes(b'not Blender; never run');exe.chmod(0o700)
   h=hashlib.sha256(v1.read_bytes()).hexdigest();self.assertEqual(validate_request(v1,h,p,exe)['schema'],'musitu.blender.job.v1')
   with self.assertRaises(ValueError):validate_request(v1,'0'*64,p,exe)
   with self.assertRaises(ValueError):validate_request(F,hashlib.sha256(F.read_bytes()).hexdigest(),p,exe)
 def test_schema_runtime_parity(self):
  import jsonschema
  j=json.loads((F.parents[1]/'scene.schema.json').read_bytes());self.assertEqual(j,SCHEMA)
  self.s['fps']['num']=24.0;jsonschema.validate(self.s,j);self.compile()
  self.s['scene_id']='invalid\n';self.assertFalse(jsonschema.Draft202012Validator(j).is_valid(self.s))
  with self.assertRaises(ValueError):self.compile()
 def test_optimized_mode_still_rejects(self):
  r=subprocess.run([sys.executable,'-B','-O','-c',"from musitu_studio.studio.msl_v2.verify_v2 import png_check; png_check(b'bad')"],capture_output=True,text=True);self.assertNotEqual(r.returncode,0);self.assertIn('ValueError: PNG signature',r.stderr)
