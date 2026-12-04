import json, struct, tempfile, unittest, hashlib, sqlite3
from contextlib import closing
from pathlib import Path
from musitu_studio.studio.msl_v21.assets import sanitize_glb

def glb(change=None, positions=(0,0,0,1,0,0,0,1,0), indices=(0,1,2)):
    data=struct.pack('<9f3H',*positions,*indices)+b'\0\0'
    j={'asset':{'version':'2.0'},'scene':0,'scenes':[{'nodes':[0]}],'nodes':[{'mesh':0}], 'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1}]}], 'buffers':[{'byteLength':42}], 'bufferViews':[{'buffer':0,'byteLength':36},{'buffer':0,'byteOffset':36,'byteLength':6}], 'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3','min':[0,0,0],'max':[1,1,0]},{'bufferView':1,'componentType':5123,'count':3,'type':'SCALAR'}]}
    if change: change(j)
    a=json.dumps(j,separators=(',',':')).encode();a+=b' '*(-len(a)%4)
    return struct.pack('<4sII',b'glTF',2,28+len(a)+len(data))+struct.pack('<II',len(a),0x4e4f534a)+a+struct.pack('<II',len(data),0x004e4942)+data

class AssetTests(unittest.TestCase):
    def test_actual_vertices_and_indices(self):
        result=sanitize_glb(glb())
        self.assertIsNotNone(result)
        self.assertEqual(result['triangles'],1)
        self.assertEqual(result['indices'],[0,1,2])
        self.assertEqual(result['positions'],[[0,0,0],[1,0,0],[0,1,0]])
    def test_invalid_inputs(self):
        for raw in [glb(indices=(0,1,3)),glb(positions=(float('nan'),0,0,1,0,0,0,1,0)),glb(lambda j:j['buffers'][0].update(uri='https://example.org/x')),glb(lambda j:j.update(images=[{}])),glb(lambda j:j['nodes'][0].update(translation=[1,0,0])),glb(lambda j:j['accessors'][0].update(count=100000000)),glb(lambda j:j['accessors'][0].pop('min')),glb(lambda j:j['accessors'][0].update(max=[5,5,5])),b'PK\x03\x04',glb(indices=(0,0,2)),glb(lambda j:j['accessors'][0].update(max=[2,0,0]),positions=(0,0,0,1,0,0,2,0,0))]:
            with self.subTest(raw=raw[:20]),self.assertRaises(ValueError):sanitize_glb(raw)

from musitu_studio.studio.msl_v21.store import OfflineStore
from musitu_studio.studio.msl_v2.normalize import canonical
FIXTURE=Path(__file__).resolve().parents[2]/'msl_v2/fixtures/orbit_reveal.json'
LICENSE=b'Synthetic fixture; no external asset or rights claim.'
META={'asset_id':'triangle','source_url':'urn:musitu:synthetic:triangle','author':'Synthetic test fixture','downloaded_at':'2026-12-04T00:00:00Z','license_id':'LicenseRef-Synthetic-Test','license_sha256':hashlib.sha256(LICENSE).hexdigest(),'rights':'offline-mesh-inspection-only'}

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db=sqlite3.connect(Path(self.tmp.name)/'private.sqlite'); self.addCleanup(self.db.close)
        self.store=OfflineStore(self.db)
    def ingest(self, tenant='studio-a', raw=None, meta=None, license_bytes=LICENSE, curator=True):
        return self.store.ingest(tenant=tenant, curator_authorized=curator, metadata=META if meta is None else meta, raw=glb() if raw is None else raw, license_bytes=license_bytes)
    def envelope(self, receipt):
        s=json.loads(FIXTURE.read_bytes());return {'schema':'musitu.studio.asset-scene.v2.1','scene':s,'assets':[{'anchor':'root','asset_id':'triangle','content_sha256':receipt['content_sha256'],'receipt_sha256':receipt['receipt_sha256']}]}
    def test_verified_ingest_and_cross_tenant_isolation(self):
        receipt=self.ingest()
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt['triangles'],1)
        self.assertFalse(receipt['execution_authorized'])
        self.assertEqual(self.ingest(),receipt)
        self.assertEqual(self.store.resolve(tenant='studio-a',asset_id='triangle',content_sha256=receipt['content_sha256'],receipt_sha256=receipt['receipt_sha256'])['indices'],[0,1,2])
        with self.assertRaises(ValueError): self.store.resolve(tenant='studio-b',asset_id='triangle',content_sha256=receipt['content_sha256'],receipt_sha256=receipt['receipt_sha256'])
    def test_rights_and_immutability(self):
        for kwargs in [{'curator':False},{'license_bytes':b'bad'},{'meta':{**META,'source_url':'https://user:secret@example.org/foo'}},{'meta':{**META,'rights':'commercial-render'}},{'meta':{**META,'license_id':'unknown'}}]:
            with self.subTest(kwargs=list(kwargs)), self.assertRaises(ValueError):self.ingest(**kwargs)
        self.ingest()
        with self.assertRaises(ValueError): self.ingest(raw=glb(indices=(0,2,1)))
    def test_revision_cas_persistence_and_revocation(self):
        r=self.ingest(); doc=self.envelope(r)
        a=self.store.commit(tenant='studio-a', editor_authorized=True, raw=canonical(doc), expected_head=None)
        self.assertEqual(a['plan']['estimate']['triangles'],889)
        self.assertFalse(a['plan']['execution_authorized'])
        self.assertEqual(a['plan']['estimate']['instances'],12)
        changed=json.loads(canonical(doc)); changed['scene']['materials'][0]['roughness']=.4
        b=self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(changed),expected_head=a['revision_sha256'])
        self.assertEqual(b['parent_revision'],a['revision_sha256'])
        self.assertNotEqual(a['revision_sha256'],b['revision_sha256'])
        with self.assertRaises(ValueError):self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=a['revision_sha256'])
        with closing(sqlite3.connect(Path(self.tmp.name)/'private.sqlite')) as second:
            s=OfflineStore(second)
            self.assertEqual(s.head(tenant='studio-a',scene_id='orbit_reveal'),b['revision_sha256'])
            self.assertEqual(s.read_revision(tenant='studio-a',revision_sha256=a['revision_sha256']),a)
            with self.assertRaises(ValueError):s.read_revision(tenant='studio-b',revision_sha256=a['revision_sha256'])
        self.store.revoke(tenant='studio-a',curator_authorized=True,asset_id='triangle')
        with self.assertRaises(ValueError):self.store.resolve(tenant='studio-a',asset_id='triangle',content_sha256=r['content_sha256'],receipt_sha256=r['receipt_sha256'])
        self.assertEqual(self.store.read_revision(tenant='studio-a',revision_sha256=a['revision_sha256']),a)
        with self.assertRaises(ValueError):self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=b['revision_sha256'])
        self.assertEqual(self.store.head(tenant='studio-a',scene_id='orbit_reveal'),b['revision_sha256'])
    def test_tampered_storage_and_invalid_anchor(self):
        r=self.ingest();doc=self.envelope(r);doc['assets'][0]['anchor']='tower'
        with self.assertRaises(ValueError):self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=None)
        self.assertIsNone(self.store.head(tenant='studio-a',scene_id='orbit_reveal'))
        self.db.execute('UPDATE assets SET raw=?',(b'invalid',));self.db.commit()
        with self.assertRaises(ValueError):self.store.resolve(tenant='studio-a',asset_id='triangle',content_sha256=r['content_sha256'],receipt_sha256=r['receipt_sha256'])
    def test_concurrent_writers_and_atomic_rollback(self):
        from concurrent.futures import ThreadPoolExecutor
        r=self.ingest();doc=self.envelope(r);raw=canonical(doc)
        a=self.store.commit(tenant='studio-a',editor_authorized=True,raw=raw,expected_head=None)
        path=Path(self.tmp.name)/'private.sqlite'
        def writer(roughness):
            with closing(sqlite3.connect(path,timeout=10)) as conn:
                s=OfflineStore(conn); d=json.loads(raw);d['scene']['materials'][0]['roughness']=roughness
                try:return s.commit(tenant='studio-a',editor_authorized=True,raw=canonical(d),expected_head=a['revision_sha256'])['revision_sha256']
                except ValueError as e:
                    if str(e)!='stale scene revision':raise
                    return None
        with ThreadPoolExecutor(2) as pool: results=list(pool.map(writer,[.2,.5]))
        self.assertEqual(sum(x is not None for x in results),1)
        head=self.store.head(tenant='studio-a',scene_id='orbit_reveal');self.assertIn(head,results)
        self.db.execute("CREATE TRIGGER deny_head BEFORE UPDATE ON heads BEGIN SELECT RAISE(ABORT,'injected head failure'); END")
        self.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):self.store.commit(tenant='studio-a',editor_authorized=True,raw=raw,expected_head=head)
        self.assertEqual(self.store.head(tenant='studio-a',scene_id='orbit_reveal'),head)
        self.assertEqual(self.db.execute('SELECT count(*) FROM revisions').fetchone()[0],2)
    def test_asset_amplification_and_unauthorized_edit(self):
        r=self.ingest();doc=self.envelope(r)
        with self.assertRaises(ValueError):self.store.commit(tenant='studio-a',editor_authorized=False,raw=canonical(doc),expected_head=None)
        grid=next(n for n in doc['scene']['nodes'] if n['id']=='district');grid.update(count_x=14,count_y=9)
        # Base has 128 evaluated meshes; adding one asset exceeds the shared cap.
        with self.assertRaisesRegex(ValueError,'combined asset geometry budget'):self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=None)
        self.assertIsNone(self.store.head(tenant='studio-a',scene_id='orbit_reveal'))
    def test_revision_tamper_rejected(self):
        r=self.ingest();a=self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(self.envelope(r)),expected_head=None)
        a['execution_authorized']=True
        self.db.execute('UPDATE revisions SET body=?',(canonical(a),));self.db.commit()
        with self.assertRaises(ValueError):self.store.read_revision(tenant='studio-a',revision_sha256=a['revision_sha256'])
    def test_mix_review_does_not_commit_and_rejects_stale(self):
        r=self.ingest();doc=self.envelope(r);a=self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=None)
        changed=json.loads(canonical(doc));changed['scene']['materials'][0]['metallic']=.2
        prop={'schema':'musitu.studio.asset-scene-proposal.v2.1','base_revision_digest':a['revision_sha256'],'document':changed}
        args=dict(tenant='studio-a',editor_authorized=True,expected_head=a['revision_sha256'],scene_id='orbit_reveal',raw=canonical(prop))
        review=self.store.review_proposal(**args);self.assertTrue(review['approval_required']);self.assertFalse(review['execution_authorized'])
        self.assertEqual(self.store.head(tenant='studio-a',scene_id='orbit_reveal'),a['revision_sha256'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM revisions').fetchone()[0],1)
        b=self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(changed),expected_head=a['revision_sha256'])
        self.assertEqual(review['plan_sha256'],b['plan']['plan_sha256'])
        with self.assertRaises(ValueError): self.store.review_proposal(**args)
    def test_formal_schema_positive_and_closed_envelope(self):
        import jsonschema
        schema=json.loads((Path(__file__).resolve().parents[1]/'scene.schema.json').read_bytes())
        jsonschema.Draft202012Validator.check_schema(schema)
        doc=self.envelope(self.ingest());jsonschema.validate(doc,schema)
        doc['assets'][0]['url']='https://example.org/asset.glb'
        with self.assertRaises(jsonschema.ValidationError):jsonschema.validate(doc,schema)
        with self.assertRaises(ValueError):self.store.commit(tenant='studio-a',editor_authorized=True,raw=canonical(doc),expected_head=None)
