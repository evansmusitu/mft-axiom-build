#!/usr/bin/env python3
"""Authenticated end-to-end qualification of https://forge.mftintelligence.com.

Every request goes through the production custom domain and the hardened edge
Worker, pinned with a version override to a 0%-traffic canary Worker version whose
Modal origin is the isolated e2e canary backend. Identities are synthetic
qualification identities in an isolated volume; nothing is field evidence.

  --phase pre   activation, signed assignments/status, custody upload with resume,
                tamper, cross-technician and idempotency checks, unconfigured gates
  --phase post  after a full backend app restart: persistence of sessions and the
                sealed receipt, device revocation, partner-revocation propagation
Secrets (activation codes, bearer tokens) live only in memory and in a 0600 state
file under RUNNER_TEMP; they are never printed or uploaded.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import ssl
import struct
import sys
import time
import zlib
from datetime import datetime, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HOST = os.environ.get("FORGE_EDGE_HOST", "forge.mftintelligence.com")
WORKER = os.environ.get("FORGE_WORKER_NAME", "musitu-forge-edge")
OVERRIDE = os.environ["FORGE_CANARY_WORKER_VERSION"]
DIGEST = "c9fe2c0dcbc51ed7329aeea8b8d9985c0ccfc70123ac181c755285f1a0fbf3de"
WEB = "https://mftintelligence.com"
CHUNK = 512 * 1024
EDGE_VERSION = "forge-edge-v2-20261130"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


LOCAL_BASE = os.environ.get("FORGE_E2E_LOCAL_BASE", "")  # e.g. 127.0.0.1:8799 for offline rehearsal only


class Edge:
    def request(self, method, path, *, token=None, body=None, headers=None, digest=True, origin=None):
        send = {"User-Agent": "MUSITU-FORGE-e2e-qualification/1", "Accept": "application/json",
                "Cloudflare-Workers-Version-Overrides": f'{WORKER}="{OVERRIDE}"'}
        if digest:
            send["X-MUSITU-Client-Protocol"] = DIGEST
        if token:
            send["Authorization"] = "Bearer " + token
        if origin:
            send["Origin"] = origin
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            send["Content-Type"] = "application/json"
        send.update(headers or {})
        if LOCAL_BASE:
            host, port = LOCAL_BASE.rsplit(":", 1)
            connection = http.client.HTTPConnection(host, int(port), timeout=120)
        else:
            connection = http.client.HTTPSConnection(HOST, 443, timeout=120, context=ssl.create_default_context())
        connection.request(method, path, body=body, headers=send)
        response = connection.getresponse()
        raw = response.read()
        lower = {k.lower(): v for k, v in response.getheaders()}
        connection.close()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        return response.status, parsed, lower


class Recorder:
    def __init__(self):
        self.cases = []

    def check(self, name, ok, **observed):
        self.cases.append({"case": name, "verdict": "PASS" if ok else "FAIL", **observed})
        print(("PASS " if ok else "FAIL ") + name, flush=True)
        return ok


def verify_envelope(envelope: dict, keys: dict, *, payload_field: str = "payload") -> bool:
    signature = envelope.get("signature") or {}
    key = keys.get(signature.get("key_id"))
    if not key or signature.get("algorithm") != "Ed25519":
        return False
    try:
        key.verify(base64.b64decode(signature.get("value_base64", "")), canonical(envelope[payload_field]))
        return True
    except (InvalidSignature, ValueError, KeyError):
        return False


def png_pattern(width: int, height: int, seed: bytes) -> bytes:
    rows, counter, stream = [], 0, b""
    need = width * 3
    for _ in range(height):
        while len(stream) < need:
            stream += hashlib.sha256(seed + counter.to_bytes(8, "big")).digest()
            counter += 1
        rows.append(b"\x00" + stream[:need])
        stream = stream[need:]

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows), 1)) + chunk(b"IEND", b"")


def build_manifest(*, evidence_id, assignment, asset: bytes, media_kind, phase, view, original_name, extra=None):
    asset_sha = sha(asset)
    privacy = {"schema": "musitu.forge.client_privacy_review.v1", "status": "APPROVED", "reviewed_at": now_z(),
               "human_review_confirmed": True}
    if media_kind == "image":
        privacy.update({"review_method": "HUMAN_IMAGE_REVIEW_WITH_MANUAL_REDACTION", "metadata_reencoded": True,
                        "sanitized_sha256": asset_sha, "pixel_redaction_applied": False})
    else:
        privacy.update({"review_method": "HUMAN_FULL_CLIP_CONFIRMATION", "reviewer_asserted_no_sensitive_content": True,
                        "metadata_reencoded": False})
    candidate = {"schema": "musitu.forge.client.local_evidence_candidate.v1", "custody_status": "LOCAL_UNSEALED",
                 "evidence_id": evidence_id, "assignment": assignment, "asset_sha256": asset_sha,
                 "byte_length": len(asset), "original_name": original_name, "media_kind": media_kind, "phase": phase,
                 "view": view, "captured_at": now_z(), "permission_confirmed": True, "safety_confirmed": True,
                 "qualified_technician_confirmed": False, "deenergized_confirmed": False, "privacy_review": privacy,
                 **(extra or {})}
    manifest = {**candidate, "envelope_sha256": sha(canonical(candidate)),
                "queue_schema": "musitu.forge.encrypted_offline_queue.v1", "client_extensions": {}}
    manifest_sha = sha(canonical(manifest))
    return {**manifest, "manifest_sha256": manifest_sha}


def initiate_body(manifest: dict) -> dict:
    count = (manifest["byte_length"] + CHUNK - 1) // CHUNK
    return {"schema": "musitu.forge.custody_upload_intent.v1", "manifest": manifest,
            "manifest_sha256": manifest["manifest_sha256"], "chunk_size": CHUNK, "chunk_count": count}


def commit_body(manifest: dict, **override) -> dict:
    body = {"schema": "musitu.forge.custody_commit_request.v1", "evidence_id": manifest["evidence_id"],
            "asset_sha256": manifest["asset_sha256"], "envelope_sha256": manifest["envelope_sha256"],
            "manifest_sha256": manifest["manifest_sha256"]}
    body.update(override)
    return body


def put_chunk(edge, token, session_id, index, data, chunk_sha=None):
    return edge.request("PUT", f"/v1/custody/uploads/{session_id}/chunks/{index}", token=token, body=data,
                        headers={"Content-Type": "application/octet-stream",
                                 "X-MUSITU-Chunk-SHA256": chunk_sha or sha(data)})


def phase_pre(edge, rec, ctx):
    keys = ctx["keys"]
    status, body, headers = edge.request("GET", "/v1/health", digest=False, origin=WEB)
    rec.check("routing_through_hardened_edge_to_canary_backend", status == 200 and body.get("status") == "READY"
              and headers.get("x-musitu-edge-version") == EDGE_VERSION and body.get("production_authorized") is False,
              status=status, edge_version=headers.get("x-musitu-edge-version"))
    status, _, headers = edge.request("OPTIONS", "/v1/custody/uploads", digest=False, origin=WEB,
                                      headers={"Access-Control-Request-Method": "POST",
                                               "Access-Control-Request-Headers": "authorization, content-type, x-musitu-client-protocol"})
    rec.check("cors_preflight_upload_initiate", status == 204 and headers.get("access-control-allow-origin") == WEB, status=status)
    status, _, headers = edge.request("OPTIONS", "/v1/custody/uploads/x/chunks/0", digest=False, origin=WEB,
                                      headers={"Access-Control-Request-Method": "PUT",
                                               "Access-Control-Request-Headers": "authorization, content-type, x-musitu-chunk-sha256, x-musitu-client-protocol"})
    rec.check("cors_preflight_chunk_put", status == 204 and "x-musitu-chunk-sha256" in headers.get("access-control-allow-headers", ""), status=status)

    sessions = {}
    for label in ("a", "b"):
        attempts = 0
        while True:
            attempts += 1
            status, body, _ = edge.request("POST", "/v1/device/session", body={
                "schema": "musitu.forge.device_activation_request.v1", "protocol_digest": DIGEST,
                "activation_code": ctx["codes"][label], "device_label": f"e2e-qualification-device-{label}"})
            # Until the override reaches every edge location, a request can still land on the
            # stable version, whose pilot backend has no registry entry for this code.
            if label == "a" and status == 401 and (body or {}).get("error") == "activation_code_not_authorized" and attempts < 6:
                time.sleep(10)
                continue
            break
        ok = status == 201 and body.get("schema") == "musitu.forge.device_session.v1" and body.get("technician_id") == ctx["techs"][label]
        rec.check(f"activation_issues_session_{label}", ok, status=status, attempts=attempts,
                  technician_id=(body or {}).get("technician_id"))
        sessions[label] = body["access_token"] if ok else ""
    ctx["tokens"] = sessions
    status, body, _ = edge.request("POST", "/v1/device/session", body={
        "schema": "musitu.forge.device_activation_request.v1", "protocol_digest": DIGEST,
        "activation_code": ctx["codes"]["a"], "device_label": "replay"})
    rec.check("activation_code_is_one_time", status == 401 and (body or {}).get("error") == "activation_code_already_used",
              status=status, error=(body or {}).get("error"))
    status, body, _ = edge.request("GET", "/v1/field/assignments", token=sessions["a"], digest=False)
    rec.check("protocol_digest_required_even_with_valid_bearer", status == 401 and (body or {}).get("error") == "protocol_digest_mismatch", status=status)

    status, batch, _ = edge.request("GET", "/v1/field/assignments", token=sessions["a"])
    envelopes = (batch or {}).get("assignments") or []
    ok = status == 200 and len(envelopes) == 1 and verify_envelope(envelopes[0], keys["assignment"]) \
        and envelopes[0]["payload"].get("assignment_id") == ctx["assignments"]["a"] \
        and envelopes[0]["signature"]["key_id"] == "forge-assignment-e2e-canary-v1"
    rec.check("signed_assignment_verified_with_canary_assignment_key", ok, status=status, count=len(envelopes))
    assignment_a = envelopes[0]["payload"] if ok else {}
    if ok:
        forged = json.loads(json.dumps(envelopes[0]))
        forged["payload"]["site_id"] = "forged-site"
        rec.check("tampered_assignment_fails_signature_verification", not verify_envelope(forged, keys["assignment"]))
    status, batch_b, _ = edge.request("GET", "/v1/field/assignments", token=sessions["b"])
    assignment_b = ((batch_b or {}).get("assignments") or [{}])[0].get("payload", {})
    rec.check("technician_b_sees_only_its_own_assignment", status == 200 and len((batch_b or {}).get("assignments") or []) == 1
              and assignment_b.get("assignment_id") == ctx["assignments"]["b"], status=status)

    status, signed, _ = edge.request("GET", f"/v1/field/authority-status?assignment_id={ctx['assignments']['a']}", token=sessions["a"])
    payload = (signed or {}).get("payload") or {}
    rec.check("signed_authority_status_active", status == 200 and verify_envelope(signed or {}, keys["assignment"])
              and payload.get("partner_active") and payload.get("technician_active") and payload.get("assignment_active"), status=status)
    status, body, _ = edge.request("GET", f"/v1/field/authority-status?technician_id={ctx['techs']['a']}&assignment_id={ctx['assignments']['a']}",
                                   token=sessions["b"])
    rec.check("cross_technician_authority_status_denied", status == 401 and (body or {}).get("error") == "technician_session_mismatch",
              status=status, error=(body or {}).get("error"))

    image = png_pattern(640, 640, ctx["run_id"].encode())
    manifest = build_manifest(evidence_id=f"qual-e2e-{ctx['run_id']}-image-a", assignment=assignment_a, asset=image,
                              media_kind="image", phase="healthy", view="full_equipment", original_name="qualification-pattern.png")
    ctx["image_manifest"] = manifest
    broken = dict(manifest)
    broken["manifest_sha256"] = "0" * 64
    status, body, _ = edge.request("POST", "/v1/custody/uploads", token=sessions["a"], body=initiate_body(broken))
    rec.check("tampered_manifest_digest_rejected", status == 400 and (body or {}).get("error") in {"manifest_sha256_duplicate_mismatch", "manifest_sha256_mismatch"},
              status=status, error=(body or {}).get("error"))
    status, session, _ = edge.request("POST", "/v1/custody/uploads", token=sessions["a"], body=initiate_body(manifest))
    chunks = [image[i:i + CHUNK] for i in range(0, len(image), CHUNK)]
    rec.check("upload_initiated_multi_chunk", status == 201 and (session or {}).get("chunk_count") == len(chunks) == 3
              and (session or {}).get("next_chunk_index") == 0, status=status, chunks=len(chunks), bytes=len(image),
              error=(session or {}).get("error"))
    sid = (session or {}).get("session_id", "")
    ctx["image_session_id"] = sid
    status, body, _ = put_chunk(edge, sessions["a"], sid, 0, chunks[0])
    rec.check("chunk_0_accepted", status == 204, status=status, error=(body or {}).get("error"))
    status, _, _ = put_chunk(edge, sessions["a"], sid, 0, chunks[0])
    rec.check("chunk_retry_is_idempotent", status == 204, status=status)
    status, body, _ = put_chunk(edge, sessions["a"], sid, 2, chunks[2])
    rec.check("out_of_order_chunk_rejected", status == 400 and (body or {}).get("error") == "chunk_index_not_next", status=status)
    status, body, _ = put_chunk(edge, sessions["a"], sid, 1, chunks[1], chunk_sha="f" * 64)
    rec.check("chunk_integrity_mismatch_rejected", status == 400 and (body or {}).get("error") == "chunk_sha256_mismatch", status=status)
    status, resumed, _ = edge.request("GET", f"/v1/custody/uploads/{sid}", token=sessions["a"])
    rec.check("resume_reports_server_cursor", status == 200 and (resumed or {}).get("next_chunk_index") == 1, status=status,
              next_chunk_index=(resumed or {}).get("next_chunk_index"))
    status, body, _ = edge.request("GET", f"/v1/custody/uploads/{sid}", token=sessions["b"])
    rec.check("cross_technician_resume_denied", status == 401 and (body or {}).get("error") == "upload_session_technician_mismatch",
              status=status, error=(body or {}).get("error"))
    status, body, _ = put_chunk(edge, sessions["b"], sid, 1, chunks[1])
    rec.check("cross_technician_chunk_write_denied", status == 401, status=status, error=(body or {}).get("error"))
    for index in (1, 2):
        status, _, _ = put_chunk(edge, sessions["a"], sid, index, chunks[index])
        rec.check(f"chunk_{index}_accepted", status == 204, status=status)
    status, body, _ = edge.request("POST", f"/v1/custody/uploads/{sid}/commit", token=sessions["a"],
                                   body=commit_body(manifest, asset_sha256="e" * 64))
    rec.check("commit_binding_mismatch_rejected", status == 400 and (body or {}).get("error") == "commit_asset_sha256_mismatch", status=status)
    status, receipt, _ = edge.request("POST", f"/v1/custody/uploads/{sid}/commit", token=sessions["a"], body=commit_body(manifest))
    inner = (receipt or {}).get("receipt") or {}
    envelope = {"signature": (receipt or {}).get("signature"), "payload": inner}
    ok = status == 201 and (receipt or {}).get("schema") == "musitu.forge.signed_custody_receipt.v1" \
        and verify_envelope(envelope, keys["receipt"]) and inner.get("custody_status") == "SERVER_SEALED" \
        and all(inner.get(k) == manifest[k] for k in ("evidence_id", "asset_sha256", "envelope_sha256", "manifest_sha256"))
    rec.check("signed_custody_receipt_verified_server_sealed", ok, status=status, receipt_id=inner.get("receipt_id"),
              error=(receipt or {}).get("error"))
    ctx["receipt"] = receipt
    status, again, _ = edge.request("POST", f"/v1/custody/uploads/{sid}/commit", token=sessions["a"], body=commit_body(manifest))
    rec.check("commit_retry_returns_identical_receipt", status == 201 and again == receipt, status=status)

    video = hashlib.sha256(b"synthetic-video-bytes").digest() * 512
    plan = {"schema": "musitu.forge.video_sequence_plan.v1", "protocol_digest": DIGEST, "phase": "fault", "view": "fault_video",
            "source_media_kind": "video", "derived_media_kind": "video_frame", "derivation_status": "SERVER_DERIVATION_REQUIRED",
            "required_frame_count": 4, "minimum_duration_seconds": 10.0, "sample_offsets_seconds": [1.25, 3.75, 6.25, 8.75]}
    plan["plan_sha256"] = sha(canonical(plan))
    vmanifest = build_manifest(evidence_id=f"qual-e2e-{ctx['run_id']}-video-b", assignment=assignment_b, asset=video,
                               media_kind="video", phase="fault", view="fault_video", original_name="qualification.mp4",
                               extra={"video_sequence_plan": plan})
    status, vsession, _ = edge.request("POST", "/v1/custody/uploads", token=sessions["b"], body=initiate_body(vmanifest))
    vsid = (vsession or {}).get("session_id", "")
    put_status, _, _ = put_chunk(edge, sessions["b"], vsid, 0, video)
    status, body, _ = edge.request("POST", f"/v1/custody/uploads/{vsid}/commit", token=sessions["b"], body=commit_body(vmanifest))
    rec.check("raw_video_not_sealed_without_qualified_derivation_runtime", put_status == 204 and status == 425
              and (body or {}).get("error") == "video_derivation_runtime_not_qualified", status=status, error=(body or {}).get("error"))

    status, body, _ = edge.request("POST", "/v1/field/dataset/admit", token=sessions["a"], body={
        "schema": "musitu.forge.field_dataset_admission_request.v1", "evidence_id": manifest["evidence_id"]})
    rec.check("field_dataset_admission_unconfigured_fails_closed", status == 503 and (body or {}).get("error") == "field_dataset_admission_not_configured", status=status)
    status, body, _ = edge.request("POST", "/v1/field/fault-episodes", token=sessions["a"], body={"schema": "musitu.forge.fault_episode_submission.v1"})
    rec.check("fault_episode_submission_unconfigured_fails_closed", status == 503 and (body or {}).get("error") == "fault_episode_submission_not_configured", status=status)
    status, signed, _ = edge.request("GET", "/v1/field/review-status", token=sessions["a"])
    rec.check("review_status_signed_and_reports_unconfigured", status == 200 and verify_envelope(signed or {}, keys["receipt"])
              and ((signed or {}).get("payload") or {}).get("expert_review_authority_configured") is False, status=status)


def phase_post(edge, rec, ctx):
    keys, sessions, manifest, sid = ctx["keys"], ctx["tokens"], ctx["image_manifest"], ctx["image_session_id"]
    status, batch, _ = edge.request("GET", "/v1/field/assignments", token=sessions["b"])
    envelopes = (batch or {}).get("assignments") or []
    rec.check("session_persists_across_backend_restart", status == 200 and len(envelopes) == 1
              and verify_envelope(envelopes[0], keys["assignment"]), status=status)
    status, again, _ = edge.request("POST", f"/v1/custody/uploads/{sid}/commit", token=sessions["a"], body=commit_body(manifest))
    rec.check("sealed_receipt_persists_across_backend_restart", status == 201 and again == ctx["receipt"], status=status)
    status, _, _ = edge.request("POST", "/v1/device/session/revoke", token=sessions["a"])
    rec.check("device_logout_revokes_session", status == 204, status=status)
    status, body, _ = edge.request("GET", "/v1/field/assignments", token=sessions["a"])
    rec.check("revoked_session_denied", status == 401, status=status, error=(body or {}).get("error"))
    status, body, _ = edge.request("POST", f"/v1/custody/uploads/{sid}/commit", token=sessions["a"], body=commit_body(manifest))
    rec.check("revoked_session_cannot_reach_custody", status == 401, status=status, error=(body or {}).get("error"))


def phase_after_partner_revocation(edge, rec, ctx):
    keys, sessions = ctx["keys"], ctx["tokens"]
    status, body, _ = edge.request("GET", "/v1/field/assignments", token=sessions["b"])
    rec.check("partner_revocation_denies_active_session", status == 401, status=status, error=(body or {}).get("error"))
    status, signed, _ = edge.request("GET", f"/v1/field/authority-status?assignment_id={ctx['assignments']['b']}", token=sessions["b"])
    payload = (signed or {}).get("payload") or {}
    rec.check("signed_status_reports_revoked_authority", status == 200 and verify_envelope(signed or {}, keys["assignment"])
              and payload.get("partner_active") is False and payload.get("assignment_active") is False, status=status)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["pre", "post", "revoked"], required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    probe = json.load(open(os.environ["FORGE_E2E_PROBE_JSON"]))
    keys = {name: {probe[f"{name}_authority"]["key_id"]: Ed25519PublicKey.from_public_bytes(
        base64.b64decode(probe[f"{name}_authority"]["public_key_base64"]))} for name in ("assignment", "receipt")}
    if os.path.exists(args.state):
        ctx = json.load(open(args.state))
    else:
        ctx = {"run_id": os.environ["GITHUB_RUN_ID"],
               "codes": {"a": os.environ["FORGE_E2E_CODE_A"], "b": os.environ["FORGE_E2E_CODE_B"]},
               "techs": {"a": "qual-tech-a", "b": "qual-tech-b"},
               "assignments": {"a": "qual-assign-a", "b": "qual-assign-b"}}
    ctx["keys"] = keys
    edge, rec = Edge(), Recorder()
    {"pre": phase_pre, "post": phase_post, "revoked": phase_after_partner_revocation}[args.phase](edge, rec, ctx)
    ctx.pop("keys")
    fd = os.open(args.state, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(ctx, handle)
    report = {"phase": args.phase, "observed_at_utc": now_z(), "cases": rec.cases,
              "passed": sum(c["verdict"] == "PASS" for c in rec.cases), "total": len(rec.cases)}
    with open(args.report, "w") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    print(json.dumps({"phase": args.phase, "passed": report["passed"], "total": report["total"]}))
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
