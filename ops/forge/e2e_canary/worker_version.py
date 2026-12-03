#!/usr/bin/env python3
"""Stage or remove the 0%-traffic canary Worker version used for e2e qualification.

  stage    upload the pinned hardened Worker source with inherited FORGE bindings and
           a canary Modal origin + per-run proxy token, then deploy
           [stable 100%, canary 0%]. Stable traffic never reaches the canary.
  restore  deploy [stable 100%] only (the canary leaves the deployment).
Proxy-token values are read from 0600 files and never printed.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

CF_API = "https://api.cloudflare.com/client/v4"
ACCOUNT_ID = os.environ["CLOUDFLARE_ACCOUNT_ID"]
WORKER = os.environ["FORGE_WORKER_NAME"]
STATE = os.environ["FORGE_E2E_WORKER_STATE"]
STABLE_VERSION = os.environ["FORGE_STABLE_WORKER_VERSION"]
INHERITED = ["FORGE_DB", "FORGE_EDGE_RPM_LIMIT", "FORGE_PROTOCOL_DIGEST"]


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


def current_split():
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments")
    deployment = (((found.get("result") or {}).get("deployments")) or [{}])[0]
    return [{"version_id": v.get("version_id"), "percentage": v.get("percentage")} for v in deployment.get("versions") or []]


def deploy(split, message):
    result = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments", method="POST", body={
        "strategy": "percentage", "versions": [{"version_id": v, "percentage": p} for v, p in split],
        "annotations": {"workers/message": message[:100]}})
    return {"success": bool(result.get("success")), "deployment_id": (result.get("result") or {}).get("id"),
            "requested": [{"version_id": v, "percentage": p} for v, p in split], "http_status": result.get("http_status"),
            "error_excerpt": result.get("error_excerpt")}


def stage() -> dict:
    split = current_split()
    if split != [{"version_id": STABLE_VERSION, "percentage": 100}]:
        raise SystemExit("stable_deployment_precondition_failed:" + json.dumps(split))
    source = open(os.environ["FORGE_WORKER_SOURCE"], "rb").read()
    if hashlib.sha256(source).hexdigest() != os.environ["FORGE_WORKER_SOURCE_SHA256"]:
        raise SystemExit("worker_source_sha256_mismatch")
    origin = open(os.environ["FORGE_E2E_MODAL_URL_FILE"]).read().strip()
    if not origin.startswith("https://") or not origin.endswith(".modal.run"):
        raise SystemExit("canary_modal_origin_invalid")
    key = open(os.environ["FORGE_E2E_PROXY_KEY_FILE"]).read().strip()
    secret = open(os.environ["FORGE_E2E_PROXY_SECRET_FILE"]).read().strip()
    bindings = [{"type": "inherit", "name": n} for n in INHERITED] + [
        {"type": "plain_text", "name": "MODAL_ORIGIN", "text": origin},
        {"type": "secret_text", "name": "MODAL_KEY", "text": key},
        {"type": "secret_text", "name": "MODAL_SECRET", "text": secret},
    ]
    metadata = {"main_module": "forge_edge_v2.mjs", "compatibility_date": "2026-09-13", "bindings": bindings,
                "annotations": {"workers/message": "FORGE e2e qualification canary (0% traffic, isolated backend)",
                                "workers/tag": "forge-e2e-canary-" + os.environ.get("GITHUB_RUN_ID", "local")}}
    boundary = "----musitu-forge-" + uuid.uuid4().hex
    crlf = b"\r\n"
    body = b"".join([
        b"--" + boundary.encode(), crlf, b'Content-Disposition: form-data; name="metadata"; filename="metadata.json"', crlf,
        b"Content-Type: application/json", crlf, crlf, json.dumps(metadata).encode(), crlf,
        b"--" + boundary.encode(), crlf, b'Content-Disposition: form-data; name="forge_edge_v2.mjs"; filename="forge_edge_v2.mjs"', crlf,
        b"Content-Type: application/javascript+module", crlf, crlf, source, crlf, b"--" + boundary.encode() + b"--", crlf])
    uploaded = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?bindings_inherit=strict", method="POST",
                  raw_body=body, content_type="multipart/form-data; boundary=" + boundary)
    if not uploaded.get("success"):
        raise SystemExit("canary_version_upload_failed:" + str(uploaded.get("http_status")) + ":" + str(uploaded.get("error_excerpt"))[:200])
    canary = uploaded["result"]["id"]
    detail = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions/{canary}")
    names = sorted(b.get("name") for b in ((detail.get("result") or {}).get("resources") or {}).get("bindings") or [])
    staged = deploy([(STABLE_VERSION, 100), (canary, 0)], "FORGE e2e qualification: canary at 0%")
    record = {"canary_version_id": canary, "canary_binding_names": names, "staged": staged,
              "modal_origin_sha256": hashlib.sha256(origin.encode()).hexdigest(), "staged_at_unix": int(time.time())}
    with open(STATE, "w") as handle:
        json.dump(record, handle)
    if not staged["success"] or names != sorted(INHERITED + ["MODAL_KEY", "MODAL_ORIGIN", "MODAL_SECRET"]):
        restore()
        raise SystemExit("canary_staging_failed")
    print("CANARY_VERSION=" + canary)
    return record


def restore() -> dict:
    restored = deploy([(STABLE_VERSION, 100)], "FORGE e2e qualification finished: stable 100%")
    split = current_split()
    record = {}
    if os.path.exists(STATE):
        record = json.load(open(STATE))
    record["restored"] = restored
    record["final_split"] = split
    with open(STATE, "w") as handle:
        json.dump(record, handle)
    print(json.dumps({"restored": restored["success"], "final_split": split}))
    if split != [{"version_id": STABLE_VERSION, "percentage": 100}]:
        raise SystemExit("restore_did_not_reach_stable_only")
    return record


if __name__ == "__main__":
    {"stage": stage, "restore": restore}[sys.argv[1]]()
