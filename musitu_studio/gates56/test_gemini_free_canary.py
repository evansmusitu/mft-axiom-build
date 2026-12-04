import tempfile
import unittest
from pathlib import Path
from musitu_studio.gates56.ledger import GateClosed
from musitu_studio.gates56.gemini_free_canary import GeminiFreeCanary

class GeminiFreeCanaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'canary.sqlite'
        self.evidence = dict(project='musitu-studio-qa', model='gemini-3.5-flash-lite',
                             tier='FREE', billing_linked=False, credential_project_verified=True,
                             remaining_requests=1, remaining_tokens=2048,
                             observed_unix=1000, expires_unix=1060)
    def guard(self, evidence=None):
        return GeminiFreeCanary(self.path, verify=lambda: self.evidence if evidence is None else evidence, now=lambda: 1020)
    def test_verified_free_request_is_fixed_and_single_use_across_restart(self):
        ticket = self.guard().reserve()
        self.assertEqual(ticket['model'], 'gemini-3.5-flash-lite')
        self.assertEqual(set(ticket), {'project','model','body'})
        self.assertEqual(ticket['project'], 'musitu-studio-qa')
        self.assertEqual(ticket['body'], {'contents':[{'parts':[{'text':'Return the word MUSITU.'}]}], 'generationConfig':{'maxOutputTokens':32,'candidateCount':1}})
        with self.assertRaises(GateClosed): self.guard().reserve()
    def test_missing_verifier_closed(self):
        with self.assertRaises(GateClosed): GeminiFreeCanary(self.path).reserve()
    def test_reject_invalid_evidence(self):
        invalid = [dict(project='other'),dict(model='gemini-pro'),dict(tier='PAID'),dict(billing_linked=True),dict(billing_linked=None),dict(credential_project_verified=False),dict(remaining_requests=0),dict(remaining_requests=True),dict(remaining_tokens=0),dict(remaining_tokens=1023),dict(observed_unix=1021),dict(expires_unix=1020),dict(observed_unix=800),dict(expires_unix=9999)]
        for patch in invalid:
            with self.subTest(patch=patch), self.assertRaises(GateClosed): self.guard(self.evidence|patch).reserve()
        self.assertEqual(self.guard().reserve()['project'], 'musitu-studio-qa')
    def test_missing_fields_fail_closed(self):
        for key in self.evidence:
            evidence = self.evidence.copy(); del evidence[key]
            with self.subTest(key=key), self.assertRaises(GateClosed): self.guard(evidence).reserve()
    def test_verifier_exception_is_sanitized(self):
        def bad(): raise RuntimeError('sensitive provider details')
        with self.assertRaises(GateClosed) as ctx: GeminiFreeCanary(self.path, verify=bad, now=lambda:1020).reserve()
        self.assertNotIn('sensitive',str(ctx.exception))
    def test_parallel_callers_only_one_reservation(self):
        from concurrent.futures import ThreadPoolExecutor
        def attempt(_):
            try: self.guard().reserve(); return True
            except GateClosed: return False
        with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(attempt,range(8)))
        self.assertEqual(sum(results),1)
    def test_dispatch_consumes_reservation_before_transport_and_cannot_replay(self):
        import sqlite3
        calls = []
        def transport(ticket):
            with sqlite3.connect(self.path) as db:
                self.assertEqual(db.execute('SELECT state FROM gemini_canary_outcome WHERE id=1').fetchone(), ('DISPATCH_UNCERTAIN',))
            calls.append(ticket)
            return (200, {'candidates':[{'content':{'parts':[{'text':'MUSITU'}]},'finishReason':'STOP'}], 'usageMetadata':{'promptTokenCount':8,'candidatesTokenCount':2,'totalTokenCount':10}})
        result = self.guard().execute_once(transport=transport)
        self.assertEqual(result, 'RESPONSE_OBSERVED_UNRECONCILED')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['body']['generationConfig'], {'maxOutputTokens':32,'candidateCount':1})
        with self.assertRaises(GateClosed): self.guard().execute_once(transport=transport)
        self.assertEqual(len(calls), 1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM gemini_canary_outcome WHERE id=1').fetchone(), (result,))

    def test_dispatch_missing_transport_does_not_consume_reservation(self):
        with self.assertRaisesRegex(GateClosed, 'GEMINI_TRUSTED_TRANSPORT_REQUIRED'):
            self.guard().execute_once()
        self.assertEqual(self.guard().reserve()['project'], 'musitu-studio-qa')

    def test_dispatch_failure_remains_uncertain_and_is_not_retried(self):
        import sqlite3
        calls = []
        def transport(ticket):
            calls.append(ticket)
            raise TimeoutError('sensitive request metadata')
        with self.assertRaisesRegex(GateClosed, '^GEMINI_DISPATCH_UNCERTAIN$'):
            self.guard().execute_once(transport=transport)
        with self.assertRaises(GateClosed):
            self.guard().execute_once(transport=transport)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM gemini_canary_outcome WHERE id=1').fetchone(), ('DISPATCH_UNCERTAIN',))
        self.assertEqual(len(calls), 1)

    def test_rate_limit_does_not_retry_or_release_reservation(self):
        import sqlite3
        calls = []
        def transport(ticket):
            calls.append(ticket)
            return (429, {'error':{'message':'untrusted raw text'}})
        self.assertEqual(self.guard().execute_once(transport=transport), 'RATE_LIMIT_OBSERVED_UNRECONCILED')
        with self.assertRaises(GateClosed): self.guard().reserve()
        with self.assertRaises(GateClosed): self.guard().execute_once(transport=transport)
        self.assertEqual(len(calls), 1)
        self.assertNotIn(b'untrusted raw text', self.path.read_bytes())
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM gemini_canary_outcome WHERE id=1').fetchone(), ('RATE_LIMIT_OBSERVED_UNRECONCILED',))

    def test_malformed_or_unverified_response_never_certifies_success(self):
        import sqlite3
        cases = [None, (503, {}), (200, {}), (200, {'candidates':[]}),
                 (200, {'candidates':[{'content':{'parts':[{'text':'MUSITU'}]},'finishReason':'STOP'}], 'usageMetadata':{'promptTokenCount':8,'candidatesTokenCount':33,'totalTokenCount':41}}),
                 (200, {'candidates':[{'content':{'parts':[{'text':'wrong'}]},'finishReason':'STOP'}], 'usageMetadata':{'promptTokenCount':8,'candidatesTokenCount':2,'totalTokenCount':10}})]
        for index, response in enumerate(cases):
            self.path = Path(self.tmp.name) / f'case{index}.sqlite'
            with self.subTest(response=response):
                with self.assertRaisesRegex(GateClosed, '^GEMINI_DISPATCH_UNCERTAIN$'):
                    self.guard().execute_once(transport=lambda ticket:response)
                with sqlite3.connect(self.path) as db:
                    self.assertEqual(db.execute('SELECT state FROM gemini_canary_outcome WHERE id=1').fetchone(), ('DISPATCH_UNCERTAIN',))
                with self.assertRaises(GateClosed): self.guard().reserve()

    def test_parallel_dispatches_invoke_transport_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        calls = []
        lock = threading.Lock()
        def transport(ticket):
            with lock: calls.append(ticket)
            return (429, {})
        def attempt(_):
            try: return self.guard().execute_once(transport=transport)
            except GateClosed: return 'CLOSED'
        with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(attempt,range(8)))
        self.assertEqual(len(calls),1)
        self.assertEqual(results.count('RATE_LIMIT_OBSERVED_UNRECONCILED'),1)
        self.assertEqual(results.count('CLOSED'),7)

    def test_expired_second_evidence_read_blocks_transport(self):
        calls = []
        times = iter([1020,1060])
        guard = GeminiFreeCanary(self.path, verify=lambda:self.evidence, now=lambda:next(times))
        with self.assertRaisesRegex(GateClosed, 'GEMINI_EVIDENCE_STALE_OR_QUOTA_UNAVAILABLE'):
            guard.execute_once(transport=lambda ticket:calls.append(ticket))
        self.assertEqual(calls,[])
        with self.assertRaises(GateClosed): self.guard().reserve()

    def test_preexisting_reservation_cannot_be_upgraded_into_dispatch(self):
        calls = []
        self.guard().reserve()
        with self.assertRaises(GateClosed): self.guard().execute_once(transport=lambda ticket:calls.append(ticket))
        self.assertEqual(calls,[])

