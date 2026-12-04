from .registry import GEOMETRY

def estimate(s):
 nodes={n['id']:n for n in s['nodes']};count=tri=unique=0
 for n in s['nodes']:
  op=n['op']
  if op in GEOMETRY:count+=1;tri+=GEOMETRY[op];unique+=1
  elif op=='grid_instances.v1':
   size=n['count_x']*n['count_y'];count+=size;tri+=size*GEOMETRY[nodes[n['prototype']]['op']]
  if count>128 or tri>100000:raise ValueError('geometry amplification')
 if not count:raise ValueError('no geometry')
 return {'source_nodes':len(nodes),'instances':count,'triangles':tri,'unique_meshes':unique,'timeline_frames':s['end_tick'],'render_frames':1,'pixel_samples':320*200*8,'keys':sum(len(t['keys']) for t in s['tracks']),'output_bytes_limit':67108864}
