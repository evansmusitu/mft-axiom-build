"""Verify the exact 167-file Studio source candidate without network or execution."""
import hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[3]
manifest=json.loads(Path(__file__).with_name("SOURCE_SHA256.json").read_text())
fail=[]
for name,digest in manifest.items():
    p=root/name
    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest: fail.append(name)
if fail: raise SystemExit("MISMATCH: "+", ".join(fail))
print(f"Verified {len(manifest)} source files; no release authority conferred.")
