#!/usr/bin/env python3
"""Read-only audit of the live MUSITU FORGE edge and private Modal pilot.

Owner-authorized FORGE-only operation (2026-11-30). Performs GET requests and a
read-only D1 SELECT only. Never prints credential values; plain-text binding
values are reported as SHA-256 and length. Only FORGE-named Modal apps and the
FORGE state volume are listed, so no unrelated Axiom inventory reaches the log.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default

CF_API = "https://api.cloudflare.com/client/v4"
ACCOUNT_ID = os.environ["CLOUDFLARE_ACCOUNT_ID"]
WORKER = os.environ["FORGE_WORKER_NAME"]
HOST = os.environ["FORGE_EDGE_HOST"]
D1_NAME = os.environ["FORGE_D1_NAME"]
EXPECTED_BINDINGS = {"FORGE_DB", "FORGE_EDGE_RPM_LIMIT", "FORGE_PROTOCOL_DIGEST", "MODAL_KEY", "MODAL_ORIGIN", "MODAL_SECRET"}
LIVE_SOURCE_SHA256 = "fa5c9e21800e31689c86a6059cf540a50f591318d082429b891bd91eb9dc9504"
PROTOCOL_DIGEST = "c9fe2c0dcbc51ed7329aeea8b8d9985c0ccfc70123ac181c755285f1a0fbf3de"


def auth_headers() -> dict[str, str]:
    # The scoped API token is the current Cloudflare credential; the legacy global
    # key returned authentication error 10000 on 2026-12-03 (run 47045655688).
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if token:
        return {"Authorization": "Bearer " + token}
    email = os.environ.get("CLOUDFLARE_EMAIL", "")
    key = os.environ.get("CLOUDFLARE_GLOBAL_API_KEY", "")
    if not email or not key:
        raise SystemExit("cloudflare_credentials_missing")
    return {"X-Auth-Email": email, "X-Auth-Key": key}


def cf(path: str, *, method: str = "GET", body: dict | None = None, raw: bool = False):
    data = json.dumps(body).encode() if body is not None else None
    headers = auth_headers()
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(CF_API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            payload = response.read()
            if raw:
                return payload, response.headers.get("Content-Type", "")
            return json.loads(payload)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:400].decode("utf-8", "replace")
        return {"success": False, "http_status": exc.code, "error_excerpt": detail}


def safe_bindings(bindings) -> list[dict]:
    rows = []
    for item in bindings or []:
        if not isinstance(item, dict):
            continue
        row = {"name": item.get("name"), "type": item.get("type")}
        for key in ("id", "database_id", "namespace_id", "bucket_name", "service", "environment"):
            if item.get(key) is not None:
                row[key + "_sha256"] = hashlib.sha256(str(item[key]).encode()).hexdigest()
        if item.get("type") in ("plain_text", "plain_text_blob", "json"):
            value = item.get("text") if item.get("text") is not None else item.get("value")
            if isinstance(value, str):
                row["value_sha256"] = hashlib.sha256(value.encode()).hexdigest()
                row["value_length"] = len(value)
                if item.get("name") == "FORGE_PROTOCOL_DIGEST":
                    row["equals_protocol_digest"] = value == PROTOCOL_DIGEST
                if item.get("name") == "FORGE_EDGE_RPM_LIMIT":
                    row["value"] = value  # a public numeric limit, not a credential
        rows.append(row)
    return sorted(rows, key=lambda r: str(r.get("name")))


def worker_source() -> dict:
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}", raw=True)
    if isinstance(found, dict):
        return {"error": found}
    raw, ctype = found
    message = BytesParser(policy=default).parsebytes(
        f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw
    )
    parts = []
    for part in message.iter_parts():
        payload = part.get_payload(decode=True) or b""
        name = part.get_param("name", header="content-disposition") or part.get_filename() or ""
        parts.append({"name": name, "content_type": part.get_content_type(), "bytes": len(payload),
                      "sha256": hashlib.sha256(payload).hexdigest()})
    main = max(parts, key=lambda p: p["bytes"]) if parts else {}
    return {"parts": parts, "main_part": main.get("name"), "main_sha256": main.get("sha256"),
            "matches_2026_09_14_cors_repair": main.get("sha256") == LIVE_SOURCE_SHA256}


def versions_and_deployments() -> dict:
    versions = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?per_page=20")
    items = ((versions.get("result") or {}).get("items") or []) if versions.get("success") else []
    version_rows = []
    for item in items[:20]:
        meta = item.get("metadata") or {}
        version_rows.append({"id": item.get("id"), "number": item.get("number"),
                             "created_on": meta.get("created_on"), "source": meta.get("source"),
                             "annotations": item.get("annotations") or {}})
    deployments = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments")
    deployment_rows = []
    for item in (((deployments.get("result") or {}).get("deployments")) or [])[:10]:
        deployment_rows.append({"id": item.get("id"), "created_on": item.get("created_on"),
                                "source": item.get("source"), "strategy": item.get("strategy"),
                                "versions": item.get("versions"), "annotations": item.get("annotations") or {}})
    current = deployment_rows[0] if deployment_rows else {}
    current_versions = [v.get("version_id") for v in current.get("versions") or []]
    latest_uploaded = version_rows[0]["id"] if version_rows else None
    detail = {}
    if len(current_versions) == 1:
        found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions/{current_versions[0]}")
        resources = (found.get("result") or {}).get("resources") or {}
        detail = {"bindings": safe_bindings(resources.get("bindings")),
                  "script_etag": (resources.get("script") or {}).get("etag")}
    return {"versions_api_success": bool(versions.get("success")), "versions": version_rows,
            "deployments_api_success": bool(deployments.get("success")), "deployments": deployment_rows,
            "current_deployment_version_ids": current_versions, "latest_uploaded_version_id": latest_uploaded,
            "latest_uploaded_is_sole_deployed": current_versions == [latest_uploaded] if latest_uploaded else False,
            "deployed_version_detail": detail}


def custom_domains() -> list[dict]:
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/domains?hostname={HOST}")
    rows = []
    for item in found.get("result") or []:
        rows.append({"hostname": item.get("hostname"), "service": item.get("service"),
                     "environment": item.get("environment"), "enabled": item.get("enabled", True)})
    return rows


def d1_state() -> dict:
    found = cf(f"/accounts/{ACCOUNT_ID}/d1/database?name={D1_NAME}")
    rows = [r for r in found.get("result") or [] if r.get("name") == D1_NAME]
    if len(rows) != 1:
        return {"unique": False, "count": len(rows)}
    uuid = rows[0].get("uuid")
    query = cf(f"/accounts/{ACCOUNT_ID}/d1/database/{uuid}/query", method="POST", body={
        "sql": "SELECT COUNT(*) AS rows, MIN(minute_bucket) AS oldest, MAX(minute_bucket) AS newest FROM edge_rate_buckets"})
    stats = {}
    if query.get("success"):
        results = (query.get("result") or [{}])[0].get("results") or [{}]
        stats = results[0]
    return {"unique": True, "uuid_sha256": hashlib.sha256(str(uuid).encode()).hexdigest(),
            "edge_rate_buckets": stats, "query_success": bool(query.get("success"))}


def modal_state() -> dict:
    env = dict(os.environ)
    if not env.get("MODAL_TOKEN_ID") or not env.get("MODAL_TOKEN_SECRET"):
        return {"available": False, "reason": "modal_credentials_missing"}
    apps_raw = subprocess.run(["modal", "app", "list", "--json"], capture_output=True, text=True, env=env, timeout=120)
    apps = []
    if apps_raw.returncode == 0:
        for app in json.loads(apps_raw.stdout or "[]"):
            text = json.dumps(app).lower()
            if "forge" in text:
                apps.append({k: v for k, v in app.items() if k.lower() in {"app id", "app_id", "description", "name", "state", "tasks", "created at", "stopped at"}})
    volume_raw = subprocess.run(["modal", "volume", "ls", "musitu-forge-state", "/", "--json"],
                                capture_output=True, text=True, env=env, timeout=120)
    entries = []
    if volume_raw.returncode == 0:
        for entry in json.loads(volume_raw.stdout or "[]"):
            entries.append({k: v for k, v in entry.items() if k.lower() in {"filename", "type", "size", "created/modified"}})
    return {"available": True, "app_list_rc": apps_raw.returncode, "forge_apps": apps,
            "state_volume_ls_rc": volume_raw.returncode, "state_volume_root": entries}


def public_probe() -> dict:
    request = urllib.request.Request(f"https://{HOST}/v1/health",
                                     headers={"Origin": "https://mftintelligence.com", "User-Agent": "MUSITU-FORGE-audit/1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        headers = {k.lower(): v for k, v in response.headers.items()}
    health = json.loads(body)
    return {"status": response.status, "body_sha256": hashlib.sha256(body).hexdigest(), "health": health,
            "x_musitu_edge": headers.get("x-musitu-edge"), "x_musitu_edge_version": headers.get("x-musitu-edge-version"),
            "modal_header_leak": sorted(k for k in headers if k.startswith("modal-")),
            "access_control_allow_origin": headers.get("access-control-allow-origin")}


def guarded(fn):
    try:
        return fn()
    except Exception as exc:  # report the failure class; never a credential
        return {"error": type(exc).__name__, "detail": str(exc)[:300]}


def main() -> int:
    settings = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/settings")
    bindings = safe_bindings((settings.get("result") or {}).get("bindings")) if settings.get("success") else []
    scheme = "api_token" if os.environ.get("CLOUDFLARE_API_TOKEN") else "global_key"
    verify = cf("/user/tokens/verify") if scheme == "api_token" else cf("/user")
    report = {
        "cloudflare_auth": {"scheme": scheme, "verify_success": bool(verify.get("success")),
                            "http_status": verify.get("http_status"),
                            "token_status": (verify.get("result") or {}).get("status") if scheme == "api_token" else None},
        "settings_error": None if settings.get("success") else {k: settings.get(k) for k in ("http_status", "error_excerpt", "errors")},
        "schema": "musitu.forge.evidence.live_edge_modal_audit.v1",
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "write_performed": False,
        "worker": WORKER,
        "settings_api_success": bool(settings.get("success")),
        "bindings": bindings,
        "binding_names_expected": sorted(EXPECTED_BINDINGS),
        "binding_names_match": {b["name"] for b in bindings} == EXPECTED_BINDINGS,
        "compatibility_date": (settings.get("result") or {}).get("compatibility_date"),
        "source": guarded(worker_source),
        "versions": guarded(versions_and_deployments),
        "custom_domains": guarded(custom_domains),
        "d1": guarded(d1_state),
        "modal": guarded(modal_state),
        "public_probe": guarded(public_probe),
        "production_authorized": False,
    }
    with open(os.environ.get("AUDIT_OUT", "forge-live-audit.json"), "w") as f:
        json.dump(report, f, indent=2, sort_keys=True)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
