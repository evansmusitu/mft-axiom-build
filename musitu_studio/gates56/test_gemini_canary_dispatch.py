import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from musitu_studio.gates56.ledger import GateClosed
from musitu_studio.gates56.gemini_canary_dispatch import dispatch_canary

class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'reservation.sqlite'
        self.key = 'AQ.synthetic-test-only'
        self.events = []
        self.evidence = dict(project='musitu-studio-qa',model='gemini-3.5-flash-lite',tier='FREE',billing_linked=False,credential_project_verified=True,remaining_requests=1,remaining_tokens=2048,observed_unix=1000,expires_unix=1060)
        self.response={'candidates':[{'content':{'parts':[{'text':'MUSITU'}]},'finishReason':'STOP'}], 'usageMetadata':{'promptTokenCount':8,'candidatesTokenCount':2,'totalTokenCount':10}}
    def authorize(self, project, model):
        self.events.append(('authorize',project,model)); return True
    def credential(self):
        self.events.append(('credential',)); return self.key
    def verify(self, key):
        self.assertEqual(key,self.key); self.events.append(('verify',)); return self.evidence
    def call(self, **kw):
        options=dict(authorize=self.authorize,credential=self.credential,verify=self.verify,now=lambda:1020)
        options.update(kw)
        return dispatch_canary(self.path,**options)
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_authorized_fixed_dispatch_and_no_replay(self,send):
        send.return_value=(200,self.response)
        self.assertEqual(self.call(),'RESPONSE_OBSERVED_UNRECONCILED')
        auth=('authorize','musitu-studio-qa','gemini-3.5-flash-lite')
        self.assertEqual(self.events,[auth,('credential',),('verify',),('verify',),auth])
        self.assertEqual(send.call_args.args[0],self.key)
        self.assertEqual(send.call_args.args[1],{'contents':[{'parts':[{'text':'Return the word MUSITU.'}]}],'generationConfig':{'maxOutputTokens':32,'candidateCount':1}})
        with self.assertRaises(GateClosed): self.call()
        send.assert_called_once()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_authorization_denied_before_credentials(self,send):
        for auth in (None,lambda *_:False,lambda *_:1):
            with self.assertRaises(GateClosed): self.call(authorize=auth)
        self.assertEqual(self.events,[]); send.assert_not_called()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_revoked_authorization_after_reservation_fails_closed(self,send):
        decisions=iter([True,False]);
        with self.assertRaises(GateClosed): self.call(authorize=lambda *_:next(decisions))
        with self.assertRaises(GateClosed): self.call()
        send.assert_not_called()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_paid_or_stale_evidence_never_dispatched(self,send):
        for changes in ({'billing_linked':True},{'expires_unix':1020},{'credential_project_verified':False}):
            with self.assertRaises(GateClosed): self.call(verify=lambda key:self.evidence|changes)
        send.assert_not_called()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_fresh_verification_fails_after_reservation_no_replay(self,send):
        states=iter([self.evidence,self.evidence|{'billing_linked':True}])
        with self.assertRaises(GateClosed): self.call(verify=lambda key:next(states))
        with self.assertRaises(GateClosed): self.call()
        send.assert_not_called()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_rate_limit_observed_unreconciled_not_retried(self,send):
        send.return_value=(429,{})
        self.assertEqual(self.call(),'RATE_LIMIT_OBSERVED_UNRECONCILED')
        with self.assertRaises(GateClosed): self.call()
        send.assert_called_once()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_ambiguous_failure_is_sanitized_and_not_retried(self,send):
        send.side_effect=TimeoutError(self.key)
        with self.assertRaises(GateClosed) as ctx:self.call()
        self.assertNotIn(self.key,str(ctx.exception))
        with self.assertRaises(GateClosed): self.call()
        send.assert_called_once()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_redirect_and_unexpected_response_are_uncertain(self,send):
        send.return_value=(302,{})
        with self.assertRaises(GateClosed): self.call()
        with self.assertRaises(GateClosed): self.call()
        send.assert_called_once()
    @patch('musitu_studio.gates56.gemini_canary_dispatch._send_once')
    def test_header_injection_rejected_before_verification(self,send):
        self.key='synthetic\r\nInjected: value'
        with self.assertRaisesRegex(GateClosed,'GEMINI_CREDENTIAL_INVALID'):self.call()
        self.assertNotIn(('verify',),self.events);send.assert_not_called()

class TransportTests(unittest.TestCase):
    @patch('http.client.HTTPSConnection')
    def test_fixed_tls_destination_header_only_and_no_redirect(self,connect):
        from musitu_studio.gates56.gemini_canary_dispatch import _send_once
        c=connect.return_value;r=c.getresponse.return_value;r.status=302;r.read.return_value=b''
        self.assertEqual(_send_once('test-key',{'contents':[]}), (302,{}))
        self.assertEqual(connect.call_args.args,('generativelanguage.googleapis.com',))
        self.assertEqual(connect.call_args.kwargs['timeout'],10)
        self.assertTrue(connect.call_args.kwargs['context'].check_hostname)
        args,kwargs=c.request.call_args
        self.assertEqual(args,('POST','/v1beta/models/gemini-3.5-flash-lite:generateContent'))
        self.assertEqual(kwargs['headers']['x-goog-api-key'],'test-key')
        self.assertNotIn(b'test-key',kwargs['body'])
        c.request.assert_called_once();c.close.assert_called_once()
    @patch('http.client.HTTPSConnection')
    def test_oversized_response_is_rejected_and_connection_closed(self,connect):
        from musitu_studio.gates56.gemini_canary_dispatch import _send_once
        c=connect.return_value;r=c.getresponse.return_value;r.status=200;r.read.return_value=b'x'*65537
        with self.assertRaises(GateClosed):_send_once('test-key',{'contents':[]})
        r.read.assert_called_once_with(65537);c.close.assert_called_once()
    @patch('http.client.HTTPSConnection')
    def test_malformed_response_rejected_and_connection_closed(self,connect):
        from musitu_studio.gates56.gemini_canary_dispatch import _send_once
        c=connect.return_value;r=c.getresponse.return_value;r.status=200;r.read.return_value=b'bad json'
        with self.assertRaises(GateClosed):_send_once('test-key',{'contents':[]})
        c.close.assert_called_once()
