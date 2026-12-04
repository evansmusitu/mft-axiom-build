import json,hashlib,math

def canonical(v):return json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
def numeric(v):
 if type(v) is float:
  if v==0:return 0
  return int(v) if v.is_integer() else v
 if type(v) is list:return [numeric(x) for x in v]
 if type(v) is dict:return {k:numeric(x) for k,x in v.items()}
 return v

def quaternion(q):
 n=math.hypot(*q)
 if n<1e-9:raise ValueError('zero quaternion')
 q=[v/n for v in q]
 # sign chosen by w, then x,y,z when w is zero
 if next(v for v in [q[3],*q[:3]] if v)<0:q=[-v for v in q]
 return numeric(q)
