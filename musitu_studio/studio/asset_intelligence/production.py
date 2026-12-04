"""Offline composition adapter: only emits the existing MSL V2 grammar."""
import hashlib
from .registry import require,valid_id,OPS,sha
from ..msl_v2.parse import parse_scene
from ..msl_v2.normalize import canonical,digest
from ..msl_v2.compile_plan import compile_scene
from ..msl_v2.proposal import review_proposal
from ..msl_v2.registry import ID,VEC,check

def compile_request(registry, raw, *, base_scene, expected_base_revision):
    req=parse_scene(raw)
    require(set(req)=={'schema','base_revision_digest','generator_asset','instance_id','material_assets','rows','columns','spacing_m','seed','lod','origin_m'},'request shape')
    require(req['schema']=='musitu.studio.asset-proposal.v1' and valid_id(expected_base_revision) and req['base_revision_digest']==expected_base_revision,'stale proposal')
    base=parse_scene(base_scene);require(sha(base_scene)==expected_base_revision,'base bytes mismatch')
    compile_scene(base_scene) # existing validator is canonical
    check(req['instance_id'],ID);check(req['origin_m'],VEC)
    require(type(req['rows']) is int and 1<=req['rows']<=6 and type(req['columns']) is int and 1<=req['columns']<=8,'layout bounds')
    require(type(req['seed']) is int and 0<=req['seed']<=2**32-1,'seed')
    require(type(req['spacing_m']) is int and 4<=req['spacing_m']<=20,'spacing')
    require(type(req['lod']) is str and req['lod'] in ('proxy','detail'),'LOD')
    require(valid_id(req['generator_asset']),'generator asset id')
    gen=registry.get(req['generator_asset']);require(gen['kind']=='generator','generator kind')
    recipe=parse_scene(registry.resolve(gen['asset_id']));op=recipe['op'];require(op in OPS,'generator not enabled')
    mats=req['material_assets'];require(type(mats) is list and len(mats)==2 and all(valid_id(x) for x in mats),'two material assets required')
    def ident(role):return 'A_'+hashlib.sha256(f"asset.v1:{req['instance_id']}:{role}".encode()).hexdigest()[:40]
    ids=[]
    for i,key in enumerate(mats):
        a=registry.get(key);require(a['kind']=='material','material kind')
        data=parse_scene(registry.resolve(key));mid=ident(f'material:{i}');ids.append(mid)
        base['materials'].append({'id':mid,'op':'principled.v1',**data})
    n=base['nodes'];parent=ident('root')
    def transform(role,op,loc,parent=parent):
        return {'id':ident(role),'op':op,'parent':parent,'translation_m':loc,'rotation_xyzw':[0,0,0,1],'scale':[1,1,1]}
    n.append(transform('root','group.v1',req['origin_m'],None))
    rows,cols,s=req['rows'],req['columns'],req['spacing_m']
    # Stable per-row seed streams; no runtime random module or process hash.
    def variant(row):return int.from_bytes(hashlib.sha256(f"asset-seed.v1:{req['seed']}:{req['instance_id']}:{row}".encode()).digest()[:4],'big')
    def strip(row,role,shape,dimensions,z,material):
        loc=[0,row*s,z]; name=f'{row}:{role}'
        p={**transform(name,shape,loc),'dimensions_m':dimensions,'material':material};n.append(p)
        if cols>1:
            n.append({**transform(name+':grid','grid_instances.v1',[s,row*s,z]),'prototype':p['id'],'count_x':cols-1,'count_y':1,'spacing_m':[s,s]})
    for row in range(rows):
        v=variant(row)
        if op=='city_rows.v1':
            h=4+v%8; w=s/2
            strip(row,'tower','box.v1',[w,w,h],h/2,ids[0])
            if req['lod']=='detail':
                strip(row,'crown','box.v1',[w*.6,w*.6,2],h+1,ids[1])
                strip(row,'band','box.v1',[w*1.05,w*1.05,.25],h*.72,ids[1])
        elif op=='woodland_rows.v1':
            h=2+v%3
            strip(row,'trunk','cylinder.v1',[.35,.35,h],h/2,ids[0])
            if req['lod']=='detail':strip(row,'crown','sphere.v1',[2,2,2.5],h+1,ids[1])
        else:
            h=1+v%5
            strip(row,'terrace','box.v1',[s,s,h],h/2,ids[0])
            if req['lod']=='detail':strip(row,'cap','box.v1',[s,s,.2],h+.1,ids[1])
    scene=canonical(base);plan=compile_scene(scene)
    # Existing MSL proposal interface, with independent scene identity supplied from trusted base.
    proposal=canonical({'schema':'musitu.studio.scene-proposal.v2','base_revision_digest':expected_base_revision,'scene':base})
    review=review_proposal(proposal,expected_base_revision=expected_base_revision,expected_scene_id=base['scene_id'])
    require(review['plan_sha256']==plan['plan_sha256'],'MSL plan mismatch')
    return {'schema':'musitu.studio.asset-review.v1','base_revision_digest':expected_base_revision,'request_sha256':sha(raw),'asset_ids':[gen['asset_id'],*mats],'scene_bytes':scene,'plan':plan,'msl_review':review,'approval_required':True,'execution_authorized':False,'commercial_approved':False}
