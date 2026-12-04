"""Synthetic offline benchmark. No rendering, provider calls or external assets."""
import json, statistics,tempfile,time,tracemalloc
from pathlib import Path
from .registry import Registry,LICENSE,sha
from .production import compile_request
from ..msl_v2.normalize import canonical
from ..msl_v2.compile_plan import compile_scene

def run():
 base=(Path(__file__).parents[1]/'msl_v2/fixtures/orbit_reveal.json').read_bytes()
 with tempfile.TemporaryDirectory() as t:
  r=Registry(Path(t)/'fixture.db','bench')
  def add(kind,body,tags):return r.add(kind,canonical(body),source='synthetic benchmark',license_id=LICENSE,license_evidence=b'Non-commercial fixture only',tags=tags,dependencies=[],synthetic=True)['asset_id']
  m=add('material',dict(base_color=[.03,.06,.09],metallic=.85,roughness=.28,emission_color=[0,0,0],emission_strength=0),['alloy'])
  g=add('material',dict(base_color=[.01,.3,.4],metallic=0,roughness=.35,emission_color=[.03,.65,.9],emission_strength=4),['emissive'])
  results=[]
  for op in ('city_rows.v1','woodland_rows.v1','terraced_landscape.v1'):
   a=add('generator',dict(op=op,version='1.0.0'),[])
   for lod in ('proxy','detail'):
    req=canonical(dict(schema='musitu.studio.asset-proposal.v1',base_revision_digest=sha(base),generator_asset=a,instance_id='district_2099',material_assets=[m,g],rows=3,columns=4,spacing_m=8,seed=2099,lod=lod,origin_m=[20,0,0]))
    times=[];digests=set();tracemalloc.start()
    for _ in range(5):
     start=time.perf_counter();res=compile_request(r,req,base_scene=base,expected_base_revision=sha(base));times.append(time.perf_counter()-start);digests.add(res['plan']['plan_sha256'])
    _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    results.append(dict(op=op,lod=lod,plan_sha256=res['plan']['plan_sha256'],reproducible=len(digests)==1,proposal_bytes=len(req),scene_bytes=len(res['scene_bytes']),estimate=res['plan']['estimate'],median_compile_ms=round(statistics.median(times)*1000,3),python_traced_peak_bytes=peak,render='NOT_RUN'))
  r.close()
 return {'schema':'musitu.studio.asset-benchmark.v1','fixture':'GOD MODE 2099 structural seed / synthetic ecology and terrain','baseline':compile_scene(base)['estimate'],'cases':results,'limitations':'Pure Python timings with tracemalloc overhead; no Blender, GPU, visual or competitor comparison.'}
if __name__=='__main__': print(json.dumps(run(),indent=2))
