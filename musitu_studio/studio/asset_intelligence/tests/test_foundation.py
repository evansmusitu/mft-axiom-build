import hashlib, json, tempfile, unittest
from pathlib import Path
from musitu_studio.studio.asset_intelligence.registry import Registry
from musitu_studio.studio.msl_v2.normalize import canonical

class RegistryTests(unittest.TestCase):
    def test_synthetic_material_registration(self):
        with tempfile.TemporaryDirectory() as t:
            r=Registry(Path(t)/'registry.db','tenant_a')
            payload=canonical({'base_color':[0.1,0.2,0.3],'metallic':0.8,'roughness':0.2,'emission_color':[0,0,0],'emission_strength':0})
            record=r.add('material',payload,source='synthetic fixture',license_id='LicenseRef-MUSITU-Synthetic-Test',license_evidence=b'fixture only',tags=['metal'],dependencies=[],synthetic=True)
            self.assertIsNotNone(record)
            self.assertEqual(record['content_sha256'],hashlib.sha256(payload).hexdigest())
            self.assertEqual(record['status'],'OFFLINE_FIXTURE_ONLY')
            self.assertEqual(r.resolve(record['asset_id']),payload)
            r.close()

from musitu_studio.studio.asset_intelligence.production import compile_request
from musitu_studio.studio.asset_intelligence.worlds import commit,read
from musitu_studio.studio.asset_intelligence.registry import LICENSE,sha
from musitu_studio.studio.msl_v2.compile_plan import compile_scene
BASE=Path(__file__).parents[2]/'msl_v2'/'fixtures'/'orbit_reveal.json'
class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'r.db';self.r=Registry(self.path,'tenant_a');self.other=Registry(self.path,'tenant_b');self.base=BASE.read_bytes()
        self.mat=self.add('material',{'base_color':[.1,.2,.3],'metallic':.8,'roughness':.2,'emission_color':[0,0,0],'emission_strength':0},tags=['metal','architecture'])
        self.glow=self.add('material',{'base_color':[.1,.5,.6],'metallic':0,'roughness':.3,'emission_color':[0,.7,.8],'emission_strength':2},tags=['glow'])
        self.gen=self.add('generator',{'op':'city_rows.v1','version':'1.0.0'})
    def tearDown(self):self.other.close();self.r.close();self.temp.cleanup()
    def add(self,kind,data,**kw):
        args=dict(source='synthetic fixture',license_id=LICENSE,license_evidence=b'fixture only',tags=[],dependencies=[],synthetic=True);args.update(kw)
        return self.r.add(kind,canonical(data),**args)['asset_id']
    def request(self,**kw):
        d=dict(schema='musitu.studio.asset-proposal.v1',base_revision_digest=sha(self.base),generator_asset=self.gen,instance_id='district_one',material_assets=[self.mat,self.glow],rows=3,columns=4,spacing_m=8,seed=2099,lod='detail',origin_m=[20,0,0]);d.update(kw);return canonical(d)
    def compile(self,**kw):return compile_request(self.r,self.request(**kw),base_scene=self.base,expected_base_revision=sha(self.base))
    def test_compiles_native_grammar_and_repeats(self):
        a=self.compile();b=self.compile();self.assertEqual(a,b);self.assertFalse(a['execution_authorized']);self.assertEqual(compile_scene(a['scene_bytes']),a['plan']);self.assertEqual(a['plan']['plan_sha256'],a['msl_review']['plan_sha256']);self.assertEqual(a['plan']['estimate']['instances'],47)
    def test_lod_reduces_work(self):self.assertLess(self.compile(lod='proxy')['plan']['estimate']['instances'],self.compile()['plan']['estimate']['instances'])
    def test_seed_changes_geometry_not_identity(self):
        a=self.compile()['plan'];b=self.compile(seed=2100)['plan'];self.assertNotEqual(a['plan_sha256'],b['plan_sha256']);self.assertEqual({x['id'] for x in a['operations']},{x['id'] for x in b['operations']})
    def test_woodland_and_terrain(self):
        for op in ['woodland_rows.v1','terraced_landscape.v1']:
            with self.subTest(op=op):
                g=self.add('generator',{'op':op,'version':'1.0.0'});self.assertEqual(self.compile(generator_asset=g)['plan']['estimate']['instances'],35)
    def test_quarantined_blend_not_resolved(self):
        key=self.r.add('model',b'BLENDER malicious opaque fixture',source='external',license_id='CC0-1.0',license_evidence=b'claim only',tags=['metal'],dependencies=[],synthetic=False)['asset_id']
        self.assertEqual(self.r.get(key)['status'],'QUARANTINED');self.assertFalse(self.r.get(key)['commercial_approved']);self.assertRaises(ValueError,self.r.resolve,key);self.assertEqual(self.r.discover('model',['metal']),[])
    def test_cross_tenant_deny(self):
        self.assertRaises(ValueError,self.other.resolve,self.mat);self.assertEqual(self.other.discover('material',['metal']),[]);self.assertRaises(ValueError,compile_request,self.other,self.request(),base_scene=self.base,expected_base_revision=sha(self.base))
    def test_dedup_and_persistence(self):
        self.assertEqual(self.mat,self.add('material',{'base_color':[.1,.2,.3],'metallic':.8,'roughness':.2,'emission_color':[0,0,0],'emission_strength':0},tags=['architecture','metal']));self.r.close();self.r=Registry(self.path,'tenant_a');self.assertEqual(self.r.get(self.mat)['asset_id'],self.mat);self.assertEqual(self.r.discover('material',['metal'])[0]['asset_id'],self.mat)
    def test_license_and_unknown_op(self):
        self.assertRaises(ValueError,self.add,'generator',{'op':'exec','version':'1.0.0'});self.assertRaises(ValueError,self.add,'generator',{'op':'city_rows.v1','version':'1.0.0'},license_id='CC0-1.0');self.assertRaises(ValueError,self.add,'generator',{'op':'city_rows.v1','version':'1.0.0'},license_evidence=b'')
    def test_missing_foreign_dependency(self):
        self.assertRaises(ValueError,self.add,'generator',{'op':'city_rows.v1','version':'1.0.0'},dependencies=['0'*64])
        dep=self.add('generator',{'op':'city_rows.v1','version':'1.0.0'},dependencies=[self.mat]);self.assertTrue(self.r.resolve(dep))
    def test_malicious_payload_fields(self):
        self.assertRaises(ValueError,self.add,'generator',{'op':'city_rows.v1','version':'1.0.0','python':'exec()'});self.assertRaises(ValueError,self.compile,python='x');self.assertRaises(ValueError,self.compile,provider='paid')
    def test_bounds_and_stale(self):
        for kw in [dict(rows=7),dict(rows=True),dict(columns=9),dict(rows=6,columns=8),dict(spacing_m=100000),dict(seed=-1),dict(base_revision_digest='0'*64),dict(lod='ultra')]:
            with self.subTest(kw=kw):self.assertRaises(ValueError,self.compile,**kw)
    def test_duplicate_keys_and_oversize(self):
        for raw in [b'{"schema":1,"schema":2}',b' '*65537,b'{"n":NaN}']:
            self.assertRaises(ValueError,compile_request,self.r,raw,base_scene=self.base,expected_base_revision=sha(self.base))
    def test_tamper_detected(self):
        rec=self.r.get(self.mat);self.r._db.execute('UPDATE aip_blob SET bytes=? WHERE tenant=? AND digest=?',(b'bad','tenant_a',rec['content_sha256']));self.assertRaises(ValueError,self.r.resolve,self.mat)
    def test_world_history_stale_and_tenant(self):
        a=commit(self.r,'world',self.base,expected_head=None);b=commit(self.r,'world',self.compile()['scene_bytes'],expected_head=a['revision_id']);self.assertEqual(read(self.r,b['revision_id'])['parent'],a['revision_id']);self.assertEqual(read(self.r,a['revision_id']),a);self.assertRaises(ValueError,commit,self.r,'world',self.base,expected_head=a['revision_id']);self.assertRaises(ValueError,read,self.other,b['revision_id'])
    def test_revision_identity(self):
        a=commit(self.r,'world',self.base,expected_head=None);base=json.loads(self.base);base['scene_id']='other_world';self.assertRaises(ValueError,commit,self.r,'world',canonical(base),expected_head=a['revision_id'])
    def test_commit_proposal_records_provenance(self):
        from musitu_studio.studio.asset_intelligence.worlds import commit_proposal
        a=commit(self.r,'world',self.base,expected_head=None)
        b=commit_proposal(self.r,'world',self.request(),expected_head=a['revision_id'])
        self.assertEqual(b['asset_ids'],[self.gen,self.mat,self.glow]);self.assertEqual(b['request_sha256'],sha(self.request()));self.assertEqual(read(self.r,b['revision_id']),b)
        self.assertRaises(ValueError,commit_proposal,self.r,'world',self.request(),expected_head=a['revision_id'])
    def test_placement_and_collision(self):
        a=self.compile();b=self.compile(origin_m=[30,0,0]);self.assertNotEqual(a['plan']['plan_sha256'],b['plan']['plan_sha256']);self.assertEqual({x['id'] for x in a['plan']['operations']},{x['id'] for x in b['plan']['operations']});self.assertRaises(ValueError,self.compile,origin_m=[1001,0,0]);self.assertRaises(ValueError,self.compile,origin_m=[True,0,0])
        self.assertRaises(ValueError,compile_request,self.r,self.request(base_revision_digest=sha(a['scene_bytes'])),base_scene=a['scene_bytes'],expected_base_revision=sha(a['scene_bytes']))
    def test_external_zip_is_opaque(self):
        import io,zipfile
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w',compression=zipfile.ZIP_DEFLATED) as z:z.writestr('../../escape.py',b'x'*1000000)
        a=self.r.add('model',b.getvalue(),source='untrusted zip',license_id='CC0-1.0',license_evidence=b'claim',tags=[],dependencies=[])
        self.assertEqual(a['status'],'QUARANTINED');self.assertRaises(ValueError,self.r.resolve,a['asset_id']);self.assertFalse((Path(self.temp.name)/'escape.py').exists())
    def test_dependency_depth_rejected(self):
        prior=self.mat
        for i in range(17):prior=self.add('generator',{'op':'city_rows.v1','version':'1.0.0'},dependencies=[prior],tags=['x'+str(i)])
        self.assertRaises(ValueError,self.r.resolve,prior)
