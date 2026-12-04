import hashlib
import json
import unittest
import website_chatgpt_continuity_readonly_20261204 as q

class Tests(unittest.TestCase):
 def test_only_fixed_metadata_selects_and_exact_workers_are_admitted(self):
  for sql in [q.SCHEMA,*q.COUNTERS.values()]:self.assertTrue(q.allowed('POST','/d1/database/'+q.ACCOUNT_DB+'/query',{'sql':sql,'params':[]}))
  for method,path,body in [('POST','/workers/scripts/'+q.AUTH+'/versions',b'x'),('GET','/workers/scripts/'+q.AUTH+'/secrets',None),('POST','/d1/database/'+q.ACCOUNT_DB+'/query',{'sql':'SELECT private_jwk_json FROM oauth_oidc_signing_keys','params':[]}),('POST','/d1/database/'+q.STAGE_DB+'/query',{'sql':q.SCHEMA,'params':[]}),('GET','/workers/scripts/unrelated',None)]:self.assertFalse(q.allowed(method,path,body))
 def test_query_must_prove_zero_changes_and_zero_rows_written(self):
  base={'success':True,'meta':{'changed_db':False,'changes':0,'rows_written':0},'results':[]};self.assertEqual(q.query_rows([base]),[])
  for key,value in [('changed_db',True),('changes',1),('rows_written',1)]:
   with self.assertRaises(q.Hold):q.query_rows([{**base,'meta':{**base['meta'],key:value}}])
 def test_runtime_source_returns_hashes_and_flags_without_code_or_embedded_values(self):
  data=b'const secret="SYNTHETIC_PRIVATE_VALUE"; // RS256 /.well-known/jwks.json id_token window.location.replace'
  out=q.code_summary(data,'application/javascript');self.assertNotIn('SYNTHETIC_PRIVATE_VALUE',json.dumps(out));self.assertEqual(out['modules'][0]['sha256'],hashlib.sha256(data).hexdigest());self.assertTrue(out['features']['rs256'])
  with self.assertRaises(q.Hold):q.code_summary(data,'application/json')
 def test_multipart_module_digest_is_over_exact_source_bytes(self):
  data=b'export default {}\n';raw=b'--synthetic\r\nContent-Disposition: form-data; name="index.mjs"; filename="index.mjs"\r\nContent-Type: application/javascript+module\r\n\r\n'+data+b'\r\n--synthetic--\r\n'
  out=q.code_summary(raw,'multipart/form-data; boundary=synthetic');self.assertEqual(out['modules'][0]['bytes'],len(data));self.assertEqual(out['modules'][0]['sha256'],hashlib.sha256(data).hexdigest())
if __name__=='__main__':unittest.main()
