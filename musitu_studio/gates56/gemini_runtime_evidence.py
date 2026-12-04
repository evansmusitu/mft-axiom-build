"""Read-only Google Cloud identity/billing/key verifier, source-only candidate.

Never instantiate with request-controlled dependencies. Requires a pinned project
number, key resource and dedicated static egress IPs, secret-managed OAuth token,
and a separately trusted project/model-specific quota reader. No such quota
reader, credentials, live authorization, or deployed wiring are shipped.
"""
from __future__ import annotations
import hmac
import http.client
import ipaddress
import json
import re
import ssl
import time
from .ledger import GateClosed
from .gemini_free_canary import PROJECT, MODEL, TOKEN_FLOOR, MAX_AGE

_HOSTS = frozenset({'cloudresourcemanager.googleapis.com','apikeys.googleapis.com','cloudbilling.googleapis.com'})
_SERVICE = 'generativelanguage.googleapis.com'
_MAX_BYTES = 65536


def _google_get(host, path, token):
    """Read-only, TLS verified, no redirect, retry, logging or proxy discovery."""
    if host not in _HOSTS or not path.startswith('/') or '?' in path or '#' in path:
        raise GateClosed('GEMINI_GOOGLE_READBACK_TARGET_INVALID')
    conn = None
    try:
        conn = http.client.HTTPSConnection(host, timeout=10, context=ssl.create_default_context())
        conn.request('GET', path, headers={'Authorization':'Bearer '+token,'Accept':'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE')
        raw = response.read(_MAX_BYTES+1)
        if len(raw) > _MAX_BYTES:
            raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE')
        obj = json.loads(raw)
        if type(obj) is not dict:
            raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE')
        return obj
    except Exception:
        raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE') from None
    finally:
        if conn is not None:
            conn.close()


class GoogleFreeTierVerifier:
    """Callable for C07 dispatch's trusted verify(key) seam; no live enablement."""
    def __init__(self, *, project_number, key_id, allowed_ips, oauth_token, read_quota, now=None):
        if (type(project_number) is not str or re.fullmatch(r'[1-9][0-9]{0,19}',project_number) is None
                or type(key_id) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,128}',key_id) is None
                or not callable(oauth_token) or not callable(read_quota)
                or type(allowed_ips) is not tuple or not allowed_ips):
            raise GateClosed('GEMINI_TRUSTED_VERIFIER_CONFIG_REQUIRED')
        try:
            ips = tuple(str(ipaddress.ip_address(ip)) for ip in allowed_ips)
            if len(set(ips)) != len(ips) or any(ipaddress.ip_address(ip).is_unspecified for ip in ips):
                raise ValueError
        except (TypeError,ValueError):
            raise GateClosed('GEMINI_TRUSTED_VERIFIER_CONFIG_REQUIRED') from None
        self._number = project_number
        self._resource = f'projects/{project_number}/locations/global/keys/{key_id}'
        self._ips = sorted(ips)
        self._token = oauth_token
        self._quota = read_quota
        self._now = now or (lambda:int(time.time()))

    def __call__(self, key):
        try:
            start = self._now()
            try:
                token = self._token()
            except Exception:
                raise GateClosed('GEMINI_OAUTH_UNAVAILABLE') from None
            if type(start) is not int or start <= 0 or type(token) is not str or not re.fullmatch(r'[A-Za-z0-9_.~+/=-]{1,8192}',token):
                raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE')
            project = _google_get('cloudresourcemanager.googleapis.com','/v3/projects/'+self._number,token)
            if (project.get('name') != 'projects/'+self._number or project.get('projectId') != PROJECT or project.get('state') != 'ACTIVE'):
                raise GateClosed('GEMINI_PROJECT_UNVERIFIED')
            metadata = _google_get('apikeys.googleapis.com','/v2/'+self._resource,token)
            if metadata.get('name') != self._resource or metadata.get('deleteTime'):
                raise GateClosed('GEMINI_KEY_UNVERIFIED')
            restrictions = metadata.get('restrictions')
            if (type(restrictions) is not dict or set(restrictions) != {'apiTargets','serverKeyRestrictions'}
                    or restrictions['apiTargets'] != [{'service':_SERVICE}]
                    or type(restrictions['serverKeyRestrictions']) is not dict
                    or set(restrictions['serverKeyRestrictions']) != {'allowedIps'}
                    or type(restrictions['serverKeyRestrictions']['allowedIps']) is not list
                    or sorted(restrictions['serverKeyRestrictions']['allowedIps']) != self._ips):
                raise GateClosed('GEMINI_KEY_RESTRICTIONS_UNVERIFIED')
            secret = _google_get('apikeys.googleapis.com','/v2/'+self._resource+'/keyString',token).get('keyString')
            if type(key) is not str or type(secret) is not str or not key or not hmac.compare_digest(key,secret):
                raise GateClosed('GEMINI_KEY_UNVERIFIED')
            del secret
            try:
                quota = self._quota()
            except Exception:
                raise GateClosed('GEMINI_QUOTA_UNVERIFIED') from None
            # Billing read last; even an inactive linked account is a veto.
            billing = _google_get('cloudbilling.googleapis.com','/v1/projects/'+PROJECT+'/billingInfo',token)
            if (billing.get('name') != f'projects/{PROJECT}/billingInfo' or billing.get('billingEnabled') is not False
                    or billing.get('billingAccountName') != ''):
                raise GateClosed('GEMINI_BILLING_UNVERIFIED')
            now = self._now()
            fields = ('remaining_rpm','remaining_rpd','remaining_tpm','observed_unix','expires_unix')
            if (type(quota) is not dict or quota.get('project') != PROJECT or quota.get('project_number') != self._number
                    or quota.get('model') != MODEL or quota.get('tier') != 'FREE' or quota.get('scope') != 'PROJECT_MODEL'
                    or any(type(quota.get(f)) is not int for f in fields) or type(now) is not int
                    or not start <= now < start + MAX_AGE
                    or not 0 < quota['observed_unix'] <= now < quota['expires_unix'] <= quota['observed_unix']+MAX_AGE
                    or quota['remaining_rpm'] < 1 or quota['remaining_rpd'] < 1 or quota['remaining_tpm'] < TOKEN_FLOOR):
                raise GateClosed('GEMINI_QUOTA_UNVERIFIED')
            expires = min(quota['expires_unix'], start+MAX_AGE)
            return dict(project=PROJECT,model=MODEL,tier='FREE',billing_linked=False,credential_project_verified=True,
                        remaining_requests=min(quota['remaining_rpm'],quota['remaining_rpd']),remaining_tokens=quota['remaining_tpm'],
                        observed_unix=min(start,quota['observed_unix']),expires_unix=expires)
        except GateClosed:
            raise
        except Exception:
            raise GateClosed('GEMINI_GOOGLE_READBACK_UNAVAILABLE') from None
