"""Private offline revision/asset repository; not a remote service or auth boundary.
Caller must authenticate tenant and role out of band; never use user/model fields
as trusted tenant/role values. A dedicated private SQLite connection is required.
"""
import contextlib
import datetime
import hashlib
import json
import math
import re
from urllib.parse import urlsplit
from .assets import sanitize_glb, require, shape, SANITIZER
from ..msl_v2.parse import parse_scene
from ..msl_v2.normalize import canonical, digest
from ..msl_v2.compile_plan import compile_scene

HEX = re.compile(r'[0-9a-f]{64}')
ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,47}')
RIGHT = 'offline-mesh-inspection-only'

def identifier(v):
    require(type(v) is str and ID.fullmatch(v), 'invalid identifier'); return v

def sha(v):
    require(type(v) is str and HEX.fullmatch(v), 'invalid digest'); return v

def hashbytes(b): return hashlib.sha256(b).hexdigest()

def approved(v): require(v is True, 'explicit trusted role required')

def metadata_check(m, license_bytes):
    shape(m, ('asset_id','source_url','author','downloaded_at','license_id','license_sha256','rights'))
    identifier(m['asset_id'])
    require(type(license_bytes) is bytes and 0<len(license_bytes)<=32768 and sha(m['license_sha256'])==hashbytes(license_bytes), 'license receipt mismatch')
    require(m['rights']==RIGHT and m['license_id'] in ('CC0-1.0','LicenseRef-Synthetic-Test'), 'rights profile')
    require(type(m['author']) is str and 0<len(m['author'])<=256 and m['author'].isprintable(), 'author required')
    require(type(m['downloaded_at']) is str and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z',m['downloaded_at']), 'timestamp required')
    datetime.datetime.fromisoformat(m['downloaded_at'])
    url=m['source_url'];require(type(url) is str and 0<len(url)<=512 and url.isascii() and all(33<=ord(c)<=126 for c in url), 'source provenance')
    if m['license_id']=='LicenseRef-Synthetic-Test':require(url=='urn:musitu:synthetic:'+m['asset_id'],'synthetic provenance')
    else:
        p=urlsplit(url);require(p.scheme=='https' and p.hostname and not (p.username or p.password or p.query or p.fragment or '\\' in url or '@' in p.netloc),'source URL without credentials/query')
    return dict(m)

def asset_receipt(tenant, m, raw, mesh):
    columns=list(zip(*mesh['positions']));radius=max(math.hypot(*p) for p in mesh['positions'])
    body={**m,'tenant':tenant,'schema':'musitu.studio.asset-receipt.v2.1','content_sha256':hashbytes(raw),'sanitized_sha256':digest(mesh),'sanitizer':SANITIZER,'format':'GLB-mesh-only','bytes':len(raw),'vertices':len(mesh['positions']),'triangles':mesh['triangles'],'radius_m':radius,'bounds_m':{'min':[min(c) for c in columns],'max':[max(c) for c in columns]},'dependencies':[],'execution_authorized':False}
    return {**body,'receipt_sha256':digest(body)}

class OfflineStore:
    def __init__(self, db):
        require(not db.in_transaction,'dedicated idle connection required'); self.db=db
        db.executescript('''
        CREATE TABLE IF NOT EXISTS assets(tenant TEXT, asset_id TEXT, raw BLOB NOT NULL, license BLOB NOT NULL, receipt BLOB NOT NULL, PRIMARY KEY(tenant,asset_id));
        CREATE TABLE IF NOT EXISTS revoked_assets(tenant TEXT, asset_id TEXT, PRIMARY KEY(tenant,asset_id));
        CREATE TABLE IF NOT EXISTS revisions(tenant TEXT, revision TEXT, scene_id TEXT NOT NULL, body BLOB NOT NULL, PRIMARY KEY(tenant,revision));
        CREATE TABLE IF NOT EXISTS heads(tenant TEXT, scene_id TEXT, revision TEXT NOT NULL, PRIMARY KEY(tenant,scene_id));
        ''')
    @contextlib.contextmanager
    def _transaction(self):
        require(not self.db.in_transaction,'nested transaction prohibited')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback();raise
    def ingest(self, *, tenant, curator_authorized, metadata, raw, license_bytes):
        identifier(tenant);approved(curator_authorized);m=metadata_check(metadata,license_bytes)
        mesh=sanitize_glb(raw)
        receipt=asset_receipt(tenant,m,raw,mesh)
        with self._transaction():
            require(not self._revoked(tenant,m['asset_id']),'asset revoked')
            row=self.db.execute('SELECT raw,license,receipt FROM assets WHERE tenant=? AND asset_id=?',(tenant,m['asset_id'])).fetchone()
            if row is not None:
                require(row==(raw,license_bytes,canonical(receipt)),'asset ID immutable')
            else:
                n,b=self.db.execute('SELECT count(*),coalesce(sum(length(raw)+length(license)),0) FROM assets WHERE tenant=?',(tenant,)).fetchone()
                require(n<64 and b+len(raw)+len(license_bytes)<=32*1024*1024,'tenant asset capacity')
                self.db.execute('INSERT INTO assets VALUES(?,?,?,?,?)',(tenant,m['asset_id'],raw,license_bytes,canonical(receipt)))
        return receipt
    def _revoked(self,tenant,asset_id):
        return self.db.execute('SELECT 1 FROM revoked_assets WHERE tenant=? AND asset_id=?',(tenant,asset_id)).fetchone() is not None
    def revoke(self, *, tenant, curator_authorized, asset_id):
        identifier(tenant);identifier(asset_id);approved(curator_authorized)
        with self._transaction():
            require(self.db.execute('SELECT 1 FROM assets WHERE tenant=? AND asset_id=?',(tenant,asset_id)).fetchone() is not None,'asset unavailable')
            self.db.execute('INSERT OR IGNORE INTO revoked_assets VALUES(?,?)',(tenant,asset_id))
    def _verified(self,tenant,asset_id,content_sha256,receipt_sha256):
        identifier(tenant);identifier(asset_id);sha(content_sha256);sha(receipt_sha256)
        require(not self._revoked(tenant,asset_id),'asset unavailable')
        row=self.db.execute('SELECT raw,license,receipt FROM assets WHERE tenant=? AND asset_id=?',(tenant,asset_id)).fetchone()
        require(row is not None,'asset unavailable')
        raw,lic,rb=row;receipt=parse_scene(rb)
        require(receipt.get('receipt_sha256')==receipt_sha256 and digest({k:v for k,v in receipt.items() if k!='receipt_sha256'})==receipt_sha256 and receipt.get('tenant')==tenant and receipt.get('asset_id')==asset_id and receipt.get('content_sha256')==content_sha256==hashbytes(raw),'asset digest mismatch')
        keys=('asset_id','source_url','author','downloaded_at','license_id','license_sha256','rights')
        require(all(k in receipt for k in keys),'receipt metadata missing')
        m=metadata_check({k:receipt[k] for k in keys},lic)
        mesh=sanitize_glb(raw)
        require(canonical(receipt)==canonical(asset_receipt(tenant,m,raw,mesh)),'sanitized asset mismatch')
        return receipt,mesh
    def resolve(self, *, tenant, asset_id, content_sha256, receipt_sha256):
        # Recheck rights/revocation and exact bytes inside a consistent local snapshot.
        with self._transaction():
            return self._verified(tenant,asset_id,content_sha256,receipt_sha256)[1]
    def head(self, *, tenant, scene_id):
        identifier(tenant);identifier(scene_id)
        row=self.db.execute('SELECT revision FROM heads WHERE tenant=? AND scene_id=?',(tenant,scene_id)).fetchone()
        return row[0] if row else None
    def read_revision(self, *, tenant, revision_sha256):
        identifier(tenant);sha(revision_sha256)
        row=self.db.execute('SELECT body,scene_id FROM revisions WHERE tenant=? AND revision=?',(tenant,revision_sha256)).fetchone()
        require(row is not None,'revision unavailable')
        record=json.loads(row[0]);require(record.get('revision_sha256')==revision_sha256 and record.get('tenant')==tenant and record.get('scene_id')==row[1] and digest({k:v for k,v in record.items() if k!='revision_sha256'})==revision_sha256,'revision digest mismatch')
        return record
    def _plan(self, tenant, doc):
        shape(doc,('schema','scene','assets'));require(doc['schema']=='musitu.studio.asset-scene.v2.1','scene envelope version')
        base=compile_scene(canonical(doc['scene'])); bindings=doc['assets'];require(type(bindings) is list and len(bindings)<=16,'asset placement count')
        bounds={};nodes={};seen=set();resolved=[];est=dict(base['estimate']);vertices=0;asset_meshes=set()
        for n in base['operations']:
            nodes[n['id']]=n;ps,pt=bounds.get(n['parent'],(1,0));bounds[n['id']]=(ps*max(n['scale']),pt+ps*math.hypot(*n['translation_m']))
        for binding in bindings:
            shape(binding,('anchor','asset_id','content_sha256','receipt_sha256'));anchor=identifier(binding['anchor'])
            require(anchor not in seen and anchor in nodes and nodes[anchor]['op']=='group.v1','asset anchor must be unique group');seen.add(anchor)
            receipt,mesh=self._verified(tenant,binding['asset_id'],binding['content_sha256'],binding['receipt_sha256'])
            scale,dist=bounds[anchor];require(dist+scale*receipt['radius_m']<=10000,'asset world extent')
            vertices+=receipt['vertices'];est['instances']+=1;est['triangles']+=mesh['triangles'];asset_meshes.add(receipt['sanitized_sha256'])
            require(vertices<=100000 and est['instances']<=128 and est['triangles']<=100000,'combined asset geometry budget')
            resolved.append({**binding,'sanitized_sha256':receipt['sanitized_sha256'],'vertices':receipt['vertices'],'triangles':receipt['triangles']})
        est['unique_meshes']+=len(asset_meshes);est['asset_vertices']=vertices
        result={'schema':'musitu.studio.asset-plan.v2.1','base_plan_sha256':base['plan_sha256'],'base_plan':base,'bindings':sorted(resolved,key=lambda x:x['anchor']),'estimate':est,'profile':'offline-asset-contract-only','execution_authorized':False}
        return {**result,'plan_sha256':digest(result)}
    def commit(self, *, tenant, editor_authorized, raw, expected_head):
        identifier(tenant);approved(editor_authorized)
        if expected_head is not None:sha(expected_head)
        doc=parse_scene(raw)
        with self._transaction():
            plan=self._plan(tenant,doc);scene_id=plan['base_plan']['scene_id']
            require(self.head(tenant=tenant,scene_id=scene_id)==expected_head,'stale scene revision')
            if expected_head is not None:
                old=self.read_revision(tenant=tenant,revision_sha256=expected_head);require(old['scene_id']==scene_id,'parent scene mismatch')
            n=self.db.execute('SELECT count(*) FROM revisions WHERE tenant=?',(tenant,)).fetchone()[0];require(n<256,'tenant revision capacity')
            body={'schema':'musitu.studio.revision.v2.1','tenant':tenant,'scene_id':scene_id,'parent_revision':expected_head,'document':doc,'plan':plan,'execution_authorized':False}
            revision={**body,'revision_sha256':digest(body)}
            encoded=canonical(revision);require(len(encoded)<=2*1024*1024,'revision byte cap')
            self.db.execute('INSERT INTO revisions VALUES(?,?,?,?)',(tenant,revision['revision_sha256'],scene_id,encoded))
            self.db.execute('INSERT INTO heads VALUES(?,?,?) ON CONFLICT(tenant,scene_id) DO UPDATE SET revision=excluded.revision',(tenant,scene_id,revision['revision_sha256']))
        return revision
    def review_proposal(self, *, tenant, editor_authorized, expected_head, scene_id, raw):
        """MIX-compatible draft review; no provider call, writes or execution approval."""
        identifier(tenant);identifier(scene_id);approved(editor_authorized);sha(expected_head)
        proposal=parse_scene(raw);shape(proposal,('schema','base_revision_digest','document'))
        require(proposal['schema']=='musitu.studio.asset-scene-proposal.v2.1' and proposal['base_revision_digest']==expected_head,'proposal version/base mismatch')
        with self._transaction():
            require(self.head(tenant=tenant,scene_id=scene_id)==expected_head,'stale scene revision')
            old=self.read_revision(tenant=tenant,revision_sha256=expected_head);require(old['scene_id']==scene_id,'parent scene mismatch')
            plan=self._plan(tenant,proposal['document']);require(plan['base_plan']['scene_id']==scene_id,'scene identity mismatch')
            return {'schema':'musitu.studio.asset-proposal-review.v2.1','proposal_sha256':hashbytes(raw),'base_revision_digest':expected_head,'plan_sha256':plan['plan_sha256'],'estimate':plan['estimate'],'approval_required':True,'execution_authorized':False}
