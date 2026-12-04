# FORGE private hosted qualification — 2026-12-01

Status: **DISABLED HOSTING VERIFIED; NOT RELEASED; NO ADMISSION.**

Scope: owner-authorized isolated Cloudflare Worker and dedicated Neon branch, no unrelated products, no main merge, no independent reviewer, no distribution. Existing Cloudflare token used inside Actions; no plaintext credentials in evidence.

## Immutable evidence
| Check | Run | Result |
|---|---|---|
| Actual restricted Neon authentication and denied unauthorized operations | [46615322732 attempt 2](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46615322732/attempts/2) | PASS |
| Disabled database binding | [46616083437](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46616083437) | PASS |
| Initial route-less deployment readback | [46616578103](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46616578103) | PASS |
| Owner binding names and secret types | [46620987514](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46620987514) | Four secret bindings present; format not inspectable in metadata |
| Rate-limiter version upload | [46621185803](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46621185803) | PASS |
| Exact deployment and hostname | [46621902901](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46621902901) | Provider HTTP 200 + readback PASS; immediate ingress check not yet qualified |
| DNS, TLS 1.3, four disabled routes | [46622154869](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46622154869) | PASS |
| First hosted zero-traffic proof | [46622546526](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46622546526) | 503; restored original |
| Authenticated hosted proof | [46622878362](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46622878362) | key_format denial; restored original |
| Isolated field-by-field proof | [46623200940](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46623200940) | Key ID, public JSON, matching ID and Ed25519 public key PASS; hosted private PEM parse FAIL; no signature or tamper proof. Rate binding callable but 31 calls allowed, no rejection observed. Restored original |

Worker b8936a397e964b7ab97ca3a7222a9333, active intended version 1ba66c26-a809-4300-8b9b-def738f795dd. Origin https://forge-admission.mftintelligence.com. FORGE_STAGE_ENABLED, FORGE_STAGE_ARTIFACT_ENABLED and FORGE_STAGE_REVIEW_ENABLED remain false. No diagnostic binding in intended active version. Expiring proof versions used 0% normal traffic and were removed from active deployment. Historical versions remain in provider history. Owner secrets inherited without disclosure.

Neon project twilight-recipe-57687554 branch br-small-math-b559obga DB musitu_forge_private_admission, role store_forge_host_login restored NOLOGIN. Enabled enrollments 0; admissions 0. Cloned store DB CONNECT denied; provider reserved postgres and template1 have PUBLIC CONNECT privileges; full cross-database isolation not certified. Temporary qualification login had bounded expiry. GitHub environment forge-private-credential-transfer retains owner-supplied DB secret; no temporary write workflow retained in integration head.

FORGE main protected at 19ceb4563e35c4775c2a63708e864d93f05b609f; no successful eligible build at this exact commit. PR #1 (ada9ba523e3d0ae2778ce7f6be70aa903bfca73c) records known backend runtime and custody defects, not merged. PR #2 (2b1f485a84818c6336638bc145c6d05abf54aba2) remains draft; no genuine main admission workflow run. No synthetic artifact/receipt used.

## Open gates
1. Owner correct or re-provision the Ed25519 private PEM (if generating new key, update public map and ID as well); confirm hosted actual signature and tamper rejection. A failed parse is not proof of why the value is invalid.
2. Demonstrate hosted rate denial and live authentication denial/replay checks; provider limiter is eventually consistent and not an authoritative strict quota. Keep durable quotas and test strict requirements separately.
3. Repair and qualify product code under protected main without bypass; prove successful package provenance.
4. Only then enable the narrow metadata service/enrollment, exchange genuine protected-main OIDC assertion, submit and read persistent pending receipt. Artifact upload and review remain disabled until authorized.
5. Retire temporary Actions credential from environment after its last necessary test; owner custody/recovery and reserved DB scope still need resolution before wider operation.

## Owner correction retest — 2026-12-01 11:00 UTC

Owner corrected secret. First verification [46631502931](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46631502931) found inherited expired diagnostic bindings in dashboard-created version d71de6b4-caa0-48c2-ace0-344d812d141c; [46631683369](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46631683369) confirmed binding metadata. Rebuilt exact qualified bundle SHA256 e67dcc49c6b61ef3919ad19fc63ce87bb1f1fb1e3f359d8d44c55c7f6e4befcd and inherited four owner secrets without disclosure. [46631846619](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46631846619) confirms disabled version 7c1c6d80-a7a0-4afb-b0fc-6a6d7090b45c deployed, no diagnostic bindings. [46632069080](https://github.com/evansmusitu/mft-axiom-build/actions/runs/46632069080) confirms actual hosted private/public PEM validity, matching ID, real Ed25519 signature and tamper rejection; 31 limiter calls accepted then rejection observed. The provider limiter is eventually consistent, not a strict global quota. Zero-traffic proof version 75014fe4-1b42-4bd9-b31d-d339696429dc removed from active traffic; exact disabled version restored. Historical proof versions remain in Cloudflare history with expired authorization. No actual token issuance or admission, no DB login enabled for this proof. Private-key correction and hosted signature gate supersede the prior failure; genuine hosted identity/replay, strict durable quotas, eligible protected-main package, and receipt remain outstanding. Do not edit secrets using a historical diagnostic version.
