"""Synthetic readbacks only; no external request or credential."""
import unittest
from unittest.mock import patch
from musitu_studio.gates56.ledger import GateClosed
from musitu_studio.gates56.gemini_runtime_evidence import GoogleFreeTierVerifier

class RuntimeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.key = 'synthetic-qa-key'
        self.resource = 'projects/123456789/locations/global/keys/qa-key-id'
        self.project = {'name':'projects/123456789','projectId':'musitu-studio-qa','state':'ACTIVE'}
        self.billing = {'name':'projects/musitu-studio-qa/billingInfo','billingEnabled':False,'billingAccountName':''}
        self.meta = {'name':self.resource,'restrictions':{'apiTargets':[{'service':'generativelanguage.googleapis.com'}], 'serverKeyRestrictions':{'allowedIps':['192.0.2.10']}}}
        self.quota = dict(project='musitu-studio-qa',project_number='123456789', model='gemini-3.5-flash-lite',tier='FREE', scope='PROJECT_MODEL',remaining_rpm=2,remaining_rpd=3,remaining_tpm=2048,observed_unix=1000,expires_unix=1030)
    def verifier(self, **kwargs):
        return GoogleFreeTierVerifier(project_number='123456789',key_id='qa-key-id',allowed_ips=('192.0.2.10',),oauth_token=lambda:'synthetic-oauth',read_quota=lambda:self.quota,now=lambda:1010,**kwargs)
    def readbacks(self, read):
        read.side_effect=[self.project,self.meta,{'keyString':self.key},self.billing]
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_exact_project_key_and_three_quota_windows(self,read):
        self.readbacks(read)
        try: result=self.verifier()(self.key)
        except GateClosed as e: self.fail(f"Valid readback rejected: {e}")
        self.assertEqual(result,dict(project='musitu-studio-qa',model='gemini-3.5-flash-lite',tier='FREE',billing_linked=False,credential_project_verified=True,remaining_requests=2,remaining_tokens=2048,observed_unix=1000,expires_unix=1030))
        self.assertEqual([c.args[:2] for c in read.call_args_list],[('cloudresourcemanager.googleapis.com','/v3/projects/123456789'),('apikeys.googleapis.com','/v2/'+self.resource),('apikeys.googleapis.com','/v2/'+self.resource+'/keyString'),('cloudbilling.googleapis.com','/v1/projects/musitu-studio-qa/billingInfo')])
        self.assertNotIn(self.key,repr(result))
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_billing_account_even_inactive_denied(self,read):
        self.billing['billingAccountName']='billingAccounts/abc'
        self.readbacks(read)
        with self.assertRaises(GateClosed): self.verifier()(self.key)
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_mismatched_key_denied(self,read):
        self.readbacks(read)
        with self.assertRaises(GateClosed): self.verifier()('another-key')
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_wrong_project_denied(self,read):
        self.project['projectId']='another-project'
        self.readbacks(read)
        with self.assertRaises(GateClosed): self.verifier()(self.key)
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_unrestricted_or_broader_key_denied(self,read):
        for restrictions in ({},{'apiTargets':[{'service':'generativelanguage.googleapis.com'}]},self.meta['restrictions']|{'serverKeyRestrictions':{'allowedIps':['0.0.0.0/0']}},self.meta['restrictions']|{'apiTargets':[{'service':'generativelanguage.googleapis.com'},{'service':'other.googleapis.com'}]}):
            with self.subTest(restrictions=restrictions):
                self.meta['restrictions']=restrictions;self.readbacks(read)
                with self.assertRaises(GateClosed): self.verifier()(self.key)
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_quota_must_be_current_project_model_and_all_windows(self,read):
        original=self.quota.copy()
        for change in ({'scope':'DEFAULT'},{'tier':'PAID'},{'project_number':'999'},{'model':'other'},{'remaining_rpm':0},{'remaining_rpd':0},{'remaining_tpm':1023},{'remaining_rpm':True},{'observed_unix':900},{'expires_unix':1010}):
            with self.subTest(change=change):
                self.quota=original|change;self.readbacks(read)
                with self.assertRaises(GateClosed): self.verifier()(self.key)
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_secret_error_is_sanitized(self,read):
        read.side_effect=RuntimeError(self.key)
        with self.assertRaises(GateClosed) as e: self.verifier()(self.key)
        self.assertNotIn(self.key,str(e.exception))
    @patch('http.client.HTTPSConnection')
    def test_google_read_only_transport_no_redirect_and_closes(self,connect):
        from musitu_studio.gates56.gemini_runtime_evidence import _google_get
        conn=connect.return_value;response=conn.getresponse.return_value;response.status=302
        with self.assertRaises(GateClosed): _google_get('cloudbilling.googleapis.com','/v1/projects/musitu-studio-qa/billingInfo','synthetic-oauth')
        conn.request.assert_called_once()
        args,kwargs=conn.request.call_args
        self.assertEqual(args,('GET','/v1/projects/musitu-studio-qa/billingInfo'))
        self.assertEqual(kwargs['headers']['Authorization'],'Bearer synthetic-oauth')
        conn.request.assert_called_once();conn.close.assert_called_once()
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_untrusted_quota_callback_gateclosed_is_sanitized(self,read):
        self.readbacks(read)
        verifier=self.verifier()
        def fail(): raise GateClosed(self.key)
        verifier._quota=fail
        with self.assertRaises(GateClosed) as ctx: verifier(self.key)
        self.assertNotIn(self.key,str(ctx.exception))
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_c07_dispatch_rechecks_and_denies_billing_drift(self,read,send):
        import tempfile
        from pathlib import Path
        from musitu_studio.gates56.gemini_canary_dispatch import dispatch_canary
        sequence=[self.project,self.meta,{'keyString':self.key},self.billing]
        read.side_effect=sequence+[self.project,self.meta,{'keyString':self.key},self.billing|{'billingEnabled':True,'billingAccountName':'billingAccounts/changed'}]
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'local.sqlite'
            with self.assertRaises(GateClosed): dispatch_canary(db,authorize=lambda *_:True,credential=lambda:self.key,verify=self.verifier(),now=lambda:1010)
            self.assertEqual(read.call_count,8)
            send.assert_not_called()
            with self.assertRaisesRegex(GateClosed,'GEMINI_CANARY_ALREADY_RESERVED'):
                dispatch_canary(db,authorize=lambda *_:True,credential=lambda:self.key,verify=self.verifier(),now=lambda:1010)
            send.assert_not_called()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    @patch('musitu_studio.gates56.gemini_runtime_evidence._google_get')
    def test_c07_dispatch_synthetic_success_does_not_reconcile(self,read,send):
        import tempfile
        from pathlib import Path
        from musitu_studio.gates56.gemini_canary_dispatch import dispatch_canary
        read.side_effect=[self.project,self.meta,{'keyString':self.key},self.billing]*2
        send.return_value=(200,{'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'MUSITU'}]}}],'usageMetadata':{'promptTokenCount':8,'candidatesTokenCount':2,'totalTokenCount':10}})
        with tempfile.TemporaryDirectory() as tmp:
            state=dispatch_canary(Path(tmp)/'local.sqlite',authorize=lambda *_:True,credential=lambda:self.key,verify=self.verifier(),now=lambda:1010)
        self.assertEqual(state,'RESPONSE_OBSERVED_UNRECONCILED');self.assertEqual(read.call_count,8);send.assert_called_once()
