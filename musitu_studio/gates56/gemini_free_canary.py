"""Single-host, single-use Gemini QA admission prototype, not a live adapter.

A trusted server-side verifier must independently establish the actual project,
credential association, billing status and model-specific remaining quota. A
browser observation, request field or caller assertion is NOT such a verifier.
None is shipped. No network transport, credential read, or provider invocation is shipped.
The local reservation is never refunded, even after an ambiguous failure.
"""
from __future__ import annotations

import sqlite3
import time
from .ledger import GateClosed

PROJECT = 'musitu-studio-qa'
MODEL = 'gemini-3.5-flash-lite'
MAX_AGE = 60
# Conservative provisional admission floor, NOT a measured token count or quota.
TOKEN_FLOOR = 1024


class GeminiFreeCanary:
    """An offline ticket builder for a fixed, non-sensitive synthetic prompt.

    One reservation per persistent database lifetime; no automatic retry or
    reset. Database replacement/rollback or multiple independent hosts are NOT
    protected by this prototype. A hosted single-writer integration is required.
    """
    def __init__(self, path, *, verify=None, now=None):
        self.path = path
        self._verify = verify
        self._now = now or (lambda: int(time.time()))

    def _require_evidence(self):
        if not callable(self._verify):
            raise GateClosed('GEMINI_TRUSTED_VERIFIER_REQUIRED')
        try:
            evidence = self._verify()
            now = self._now()
        except Exception:
            raise GateClosed('GEMINI_EVIDENCE_UNAVAILABLE') from None
        fields = ('remaining_requests', 'remaining_tokens', 'observed_unix', 'expires_unix')
        if (type(evidence) is not dict or type(now) is not int or now <= 0
                or evidence.get('project') != PROJECT or evidence.get('model') != MODEL
                or evidence.get('tier') != 'FREE' or evidence.get('billing_linked') is not False
                or evidence.get('credential_project_verified') is not True
                or any(type(evidence.get(k)) is not int for k in fields)):
            raise GateClosed('GEMINI_EVIDENCE_INVALID')
        observed, expires = evidence['observed_unix'], evidence['expires_unix']
        if (not 0 < observed <= now < expires <= observed + MAX_AGE
                or evidence['remaining_requests'] < 1
                or evidence['remaining_tokens'] < TOKEN_FLOOR):
            raise GateClosed('GEMINI_EVIDENCE_STALE_OR_QUOTA_UNAVAILABLE')
        return now

    def reserve(self):
        """Reserve once atomically. Returned descriptor is not a live permit."""
        return self._reserve(dispatch=False)

    def _reserve(self, *, dispatch):
        if not callable(self._verify):
            raise GateClosed('GEMINI_TRUSTED_VERIFIER_REQUIRED')
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS gemini_canary (id INTEGER PRIMARY KEY CHECK(id=1), reserved_unix INTEGER NOT NULL)')
            if db.execute('SELECT 1 FROM gemini_canary WHERE id=1').fetchone():
                raise GateClosed('GEMINI_CANARY_ALREADY_RESERVED')
            now = self._require_evidence()
            db.execute('INSERT INTO gemini_canary VALUES (1, ?)', (now,))
            if dispatch:
                db.execute("CREATE TABLE IF NOT EXISTS gemini_canary_outcome (id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL CHECK(state IN ('DISPATCH_UNCERTAIN','RESPONSE_OBSERVED_UNRECONCILED','RATE_LIMIT_OBSERVED_UNRECONCILED')))")
                db.execute("INSERT INTO gemini_canary_outcome VALUES (1, 'DISPATCH_UNCERTAIN')")
            db.commit()
        except sqlite3.Error:
            raise GateClosed('GEMINI_DURABLE_RESERVATION_UNAVAILABLE') from None
        finally:
            if db is not None:
                db.close()
        return {'project': PROJECT, 'model': MODEL,
                'body': {'contents': [{'parts': [{'text': 'Return the word MUSITU.'}]}],
                         'generationConfig': {'maxOutputTokens': 32, 'candidateCount': 1}}}

    def execute_once(self, *, transport=None):
        """Local dispatch seam; injected server-controlled callback only.

        The transport must not retry, redirect or fallback. No response proves
        financial settlement; the reservation stays consumed in every case.
        """
        if not callable(transport):
            raise GateClosed('GEMINI_TRUSTED_TRANSPORT_REQUIRED')
        ticket = self._reserve(dispatch=True)
        # A fresh recheck immediately before the external call. A failure burns
        # the reservation instead of opening a second opportunity to dispatch.
        self._require_evidence()
        try:
            result = transport(ticket)
        except Exception:
            raise GateClosed('GEMINI_DISPATCH_UNCERTAIN') from None
        state = self._classify_response(result)
        if state == 'DISPATCH_UNCERTAIN':
            raise GateClosed('GEMINI_DISPATCH_UNCERTAIN')
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute("UPDATE gemini_canary_outcome SET state=? WHERE id=1 AND state='DISPATCH_UNCERTAIN'", (state,)).rowcount
            if changed != 1:
                raise GateClosed('GEMINI_OUTCOME_UNAVAILABLE')
            db.commit()
        except sqlite3.Error:
            raise GateClosed('GEMINI_OUTCOME_UNAVAILABLE') from None
        finally:
            if db is not None:
                db.close()
        return state

    @staticmethod
    def _classify_response(result):
        if type(result) is not tuple or len(result) != 2 or type(result[0]) is not int:
            return 'DISPATCH_UNCERTAIN'
        status, body = result
        if status == 429:
            return 'RATE_LIMIT_OBSERVED_UNRECONCILED'
        if status != 200 or type(body) is not dict:
            return 'DISPATCH_UNCERTAIN'
        try:
            candidates = body['candidates']
            if type(candidates) is not list or len(candidates) != 1:
                return 'DISPATCH_UNCERTAIN'
            candidate = candidates[0]
            if candidate['finishReason'] != 'STOP' or candidate['content']['parts'] != [{'text':'MUSITU'}]:
                return 'DISPATCH_UNCERTAIN'
            usage = body['usageMetadata']
            prompt, output, total = (usage[k] for k in ('promptTokenCount','candidatesTokenCount','totalTokenCount'))
            if (any(type(n) is not int for n in (prompt, output, total))
                    or not (0 < prompt and 0 < output <= 32 and prompt + output <= total <= TOKEN_FLOOR)):
                return 'DISPATCH_UNCERTAIN'
        except (KeyError, TypeError, IndexError):
            return 'DISPATCH_UNCERTAIN'
        return 'RESPONSE_OBSERVED_UNRECONCILED'
