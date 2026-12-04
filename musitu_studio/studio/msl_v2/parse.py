"""Bounded UTF-8 JSON decoding, before any scene or native work."""
import json,math
MAX_BYTES=65536
MAX_DEPTH=16

def parse_scene(raw):
 if type(raw) is not bytes or len(raw)>MAX_BYTES or raw.startswith(b'\xef\xbb\xbf'):raise ValueError('invalid scene bytes')
 try:s=raw.decode('utf-8','strict')
 except UnicodeError as e:raise ValueError('invalid UTF-8') from e
 depth=0; quoted=False; escape=False
 for c in s:
  if quoted:
   if escape:escape=False
   elif c=='\\':escape=True
   elif c=='"':quoted=False
  elif c=='"':quoted=True
  elif c in '[{':
   depth+=1
   if depth>MAX_DEPTH:raise ValueError('nesting limit')
  elif c in ']}':depth-=1
 def pairs(items):
  out={}
  for k,v in items:
   if k in out:raise ValueError('duplicate key')
   out[k]=v
  return out
 def integer(s):
  if len(s)>17:raise ValueError('integer limit')
  v=int(s)
  if abs(v)>2**53-1:raise ValueError('integer limit')
  return v
 def real(s):
  if len(s)>64:raise ValueError('number length')
  v=float(s)
  if not math.isfinite(v) or abs(v)>2**53-1:raise ValueError('number limit')
  return v
 def bad(_):raise ValueError('non-finite constant')
 try:
  obj=json.loads(s,object_pairs_hook=pairs,parse_int=integer,parse_float=real,parse_constant=bad)
  json.dumps(obj,ensure_ascii=False,allow_nan=False).encode('utf-8','strict')
 except (UnicodeError,RecursionError) as e:raise ValueError('invalid JSON Unicode/depth') from e
 if type(obj) is not dict:raise ValueError('scene must be object')
 return obj
