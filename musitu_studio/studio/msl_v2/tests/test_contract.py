import copy,json,unittest,hashlib
from pathlib import Path
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
from musitu_studio.studio.msl_v2.parse import parse_scene
F=Path(__file__).parents[1]/'fixtures'/'orbit_reveal.json'
class Contract(unittest.TestCase):
 def setUp(self):self.s=json.loads(F.read_bytes())
 def compile(self):return compile_scene(json.dumps(self.s).encode())
 def test_fixture(self):
  p=self.compile();self.assertEqual(p['estimate']['instances'],11);self.assertEqual(p['estimate']['triangles'],888);self.assertEqual(p['tracks'][0]['keys'][1]['frame'],8);self.assertEqual(len(p['plan_sha256']),64)
 def test_reorder(self):
  p=self.compile();self.s['nodes'].reverse();self.s['materials'].reverse();self.assertEqual(p['plan_sha256'],self.compile()['plan_sha256'])
 def test_canonical_quaternion(self):
  p=self.compile();self.s['nodes'][0]['rotation_xyzw']=[0,0,0,-2];self.assertEqual(p['plan_sha256'],self.compile()['plan_sha256'])
 def test_reject(self):
  mutations=[lambda s:s.update(device='GPU'),lambda s:s['nodes'][0].update(parent='tower'),lambda s:s['nodes'][1].update(material='root'),lambda s:s['nodes'][2].update(count_x=128,count_y=128),lambda s:s['nodes'][2].update(prototype='district'),lambda s:s['nodes'][1].update(id='alloy'),lambda s:s['nodes'][0].update(rotation_xyzw=[0,0,0,0]),lambda s:s['tracks'][0]['keys'][1].update(tick=8),lambda s:s['shots'][0].update(start_tick=1),lambda s:s['output_requests'].append('preview_mp4'),lambda s:s['nodes'][0].update(op='exec'),lambda s:s['nodes'][1].update(material='https://evil'),lambda s:s['nodes'][0].update(scale=[1,1,0]),lambda s:s['fps'].update(num=True),lambda s:s['cameras'][0].update(target_m=s['cameras'][0]['location_m']),lambda s:s['nodes'][2].update(count_x=0),lambda s:s['tracks'].append(copy.deepcopy(s['tracks'][0]))]
  for mutate in mutations:
   with self.subTest(mutate=mutate):
    self.s=json.loads(F.read_bytes());mutate(self.s)
    with self.assertRaises(ValueError):self.compile()
 def test_parser(self):
  for data in [b'{"a":1,"a":2}',b'{"a":NaN}',b'{"a":1e999}',b'{"a":123456789012345678901}',b'\xef\xbb\xbf{}',b'['*17+b'0'+b']'*17,b' '*65537,b'\xff',b'{"a":"\\ud800"}']:
   with self.subTest(data=data[:20]),self.assertRaises(ValueError):parse_scene(data)
 def test_schema_parity(self):
  import jsonschema
  schema=json.loads((F.parents[1]/'scene.schema.json').read_bytes());jsonschema.Draft202012Validator.check_schema(schema);jsonschema.validate(self.s,schema)
  self.s['nodes'][0]['python']='bad';self.assertFalse(jsonschema.Draft202012Validator(schema).is_valid(self.s))
