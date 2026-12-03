#!/usr/bin/env python3
"""Re-baseline the FORGE edge so the latest uploaded Worker version is the deployed one.

Why: Cloudflare inherit bindings and content-only updates resolve against the latest
*uploaded* version. After a canary version with its own (now deleted) proxy token is
uploaded, the latest version is no longer the deployed one, so a later inherit or
content-only update would silently pick up dead credentials. This procedure uploads a
fresh version of the pinned hardened source with:
  * FORGE_DB, FORGE_EDGE_RPM_LIMIT, FORGE_PROTOCOL_DIGEST inherited and then verified
    against the currently deployed version's fingerprint;
  * MODAL_ORIGIN set explicitly to the pilot URL read from Modal and verified against
    the deployed version's value hash;
  * a fresh Modal proxy token, allowed only in the pilot's environment (RBAC), accepted
    by the pilot before upload.
It is staged at 0% next to the deployed version, smoke-tested through the production
domain with a version override, then promoted. Any failure leaves the deployed version
serving 100%. Token values are masked and never written to artifacts.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

CF_API = "https://api.cloudflare.com/client/v4"
ACCOUNT_ID = os.environ["CLOUDFLARE_ACCOUNT_ID"]
WORKER = os.environ["FORGE_WORKER_NAME"]
HOST = os.environ["FORGE_EDGE_HOST"]
PILOT_APP = "musitu-forge-private-staging"
PILOT_ENVIRONMENT = os.environ.get("FORGE_MODAL_ENVIRONMENT", "main")
DIGEST = "c9fe2c0dcbc51ed7329aeea8b8d9985c0ccfc70123ac181c755285f1a0fbf3de"
EDGE_VERSION = "forge-edge-v2-20261130"
INHERITED = ["FORGE_DB", "FORGE_EDGE_RPM_LIMIT", "FORGE_PROTOCOL_DIGEST"]
ALL_BINDINGS = sorted(INHERITED + ["MODAL_KEY", "MODAL_ORIGIN", "MODAL_SECRET"])


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def cf(path, *, method="GET", body=None, raw_body=None, content_type=None):
    headers = {"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]}
    data = raw_body
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(CF_API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return {"success": False, "http_status": exc.code, "error_excerpt": exc.read()[:400].decode("utf-8", "replace")}


def deployed():
    deployments = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments")
    versions = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?per_page=3")
    current = ((deployments.get("result") or {}).get("deployments") or [{}])[0]
    split = [{"version_id": v.get("version_id"), "percentage": v.get("percentage")} for v in current.get("versions") or []]
    latest = ((versions.get("result") or {}).get("items") or [{}])[0].get("id")
    return split, latest


def fingerprint(version_id):
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions/{version_id}")
    rows = {}
    for item in ((found.get("result") or {}).get("resources") or {}).get("bindings") or []:
        row = {"type": item.get("type")}
        for key in ("id", "database_id"):
            if item.get(key) is not None:
                row[key + "_sha256"] = hashlib.sha256(str(item[key]).encode()).hexdigest()
        if item.get("type") == "plain_text" and isinstance(item.get("text"), str):
            row["value_sha256"] = hashlib.sha256(item["text"].encode()).hexdigest()
        rows[item.get("name")] = row
    return rows


def deploy(split, message, *, force=False):
    suffix = "?force=true" if force else ""
    result = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments{suffix}", method="POST", body={
        "strategy": "percentage", "versions": [{"version_id": v, "percentage": p} for v, p in split],
        "annotations": {"workers/message": message[:100]}})
    return {"success": bool(result.get("success")), "requested": [{"version_id": v, "percentage": p} for v, p in split],
            "deployment_id": (result.get("result") or {}).get("id"), "force": force,
            "error_excerpt": None if result.get("success") else result.get("error_excerpt")}


def modal(*args, capture=True):
    return subprocess.run(["modal", *args], capture_output=capture, text=True, timeout=180)


def fresh_proxy_token():
    created = modal("workspace", "proxy-tokens", "create", "--json")
    if created.returncode != 0:
        raise SystemExit("proxy_token_create_failed")
    data = json.loads(created.stdout)
    key, secret = data.get("Modal-Key", ""), data.get("Modal-Secret", "")
    if not key.startswith("wk-") or not secret.startswith("ws-"):
        raise SystemExit("proxy_token_shape_invalid")
    print("::add-mask::" + key, flush=True)
    print("::add-mask::" + secret, flush=True)
    if modal("workspace", "proxy-tokens", "allow", key, PILOT_ENVIRONMENT).returncode != 0:
        modal("workspace", "proxy-tokens", "delete", "-y", key)
        raise SystemExit("proxy_token_allow_failed")
    return key, secret


def pilot_accepts(url, key, secret, attempts=12):
    for _ in range(attempts):
        request = urllib.request.Request(url + "/v1/health", headers={"Modal-Key": key, "Modal-Secret": secret})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if response.status == 200:
                    return True
        except urllib.error.HTTPError:
            pass
        time.sleep(5)
    return False


def probe(method, path, *, override=None, headers=None):
    send = {"User-Agent": "MUSITU-FORGE-edge-rebaseline/1", "Accept": "application/json"}
    send.update(headers or {})
    if override:
        send["Cloudflare-Workers-Version-Overrides"] = f'{WORKER}="{override}"'
    connection = http.client.HTTPSConnection(HOST, 443, timeout=60, context=ssl.create_default_context())
    connection.request(method, path, headers=send)
    response = connection.getresponse()
    raw = response.read()
    lower = {k.lower(): v for k, v in response.getheaders()}
    connection.close()
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    return {"status": response.status, "error": parsed.get("error") if isinstance(parsed, dict) else None,
            "health_status": parsed.get("status") if isinstance(parsed, dict) else None,
            "edge_version": lower.get("x-musitu-edge-version"),
            "modal_headers": sorted(k for k in lower if k.startswith("modal-"))}


def smoke(override):
    cases = []
    r = probe("GET", "/v1/health", override=override, headers={"Origin": "https://mftintelligence.com"})
    cases.append(("health_ready", r["status"] == 200 and r["health_status"] == "READY" and r["edge_version"] == EDGE_VERSION and not r["modal_headers"], r))
    r = probe("GET", "/v1/field/assignments", override=override, headers={"X-MUSITU-Client-Protocol": DIGEST,
              "Authorization": "Bearer " + secrets.token_urlsafe(48)})
    cases.append(("authenticated_path_reaches_pilot_backend", r["status"] == 401 and r["error"] == "bearer_session_unknown", r))
    r = probe("GET", "/v1/field/assignments", override=override)
    cases.append(("digest_gate_kept", r["status"] == 401 and r["error"] == "protocol_digest_mismatch", r))
    return [{"case": n, "verdict": "PASS" if ok else "FAIL", **r} for n, ok, r in cases]


def upload(source, origin, key, secret, message):
    metadata = {"main_module": "forge_edge_v2.mjs", "compatibility_date": "2026-09-13",
                "bindings": [{"type": "inherit", "name": n} for n in INHERITED] + [
                    {"type": "plain_text", "name": "MODAL_ORIGIN", "text": origin},
                    {"type": "secret_text", "name": "MODAL_KEY", "text": key},
                    {"type": "secret_text", "name": "MODAL_SECRET", "text": secret}],
                "annotations": {"workers/message": message, "workers/tag": EDGE_VERSION + "-rebaseline"}}
    boundary = "----musitu-forge-" + uuid.uuid4().hex
    crlf = b"\r\n"
    body = b"".join([
        b"--" + boundary.encode(), crlf, b'Content-Disposition: form-data; name="metadata"; filename="metadata.json"', crlf,
        b"Content-Type: application/json", crlf, crlf, json.dumps(metadata).encode(), crlf,
        b"--" + boundary.encode(), crlf, b'Content-Disposition: form-data; name="forge_edge_v2.mjs"; filename="forge_edge_v2.mjs"', crlf,
        b"Content-Type: application/javascript+module", crlf, crlf, source, crlf, b"--" + boundary.encode() + b"--", crlf])
    result = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?bindings_inherit=strict", method="POST",
                raw_body=body, content_type="multipart/form-data; boundary=" + boundary)
    if not result.get("success"):
        raise SystemExit("rebaseline_upload_failed:" + str(result.get("error_excerpt"))[:200])
    return result["result"]["id"]


def main() -> int:
    import modal as modal_sdk

    receipt = {"schema": "musitu.forge.evidence.edge_rebaseline.v1", "started_utc": now(), "production_authorized": False}
    source = open(os.environ["FORGE_WORKER_SOURCE"], "rb").read()
    if hashlib.sha256(source).hexdigest() != os.environ["FORGE_WORKER_SOURCE_SHA256"]:
        raise SystemExit("worker_source_sha256_mismatch")
    split, latest = deployed()
    serving = [v["version_id"] for v in split if v["percentage"] == 100]
    if len(serving) != 1:
        raise SystemExit("no_single_version_serving_100_percent")
    stable = serving[0]
    stable_fp = fingerprint(stable)
    receipt["before"] = {"split": split, "latest_uploaded": latest, "serving_version": stable}
    if sorted(stable_fp) != ALL_BINDINGS:
        raise SystemExit("stable_binding_set_unexpected")
    origin = modal_sdk.Function.from_name(PILOT_APP, "forge_custody").get_web_url()
    if hashlib.sha256(origin.encode()).hexdigest() != stable_fp["MODAL_ORIGIN"]["value_sha256"]:
        raise SystemExit("pilot_origin_does_not_match_serving_version")
    key, secret = fresh_proxy_token()
    try:
        receipt["fresh_token_accepted_by_pilot"] = pilot_accepts(origin, key, secret)
        if not receipt["fresh_token_accepted_by_pilot"]:
            raise SystemExit("fresh_token_not_accepted")
        new = upload(source, origin, key, secret, "FORGE edge re-baseline: fresh pilot proxy token, latest == deployed")
        new_fp = fingerprint(new)
        receipt["new_version"] = new
        receipt["non_secret_bindings_identical"] = all(new_fp.get(n) == stable_fp.get(n) for n in INHERITED + ["MODAL_ORIGIN"])
        if sorted(new_fp) != ALL_BINDINGS or not receipt["non_secret_bindings_identical"]:
            raise SystemExit("rebaseline_binding_fingerprint_mismatch")
        receipt["stage"] = deploy([(stable, 100), (new, 0)], "FORGE edge re-baseline: new version at 0%")
        if not receipt["stage"]["success"]:
            raise SystemExit("rebaseline_stage_failed")
        time.sleep(20)
        receipt["smoke"] = smoke(new)
        if any(c["verdict"] != "PASS" for c in receipt["smoke"]):
            raise SystemExit("rebaseline_smoke_failed")
        receipt["promote"] = deploy([(new, 100)], "FORGE edge re-baseline promoted")
        if not receipt["promote"]["success"]:
            raise SystemExit("rebaseline_promote_failed")
        time.sleep(45)
        receipt["post_promote"] = smoke(None)
        split, latest = deployed()
        receipt["after"] = {"split": split, "latest_uploaded": latest}
        ok = split == [{"version_id": new, "percentage": 100}] and latest == new and all(c["verdict"] == "PASS" for c in receipt["post_promote"])
        receipt["result"] = "PASS" if ok else "FAIL"
    except SystemExit as exc:
        receipt["result"] = "FAIL"
        receipt["failure"] = str(exc)
        receipt["restore"] = deploy([(stable, 100)], "FORGE edge re-baseline failed: previous version only", force=True)
        modal("workspace", "proxy-tokens", "delete", "-y", key)
        receipt["fresh_token_deleted_after_failure"] = True
    receipt["finished_utc"] = now()
    out = os.environ.get("REBASELINE_OUT", "forge-edge-rebaseline.json")
    with open(out, "w") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
    print(json.dumps({k: receipt.get(k) for k in ("result", "failure", "before", "after", "new_version")}, indent=2))
    return 0 if receipt["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
