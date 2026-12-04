"""Isolated Gemini QA canary transport; NOT deployed or authorized for live use.

Trusted backend wiring must supply independent owner authorization, secure secret
custody and a verifier proving project/billing/quota for the exact credential.
Those dependencies are not implemented or configured here. Never expose this
function or its callbacks to untrusted callers. Use a protected single writer.
"""
from __future__ import annotations

import http.client
import json
import re
import ssl
from .ledger import GateClosed
from .gemini_free_canary import GeminiFreeCanary, PROJECT, MODEL

_HOST = 'generativelanguage.googleapis.com'
_PATH = '/v1beta/models/' + MODEL + ':generateContent'
_MAX_RESPONSE = 65536


def _send_once(key, body):
    """Fixed TLS destination; no redirect, SDK retry or proxy discovery."""
    conn = http.client.HTTPSConnection(_HOST, timeout=10, context=ssl.create_default_context())
    try:
        conn.request('POST', _PATH, body=json.dumps(body,separators=(',',':')).encode('utf-8'),
                     headers={'Content-Type':'application/json','Accept':'application/json','x-goog-api-key':key})
        response = conn.getresponse()
        data = response.read(_MAX_RESPONSE+1)
        if len(data) > _MAX_RESPONSE:
            raise GateClosed('GEMINI_RESPONSE_TOO_LARGE')
        if response.status != 200:
            return response.status, {}
        try:
            return response.status, json.loads(data)
        except (ValueError, UnicodeError):
            raise GateClosed('GEMINI_RESPONSE_INVALID') from None
    finally:
        conn.close()


def dispatch_canary(path, *, authorize=None, credential=None, verify=None, now=None):
    """Wrap Continuation 06's durable uncertainty record; no second dispatch path.

    Authorization and evidence callbacks must be trusted server-side dependencies.
    The same immutable key is checked twice and used for the single request.
    The verifier must prove credential association rather than self-attest. A
    successful response is still unreconciled, and no outcome releases the hold.
    """
    if not all(callable(x) for x in (authorize,credential,verify)):
        raise GateClosed('GEMINI_TRUSTED_DISPATCH_DEPENDENCIES_REQUIRED')

    def check_authorization():
        try:
            allowed = authorize(PROJECT,MODEL)
        except Exception:
            raise GateClosed('GEMINI_AUTHORIZATION_UNAVAILABLE') from None
        if allowed is not True:
            raise GateClosed('GEMINI_LIVE_CANARY_NOT_AUTHORIZED')

    check_authorization()
    try:
        key = credential()
    except Exception:
        raise GateClosed('GEMINI_CREDENTIAL_UNAVAILABLE') from None
    if type(key) is not str or re.fullmatch(r'[A-Za-z0-9_.-]{1,256}',key) is None:
        raise GateClosed('GEMINI_CREDENTIAL_INVALID')

    def transport(ticket):
        check_authorization()
        return _send_once(key,ticket['body'])

    return GeminiFreeCanary(path,verify=lambda:verify(key),now=now).execute_once(transport=transport)
