#!/usr/bin/env python3
"""Retire Modal proxy tokens minted by superseded FORGE edge re-baselines.

Each window in FORGE_RETIRE_WINDOWS is the exact start/finish of one re-baseline run
recorded in its receipt; that run minted exactly one pilot proxy token, bound only to a
Worker version that is no longer deployed. A token is deleted only when exactly one
token in the whole workspace was created inside its window, so tokens owned by any other
product or person are never touched. Prints counts, windows and sha256 prefixes of token
IDs only; never a token ID or secret.

Usage: FORGE_RETIRE_WINDOWS='[["label","start-iso","end-iso"], ...]' retire_proxy_tokens.py REPORT_JSON
"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime

import modal


def tag(token_id: str) -> str:
    return hashlib.sha256(token_id.encode()).hexdigest()[:12]


def main() -> int:
    report_path = sys.argv[1]
    windows = json.loads(os.environ["FORGE_RETIRE_WINDOWS"])
    manager = modal.Workspace.from_context().proxy_tokens
    tokens = manager.list()
    report = {"schema": "musitu.forge.evidence.proxy_token_retirement.v1", "tokens_before": len(tokens), "windows": []}
    for label, start_text, end_text in windows:
        start, end = datetime.fromisoformat(start_text), datetime.fromisoformat(end_text)
        if not start.tzinfo or not end.tzinfo or end <= start or (end - start).total_seconds() > 600:
            raise SystemExit(f"window_invalid:{label}")
        inside = [t for t in tokens if start <= t.created_at <= end]
        row = {"label": label, "window": [start.isoformat(), end.isoformat()], "tokens_in_window": len(inside), "retired": False}
        if len(inside) == 1:
            done = subprocess.run(["modal", "workspace", "proxy-tokens", "delete", "-y", inside[0].token_id],
                                  capture_output=True, text=True, timeout=120)
            row.update({"retired": done.returncode == 0, "token_tag_prefix": tag(inside[0].token_id),
                        "created_at": inside[0].created_at.isoformat()})
        else:
            row["reason"] = "not_exactly_one_token_in_window"
        report["windows"].append(row)
    report["tokens_after"] = len(manager.list())
    with open(report_path, "w") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if all(w["retired"] for w in report["windows"]) else 1


if __name__ == "__main__":
    sys.exit(main())
