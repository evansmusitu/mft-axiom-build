"""Local trusted-curator registry. Not an authenticated service or importer.
Only synthetic, typed recipes can become OFFLINE_FIXTURE_ONLY. No commercial or
native qualification exists. A service must bind tenant from authenticated context.
"""
import hashlib,re,sqlite3
from ..msl_v2.parse import parse_scene
from ..msl_v2.normalize import canonical,digest
from ..msl_v2.registry import MAT,check
KINDS=frozenset('model generator material texture hdri character rig clothing hair motion vegetation architecture vehicle environment audio vfx'.split())
OPS=frozenset(('city_rows.v1','woodland_rows.v1','terraced_landscape.v1'))
LICENSE='LicenseRef-MUSITU-Synthetic-Test'
LIMIT=65536
HEX=re.compile(r'[0-9a-f]{64}')
TOKEN=re.compile(r'[a-z][a-z0-9_-]{0,47}')
def require(ok,message):
    if not ok: raise ValueError(message)
def sha(data):return hashlib.sha256(data).hexdigest()
def valid_id(s):return type(s) is str and HEX.fullmatch(s) is not None
def tags_checked(tags):
    require(type(tags) is list and len(tags)<=16 and all(type(x) is str and TOKEN.fullmatch(x) for x in tags),'invalid tags')
    return sorted(set(tags))
def validate_payload(kind,payload):
    data=parse_scene(payload)
    if kind=='material':
        check({'id':'fixture','op':'principled.v1',**data},MAT)
        require(set(data)==set(MAT['required'])-{'id','op'},'material fields')
    elif kind=='generator':
        require(set(data)=={'op','version'} and type(data['op']) is str and data['op'] in OPS and data['version']=='1.0.0','unsupported generator')
    else:raise ValueError('external/native qualification disabled')
    return data

class Registry:
    def __init__(self,path,tenant):
        require(type(tenant) is str and TOKEN.fullmatch(tenant),'trusted tenant required')
        self._tenant=tenant
        self._db=sqlite3.connect(path,timeout=5,isolation_level=None)
        self._db.executescript('''PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS aip_blob(tenant TEXT NOT NULL,digest TEXT NOT NULL,bytes BLOB NOT NULL,PRIMARY KEY(tenant,digest));
        CREATE TABLE IF NOT EXISTS aip_asset(tenant TEXT NOT NULL,id TEXT NOT NULL,record BLOB NOT NULL,PRIMARY KEY(tenant,id));
        CREATE TABLE IF NOT EXISTS aip_world(tenant TEXT NOT NULL,world TEXT NOT NULL,head TEXT NOT NULL,PRIMARY KEY(tenant,world));
        CREATE TABLE IF NOT EXISTS aip_revision(tenant TEXT NOT NULL,id TEXT NOT NULL,record BLOB NOT NULL,PRIMARY KEY(tenant,id));''')
    def close(self):self._db.close()
    def _readblob(self,key):
        require(valid_id(key),'invalid content id')
        row=self._db.execute('SELECT bytes FROM aip_blob WHERE tenant=? AND digest=?',(self._tenant,key)).fetchone()
        require(row is not None and sha(row[0])==key,'missing or corrupt blob')
        return row[0]
    def _storeblob(self,data):
        key=sha(data);row=self._db.execute('SELECT bytes FROM aip_blob WHERE tenant=? AND digest=?',(self._tenant,key)).fetchone()
        if row is not None:require(row[0]==data,'corrupt blob');return key
        count,size=self._db.execute('SELECT COUNT(*),COALESCE(SUM(length(bytes)),0) FROM aip_blob WHERE tenant=?',(self._tenant,)).fetchone()
        require(count<2048 and size+len(data)<=16*1024*1024,'tenant storage limit')
        self._db.execute('INSERT INTO aip_blob VALUES(?,?,?)',(self._tenant,key,data));return key
    def get(self,asset_id):
        require(valid_id(asset_id),'invalid asset id')
        row=self._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?',(self._tenant,asset_id)).fetchone()
        require(row is not None,'asset unavailable')
        record=parse_scene(row[0]);require(record.get('asset_id')==asset_id and digest({k:v for k,v in record.items() if k!='asset_id'})==asset_id and record['tenant']==self._tenant,'record integrity')
        return record
    def add(self,kind,payload,*,source,license_id,license_evidence,tags,dependencies,synthetic=False):
        require(type(kind) is str and kind in KINDS,'asset kind')
        require(type(payload) is bytes and 0<len(payload)<=LIMIT,'payload size')
        require(type(license_evidence) is bytes and 0<len(license_evidence)<=8192,'license evidence')
        require(type(source) is str and 0<len(source)<=256 and source.isprintable(),'provenance')
        require(type(license_id) is str and 0<len(license_id)<=128 and re.fullmatch(r'[A-Za-z0-9.+_-]+',license_id),'license identifier')
        require(type(synthetic) is bool,'qualification flag')
        tags=tags_checked(tags)
        require(type(dependencies) is list and len(dependencies)<=8 and all(valid_id(x) for x in dependencies),'dependencies')
        require(len(set(dependencies))==len(dependencies),'duplicate dependency')
        if synthetic:
            require(license_id==LICENSE,'synthetic license required');validate_payload(kind,payload)
        # Opaque input remains quarantined. No parser, decompressor, importer or URL fetch.
        status='OFFLINE_FIXTURE_ONLY' if synthetic else 'QUARANTINED'
        self._db.execute('BEGIN IMMEDIATE')
        try:
            for dep in dependencies:
                d=self.get(dep)
                if synthetic:require(d['status']=='OFFLINE_FIXTURE_ONLY','dependency unqualified')
            record={'schema':'musitu.studio.asset-record.v1','tenant':self._tenant,'kind':kind,'content_sha256':self._storeblob(payload),'bytes':len(payload),'source':source,'license_id':license_id,'license_sha256':self._storeblob(license_evidence),'tags':tags,'dependencies':sorted(dependencies),'status':status,'commercial_approved':False,'compatibility':'msl-2.0.0-offline' if synthetic else 'unverified','resource_estimate':{'payload_bytes':len(payload),'native_geometry':'UNKNOWN'},'sanitizer':'typed-json.v1' if synthetic else 'none'}
            key=digest(record);record['asset_id']=key
            existing=self._db.execute('SELECT record FROM aip_asset WHERE tenant=? AND id=?',(self._tenant,key)).fetchone()
            if existing is not None:require(existing[0]==canonical(record),'record collision')
            else:
                require(self._db.execute('SELECT COUNT(*) FROM aip_asset WHERE tenant=?',(self._tenant,)).fetchone()[0]<1024,'asset count limit')
                self._db.execute('INSERT INTO aip_asset VALUES(?,?,?)',(self._tenant,key,canonical(record)))
            self._db.commit();return record
        except BaseException:self._db.rollback();raise
    def resolve(self,asset_id):
        # Existing immutable references make cycles impossible via add; check tampering too.
        active=set();seen=set()
        def visit(key,depth):
            require(depth<=16 and key not in active and len(seen)<256,'dependency bound/cycle')
            r=self.get(key);require(r['status']=='OFFLINE_FIXTURE_ONLY' and r['license_id']==LICENSE and r['commercial_approved'] is False,'asset not qualified')
            data=self._readblob(r['content_sha256']);require(len(data)==r['bytes'],'content size');self._readblob(r['license_sha256']);validate_payload(r['kind'],data)
            if key not in seen:
                active.add(key)
                for dep in r['dependencies']:visit(dep,depth+1)
                active.remove(key);seen.add(key)
            return data
        return visit(asset_id,1)
    def discover(self,kind,tags,limit=10):
        require(type(kind) is str and kind in KINDS and type(limit) is int and 1<=limit<=25,'query shape')
        tags=set(tags_checked(tags));matches=[]
        for (key,) in self._db.execute('SELECT id FROM aip_asset WHERE tenant=?',(self._tenant,)):
            r=self.get(key)
            if r['kind']!=kind or r['status']!='OFFLINE_FIXTURE_ONLY':continue
            score=len(tags.intersection(r['tags']))
            if tags and not score:continue
            self.resolve(key);matches.append((score,key,r))
        return [r for _,_,r in sorted(matches,key=lambda x:(-x[0],x[1]))[:limit]]
