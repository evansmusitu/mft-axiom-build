#!/usr/bin/env python3
"""Canary rollout of the hardened MUSITU FORGE edge Worker (forge-edge-v2-20261130).

Owner-authorized FORGE-only operation (2026-11-30: Worker fix, canary with rollback).
Only the musitu-forge-edge Worker is changed; bindings are inherited unchanged from
the deployed version, so no credential is read, copied or printed.

Phases (each recorded in the receipt):
  0 preconditions  sole deployed version == latest upload, exact live source and binding set
  1 upload         new version with inherited bindings (bindings_inherit=strict)
  2 smoke          old 100% / new 0%; live probes forced onto the new version with
                   Cloudflare-Workers-Version-Overrides
  3 promote        new 100%; live probes without overrides
  4 rollback drill old 100%; prove old behaviour returns; then roll forward to new 100%
Any failure before the final state restores old 100% and exits non-zero.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import json
import os
import secrets
import ssl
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
SOURCE_PATH = os.environ["FORGE_WORKER_SOURCE"]
SOURCE_SHA256 = os.environ["FORGE_WORKER_SOURCE_SHA256"]
EXPECTED_LIVE_SOURCE = "fa5c9e21800e31689c86a6059cf540a50f591318d082429b891bd91eb9dc9504"
EXPECTED_BINDINGS = ["FORGE_DB", "FORGE_EDGE_RPM_LIMIT", "FORGE_PROTOCOL_DIGEST", "MODAL_KEY", "MODAL_ORIGIN", "MODAL_SECRET"]
NEW_VERSION_LABEL = "forge-edge-v2-20261130"
DIGEST = "c9fe2c0dcbc51ed7329aeea8b8d9985c0ccfc70123ac181c755285f1a0fbf3de"
WEB = "https://mftintelligence.com"
COMPATIBILITY_DATE = "2026-09-13"
MAIN_MODULE = "forge_edge_v2.mjs"
UA = "MUSITU-FORGE-edge-canary/1 (owner-authorized)"

receipt: dict = {"schema": "musitu.forge.evidence.edge_canary_rollout.v1", "worker": WORKER, "host": HOST,
                 "new_source_sha256": SOURCE_SHA256, "phases": {}, "production_authorized": False}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def fail(code: str) -> None:
    raise RuntimeError(code)


def cf_headers() -> dict[str, str]:
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if not token:
        fail("cloudflare_api_token_missing")
    return {"Authorization": "Bearer " + token}


def cf(path: str, *, method: str = "GET", body: dict | None = None, raw_body: bytes | None = None,
       content_type: str | None = None, want_raw: bool = False):
    headers = cf_headers()
    data = raw_body
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(CF_API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read()
            if want_raw:
                return payload, response.headers.get("Content-Type", "")
            return json.loads(payload)
    except urllib.error.HTTPError as exc:
        return {"success": False, "http_status": exc.code, "error_excerpt": exc.read()[:500].decode("utf-8", "replace")}


def deployed_state() -> dict:
    versions = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?per_page=5")
    deployments = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments")
    if not versions.get("success") or not deployments.get("success"):
        fail("version_or_deployment_read_failed")
    latest = ((versions.get("result") or {}).get("items") or [{}])[0].get("id")
    current = ((deployments.get("result") or {}).get("deployments") or [{}])[0]
    return {"latest_uploaded": latest, "deployment_id": current.get("id"),
            "versions": [{"version_id": v.get("version_id"), "percentage": v.get("percentage")} for v in current.get("versions") or []]}


def binding_fingerprint(version_id: str) -> list[dict]:
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions/{version_id}")
    if not found.get("success"):
        fail("version_detail_read_failed")
    rows = []
    for item in ((found.get("result") or {}).get("resources") or {}).get("bindings") or []:
        row = {"name": item.get("name"), "type": item.get("type")}
        for key in ("id", "database_id"):
            if item.get(key) is not None:
                row[key + "_sha256"] = hashlib.sha256(str(item[key]).encode()).hexdigest()
        if item.get("type") == "plain_text" and isinstance(item.get("text"), str):
            row["value_sha256"] = hashlib.sha256(item["text"].encode()).hexdigest()
        rows.append(row)
    return sorted(rows, key=lambda r: str(r["name"]))


def live_source_sha256() -> str:
    found = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}", want_raw=True)
    if isinstance(found, dict):
        fail("live_source_read_failed")
    raw, ctype = found
    from email.parser import BytesParser
    from email.policy import default
    message = BytesParser(policy=default).parsebytes(f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw)
    parts = [part.get_payload(decode=True) or b"" for part in message.iter_parts()]
    return hashlib.sha256(max(parts, key=len)).hexdigest() if parts else ""


def deploy(split: list[tuple[str, int]], message: str) -> dict:
    body = {"strategy": "percentage", "versions": [{"version_id": v, "percentage": p} for v, p in split],
            "annotations": {"workers/message": message[:100]}}
    result = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/deployments", method="POST", body=body)
    return {"requested": body["versions"], "success": bool(result.get("success")),
            "deployment_id": (result.get("result") or {}).get("id"), "http_status": result.get("http_status"),
            "error_excerpt": result.get("error_excerpt"), "at_utc": now()}


def upload_version(source: bytes) -> dict:
    boundary = "----musitu-forge-" + uuid.uuid4().hex
    metadata = {
        "main_module": MAIN_MODULE,
        "compatibility_date": COMPATIBILITY_DATE,
        "bindings": [{"type": "inherit", "name": name} for name in EXPECTED_BINDINGS],
        "annotations": {"workers/message": "FORGE edge hardening W-01..W-08 canary (owner-authorized)",
                        "workers/tag": NEW_VERSION_LABEL},
    }
    crlf = b"\r\n"
    body = b"".join([
        b"--" + boundary.encode(), crlf,
        b'Content-Disposition: form-data; name="metadata"; filename="metadata.json"', crlf,
        b"Content-Type: application/json", crlf, crlf, json.dumps(metadata).encode(), crlf,
        b"--" + boundary.encode(), crlf,
        f'Content-Disposition: form-data; name="{MAIN_MODULE}"; filename="{MAIN_MODULE}"'.encode(), crlf,
        b"Content-Type: application/javascript+module", crlf, crlf, source, crlf,
        b"--" + boundary.encode() + b"--", crlf,
    ])
    result = cf(f"/accounts/{ACCOUNT_ID}/workers/scripts/{WORKER}/versions?bindings_inherit=strict", method="POST",
                raw_body=body, content_type="multipart/form-data; boundary=" + boundary)
    if not result.get("success"):
        fail("version_upload_failed:" + str(result.get("http_status")) + ":" + str(result.get("error_excerpt"))[:300])
    return result["result"]


def probe(method: str, path: str, *, headers: dict | None = None, body: bytes | None = None,
          override: str | None = None) -> dict:
    connection = http.client.HTTPSConnection(HOST, 443, timeout=45, context=ssl.create_default_context())
    send = {"User-Agent": UA, "Accept": "application/json"}
    send.update(headers or {})
    if override:
        send["Cloudflare-Workers-Version-Overrides"] = f'{WORKER}="{override}"'
    started = time.monotonic()
    connection.request(method, path, body=body, headers=send)
    response = connection.getresponse()
    raw = response.read(131073)
    elapsed = time.monotonic() - started
    lower = {k.lower(): v for k, v in response.getheaders()}
    connection.close()
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    return {"status": response.status, "error": parsed.get("error") if isinstance(parsed, dict) else None,
            "edge_version": lower.get("x-musitu-edge-version"), "edge_marker": lower.get("x-musitu-edge"),
            "acao": lower.get("access-control-allow-origin"), "retry_after": lower.get("retry-after"),
            "modal_headers": sorted(k for k in lower if k.startswith("modal-") or k.startswith("x-modal-")),
            "health_status": parsed.get("status") if isinstance(parsed, dict) else None,
            "production_authorized": parsed.get("production_authorized") if isinstance(parsed, dict) else None,
            "elapsed_seconds": round(elapsed, 3)}


def wait_for_version(expected_label: str | None, *, override: str | None, timeout: float = 120) -> float:
    started = time.monotonic()
    consecutive = 0
    while time.monotonic() - started < timeout:
        result = probe("GET", "/v1/health", headers={"Origin": WEB}, override=override)
        consecutive = consecutive + 1 if result["status"] == 200 and result["edge_version"] == expected_label else 0
        if consecutive >= 5:
            return round(time.monotonic() - started, 2)
        time.sleep(2)
    fail(f"version_not_serving:{expected_label}")
    return -1.0


def wait_for_minute_start() -> None:
    second = datetime.now(timezone.utc).second
    if second > 3:
        time.sleep(61 - second)


def check(results: list, name: str, outcome: dict, ok: bool) -> None:
    results.append({"case": name, "verdict": "PASS" if ok else "FAIL", **outcome})


def hardening_suite(override: str | None) -> list[dict]:
    """Live checks that distinguish forge-edge-v2 from the old Worker."""
    results: list[dict] = []
    v = NEW_VERSION_LABEL
    r = probe("GET", "/v1/health", headers={"Origin": WEB}, override=override)
    check(results, "health_ready_via_new_version", r, r["status"] == 200 and r["health_status"] == "READY"
          and r["production_authorized"] is False and r["edge_version"] == v and r["acao"] == WEB)
    check(results, "w07_no_modal_headers_on_proxied_response", r, r["modal_headers"] == [] and r["edge_marker"] == "forge-cloudflare-modal-v1")
    r = probe("OPTIONS", "/v1/field/assignments", headers={"Origin": WEB, "Access-Control-Request-Method": "GET",
              "Access-Control-Request-Headers": "authorization, content-type, x-musitu-client-protocol"}, override=override)
    check(results, "preflight_allowed_origin_204", r, r["status"] == 204 and r["acao"] == WEB and r["edge_version"] == v)
    r = probe("OPTIONS", "/v1/field/assignments", headers={"Origin": "https://attacker.example",
              "Access-Control-Request-Method": "GET"}, override=override)
    check(results, "preflight_foreign_origin_denied_without_cors", r, r["status"] == 403 and r["acao"] is None)
    r = probe("GET", "/v1/field/assignments", headers={"Origin": WEB}, override=override)
    check(results, "w08_digest_denial_readable_by_allowed_origin", r, r["status"] == 401
          and r["error"] == "protocol_digest_mismatch" and r["acao"] == WEB)
    r = probe("GET", "/v1/field/assignments", headers={"Origin": "https://attacker.example"}, override=override)
    check(results, "w08_no_cors_for_foreign_origin_on_edge_error", r, r["status"] == 401 and r["acao"] is None)
    r = probe("GET", "/v1/field/assignments", headers={"X-MUSITU-Client-Protocol": DIGEST,
              "Authorization": "Bearer " + secrets.token_urlsafe(48)}, override=override)
    check(results, "invalid_bearer_still_denied_by_backend", r, r["status"] == 401 and r["error"] == "bearer_session_unknown"
          and r["modal_headers"] == [])
    r = probe("POST", "/v1/custody/uploads", headers={"X-MUSITU-Client-Protocol": DIGEST, "Content-Type": "application/json"},
              body=b"0" * (700 * 1024), override=override)
    check(results, "w03_oversized_body_refused_at_edge", r, r["status"] == 413 and r["error"] == "request_too_large")
    r = probe("DELETE", "/v1/field/assignments", override=override)
    check(results, "method_allow_list_kept", r, r["status"] == 405)
    r = probe("GET", "/admin", override=override)
    check(results, "v1_prefix_gate_kept", r, r["status"] == 404)

    # W-01: the activation bucket (default 10/min per IP). Random credentials per request.
    wait_for_minute_start()
    statuses = []
    for _ in range(11):
        body = json.dumps({"schema": "musitu.forge.device_activation_request.v1", "protocol_digest": DIGEST,
                           "activation_code": secrets.token_urlsafe(32), "device_label": "edge-canary-probe"}).encode()
        r = probe("POST", "/v1/device/session", headers={"X-MUSITU-Client-Protocol": DIGEST, "Content-Type": "application/json",
                  "Authorization": "Bearer " + secrets.token_urlsafe(24)}, body=body, override=override)
        statuses.append((r["status"], r["error"]))
    check(results, "w01_activation_flood_cut_at_10_per_minute", {"statuses": statuses},
          all(s[0] == 401 and s[1] == "activation_code_not_authorized" for s in statuses[:10])
          and statuses[10] == (429, "edge_rate_limit_exceeded"))

    # W-02: the per-IP health bucket (default 120/min). Parallel so it fits in one minute.
    wait_for_minute_start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        flood = list(pool.map(lambda _: probe("GET", "/v1/health", override=override)["status"], range(126)))
    # Concurrent requests can observe each other's increments between the D1 upsert and
    # the read, so slightly fewer than 120 may pass; more than 120 must never pass.
    check(results, "w02_health_flood_cut_at_120_per_minute", {"ok_200": flood.count(200), "limited_429": flood.count(429),
          "other": sorted(set(flood) - {200, 429})},
          100 <= flood.count(200) <= 120 and flood.count(429) >= 6 and set(flood) <= {200, 429})
    return results


def old_behaviour_suite(override: str | None) -> list[dict]:
    results: list[dict] = []
    r = probe("GET", "/v1/health", headers={"Origin": WEB}, override=override)
    check(results, "old_version_health_ready", r, r["status"] == 200 and r["health_status"] == "READY" and r["edge_version"] is None)
    r = probe("GET", "/v1/field/assignments", headers={"Origin": WEB}, override=override)
    check(results, "old_version_digest_denial_has_no_edge_cors", r, r["status"] == 401 and r["acao"] is None and r["edge_version"] is None)
    return results


def main() -> int:
    exit_code = 1
    old = new = None
    try:
        source = open(SOURCE_PATH, "rb").read()
        if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
            fail("new_source_sha256_mismatch")
        state = deployed_state()
        receipt["phases"]["0_preconditions"] = state
        if len(state["versions"]) != 1 or state["versions"][0]["percentage"] != 100:
            fail("not_a_single_version_deployment")
        old = state["versions"][0]["version_id"]
        if state["latest_uploaded"] != old:
            fail("latest_upload_is_not_the_deployed_version")
        live = live_source_sha256()
        receipt["phases"]["0_preconditions"]["live_source_sha256"] = live
        if live != EXPECTED_LIVE_SOURCE:
            fail("live_source_changed_since_audit")
        old_bindings = binding_fingerprint(old)
        if [b["name"] for b in old_bindings] != EXPECTED_BINDINGS:
            fail("live_binding_set_changed")
        receipt["phases"]["0_preconditions"]["old_version_id"] = old
        receipt["phases"]["0_preconditions"]["old_binding_fingerprint"] = old_bindings

        uploaded = upload_version(source)
        new = uploaded.get("id")
        new_bindings = binding_fingerprint(new)
        receipt["phases"]["1_upload"] = {"new_version_id": new, "number": uploaded.get("number"),
                                         "bindings_identical_to_deployed": new_bindings == old_bindings, "at_utc": now()}
        if new_bindings != old_bindings:
            fail("inherited_bindings_differ")

        staged = deploy([(old, 100), (new, 0)], "FORGE edge v2 smoke: new version at 0%")
        if not staged["success"]:
            receipt["phases"]["2_smoke_zero_percent_attempt"] = staged
            staged = deploy([(old, 99), (new, 1)], "FORGE edge v2 smoke: new version at 1% (0% refused)")
        receipt["phases"]["2_smoke"] = {"deployment": staged}
        if not staged["success"]:
            fail("smoke_deployment_failed")
        receipt["phases"]["2_smoke"]["override_propagation_seconds"] = wait_for_version(NEW_VERSION_LABEL, override=new)
        receipt["phases"]["2_smoke"]["stable_traffic_still_old"] = old_behaviour_suite(None)
        smoke = hardening_suite(new)
        receipt["phases"]["2_smoke"]["hardening_suite"] = smoke
        if any(c["verdict"] != "PASS" for c in smoke + receipt["phases"]["2_smoke"]["stable_traffic_still_old"]):
            fail("smoke_suite_failed")

        promoted = deploy([(new, 100)], "FORGE edge v2 promoted to 100%")
        receipt["phases"]["3_promote"] = {"deployment": promoted}
        if not promoted["success"]:
            fail("promotion_failed")
        receipt["phases"]["3_promote"]["propagation_seconds"] = wait_for_version(NEW_VERSION_LABEL, override=None)
        time.sleep(62)  # let the smoke-test rate buckets expire before re-running the suite
        live_suite = hardening_suite(None)
        receipt["phases"]["3_promote"]["hardening_suite"] = live_suite
        if any(c["verdict"] != "PASS" for c in live_suite):
            fail("post_promotion_suite_failed")

        rolled_back = deploy([(old, 100)], "FORGE edge rollback drill: old version 100%")
        receipt["phases"]["4_rollback_drill"] = {"rollback": rolled_back}
        if not rolled_back["success"]:
            fail("rollback_drill_deploy_failed")
        receipt["phases"]["4_rollback_drill"]["rollback_propagation_seconds"] = wait_for_version(None, override=None)
        receipt["phases"]["4_rollback_drill"]["old_behaviour"] = old_behaviour_suite(None)
        forward = deploy([(new, 100)], "FORGE edge v2 roll-forward after rollback drill")
        receipt["phases"]["4_rollback_drill"]["roll_forward"] = forward
        if not forward["success"]:
            fail("roll_forward_failed")
        receipt["phases"]["4_rollback_drill"]["roll_forward_propagation_seconds"] = wait_for_version(NEW_VERSION_LABEL, override=None)
        if any(c["verdict"] != "PASS" for c in receipt["phases"]["4_rollback_drill"]["old_behaviour"]):
            fail("rollback_drill_behaviour_failed")
        final = deployed_state()
        receipt["final_deployment"] = final
        if final["versions"] != [{"version_id": new, "percentage": 100}]:
            fail("final_state_unexpected")
        receipt["result"] = "PASS"
        exit_code = 0
    except Exception as exc:  # restore the known-good version on any failure
        receipt["result"] = "FAIL"
        receipt["failure"] = str(exc)[:500]
        if old:
            receipt["automatic_restore"] = deploy([(old, 100)], "FORGE edge canary failure: restore previous version")
            try:
                receipt["automatic_restore"]["final_state"] = deployed_state()
            except Exception as read_error:
                receipt["automatic_restore"]["final_state_error"] = str(read_error)[:200]
    receipt["finished_utc"] = now()
    out = os.environ.get("CANARY_OUT", "forge-edge-canary.json")
    with open(out, "w") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
    print(json.dumps({"result": receipt["result"], "failure": receipt.get("failure"),
                      "old": old, "new": new, "final": receipt.get("final_deployment")}, indent=2))
    return exit_code


if __name__ == "__main__":
    receipt["started_utc"] = now()
    sys.exit(main())
