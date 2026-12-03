import copy
import io
import json
import unittest
import idp_flow_timing_readonly_20261203 as q

class Response(io.BytesIO):status=200
class Transport:
 def __init__(self):self.calls=[]
 def open(self,request,timeout):
  self.calls.append(request);body=json.loads(request.data)
  assert request.full_url==q.BASE and request.method=='POST' and body['sql'] in q.QUERIES.values() and body['params']==[]
  kind=next(k for k,v in q.QUERIES.items() if v==body['sql'])
  row={k:0 for k in q.EXPECTED[kind]}
  if kind=='latest_flow':row.update(latest_flow_count=1,pending=1,expired=1,lifetime_ms=300000,age_ms=420000)
  return Response(json.dumps({'success':True,'result':[{'success':True,'meta':{'changed_db':False,'changes':0,'rows_written':0},'results':[row]}]}).encode())

class Tests(unittest.TestCase):
 def test_fixed_timing_queries_return_only_counters_and_prove_zero_writes(self):
  t=Transport();out=q.inspect('synthetic-token',t);self.assertEqual(len(t.calls),2);self.assertEqual(out['counts']['latest_flow']['claimed'],0);self.assertEqual(out['sql_writes'],0)
  self.assertNotIn('synthetic-token',json.dumps(out));self.assertFalse(out['customer_login_accepted'])
 def test_write_metadata_or_extra_identity_fields_cannot_be_reported(self):
  t=Transport();req=type('Req',(),{'full_url':q.BASE,'method':'POST','data':json.dumps({'sql':q.QUERIES['totals'],'params':[]}).encode()})();data=json.loads(t.open(req,20).read())
  for patch in [{'changed_db':True},{'changes':1},{'rows_written':1}]:
   bad=copy.deepcopy(data);bad['result'][0]['meta'].update(patch)
   with self.assertRaises(q.Hold):q.validate('totals',bad)
  data['result'][0]['results'][0]['subject']='private-value'
  with self.assertRaises(q.Hold):q.validate('totals',data)
 def test_unknown_query_type_is_denied(self):
  with self.assertRaises(q.Hold):q.validate('user_lookup',{})

if __name__=='__main__':unittest.main()
