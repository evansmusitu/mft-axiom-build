"""Immutable local revision history; CAS prevents stale updates. No admission."""
from .registry import require,valid_id,sha,TOKEN
from ..msl_v2.parse import parse_scene
from ..msl_v2.normalize import canonical,digest
from ..msl_v2.compile_plan import compile_scene

def commit(registry,world,scene,*,expected_head):
    return _commit(registry,world,scene,expected_head=expected_head,assets=[],request=None)

def _commit(registry,world,scene,*,expected_head,assets,request):
    require(type(world) is str and TOKEN.fullmatch(world),'world id')
    require(expected_head is None or valid_id(expected_head),'head digest')
    plan=compile_scene(scene);db=registry._db;tenant=registry._tenant
    db.execute('BEGIN IMMEDIATE')
    try:
        row=db.execute('SELECT head FROM aip_world WHERE tenant=? AND world=?',(tenant,world)).fetchone()
        actual=row[0] if row else None;require(actual==expected_head,'stale world head')
        if row:
            prev=read(registry,actual);require(prev['world']==world and prev['scene_id']==plan['scene_id'],'world identity change')
            assets=list(dict.fromkeys(prev['asset_ids']+assets))
        else:require(db.execute('SELECT COUNT(*) FROM aip_world WHERE tenant=?',(tenant,)).fetchone()[0]<128,'world count')
        require(len(assets)<=128,'revision asset count')
        for asset in assets:registry.resolve(asset)
        require(db.execute('SELECT COUNT(*) FROM aip_revision WHERE tenant=?',(tenant,)).fetchone()[0]<1024,'revision count')
        record={'schema':'musitu.studio.world-revision.v1','tenant':tenant,'world':world,'parent':actual,'scene_id':plan['scene_id'],'scene_blob':registry._storeblob(scene),'plan_sha256':plan['plan_sha256'],'execution_authorized':False,'asset_ids':assets,'request_sha256':registry._storeblob(request) if request is not None else None}
        key=digest(record);record['revision_id']=key
        db.execute('INSERT INTO aip_revision VALUES(?,?,?)',(tenant,key,canonical(record)))
        db.execute('INSERT INTO aip_world VALUES(?,?,?) ON CONFLICT(tenant,world) DO UPDATE SET head=excluded.head',(tenant,world,key))
        db.commit();return record
    except BaseException:db.rollback();raise

def read(registry,key):
    require(valid_id(key),'revision digest');row=registry._db.execute('SELECT record FROM aip_revision WHERE tenant=? AND id=?',(registry._tenant,key)).fetchone();require(row is not None,'revision unavailable')
    d=parse_scene(row[0]);require(d['revision_id']==key and digest({k:v for k,v in d.items() if k!='revision_id'})==key and d['tenant']==registry._tenant,'revision integrity')
    scene=registry._readblob(d['scene_blob']);require(compile_scene(scene)['plan_sha256']==d['plan_sha256'],'revision plan mismatch')
    require(len(d['asset_ids'])<=128,'revision asset count')
    for asset in d['asset_ids']:registry.resolve(asset)
    if d['request_sha256'] is not None:registry._readblob(d['request_sha256'])
    return d

def commit_proposal(registry,world,raw,*,expected_head):
    from .production import compile_request
    require(valid_id(expected_head),'existing revision required')
    prior=read(registry,expected_head);require(prior['world']==world,'world mismatch')
    base=registry._readblob(prior['scene_blob'])
    review=compile_request(registry,raw,base_scene=base,expected_base_revision=prior['scene_blob'])
    return _commit(registry,world,review['scene_bytes'],expected_head=expected_head,assets=review['asset_ids'],request=raw)
