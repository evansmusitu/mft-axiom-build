# MUSITU Store V2 commercial integration execution ledger

Date: 2026-12-01. Phase 1 RUNNING; phases 2–10 NOT QUALIFIED. Production release DENIED. FORGE admission BLOCKED. Scope: public source and non-secret historical evidence only.

## Verified source and isolation

Main pinned at c3c5aaab90e94f1ca84ac9903f9d481c23c4f350. Isolated integration branch `integration/musitu-store-v2-commercial-20261201`. First source commit ceb5cd046461300eef56ce42278388bf4022a23c; GitHub compare reports 289 changes only under store/ and evidence/musitu-store/. Main ruleset 27611672 active, no bypass actors, review/signature/linear history/status/CodeQL requirements preserved. No historical production workflow imported. PR32 exact core and phase1 subtrees used as a scope-limited source import; not a historical ancestry merge. PR27 diverged from main by 1064 ahead/650 behind and contains unrelated Chemistry history. PR32 descends from PR27 by 123 commits.

## PR disposition (provisional, all original PRs remain open/draft)

| PR | Verified head | Current disposition |
|---|---|---|
| 17 | f61a2b5511b484e389b2672d17bc9da7f69fe12d | Import independent carrier contract and tests; obsolete production trigger changes not restored; preflight integration pending |
| 18 | 6399d1b313107e185f0faed61303b480f616f219 | Historical release guard retained as requirement; archival workflow/test audit pending |
| 19 | b1aa7c61fc094c6a15d645eb06908c39862e25d1 | Same; native/carrier historical workflow kept inactive |
| 20 | 629c7e0ce7bc7e82e840ba73ce01977934480981 | Same; historical hotfix workflow kept inactive |
| 21 | 1fdc3d37b63eeff47051400b5c584350ee5e3fe0 | Core source carried through PR32; ancestry and CI qualification pending |
| 22 | c22ae0e6b4376d988baa1441b9655ebca45816dc | Android source carried through PR32; qualification pending |
| 23 | 8c00ced7e196fcb863fbea5bb6df16dbaff99adc | APK qualification source carried through PR32; qualification pending |
| 24 | 651bb88c6da8edc80b9853754b38f67180cbdc64 | API24 source carried through PR32; qualification pending |
| 25 | 111a5f805b5d6619984c5504aeee134bf00ca25c | API26 source carried through PR32; qualification pending |
| 26 | dd65620463d834729ecd1db541c1359c1f1a95ea | API30 source carried through PR32; qualification pending |
| 27 | 87d92d50f278ce3639130c0eb41effa0da50568a | Source baseline through PR32; no unrelated history merged |
| 28 | 865b61e051119d0f61d5a69e66f732514278e0f9 | Five source/test/doc paths applied by exact blob, sixth API30 test three-way combined with newer URI expiry disarm assertion; three CI workflows not imported, emulator jobs pending |
| 32 | 6cda99e4a797dd0a49328cd9098b8806e72412e9 | Scoped core/phase1 source and Store evidence imported; historical jobs not equivalent to integrated CI |

Additional branches include handoff/musitu-store-whole-product-20261013, musitu-store-install-button-behavior-fix-20260914, musitu-store-self-install-button-20260914, musitu-store-webapp-20260911 and musitu-store-handoff-probe-20260910; full ancestry/disposition remains pending.

## Test evidence and limitations

Historical exact-head GitHub Actions query returned Paynow callback review success for PR27 run 39569971100 and PR32 run 41178673287; these do not prove current integrated CI or live payments. PR27/28/32 review query returned no review submissions. Local clone attempted, failed DNS resolution of github.com; GitHub connector Git data used instead. No red-green test cycle observed. New isolated standard Ubuntu CI runs no deployment, no production credentials and no provider payments. Actual run status must be verified separately; no passing integrated claim. Android emulator, Windows runner, browser, real PostgreSQL and complete historical safeguard audit outstanding.

## Infrastructure and release gates

No infrastructure changes, credentials, signing, merchant activation, deployments or publication authorized by this ledger. Existing Neon staging and Paynow test source retained; current provider state not yet independently confirmed. FORGE product ID musitu-foundry-forge requires genuine restricted credential exchange and authenticated admission; do not configure fake environment credentials. Preserve Store V1. Independent publishers, app admissions, production signing, physical devices, live commercial settlement and separate owner release authorization remain open.

Next executable task: read CI run and job logs, resolve failures, reconcile remaining historical workflows and branches with no production triggers, qualify actual staging and then implement restricted machine identity/admission on the existing portal foundation. No additional spend.

## Execution increment 2 — verified offline CI and provider inventory

Exact source 1213e35571ca8cb224103bec06fbb4f70576fa07; GitHub run 46534406784, job 142256422875 SUCCESS, actual TAP output: catalog 58/58, developer portal 151/151, publisher rights 21/21, carrier 16/16; total 246/246, zero fail, skip, cancel or todo. Frozen Store V1 hash checks and absence of obsolete production workflows passed. Logs: https://github.com/evansmusitu/mft-axiom-build/actions/runs/46534406784. All 13 PR review-list queries returned no submitted reviews. Full PR ancestry/diff audit not finished.

Existing Store resources independently listed: Neon dedicated staging project (PostgreSQL 17, AWS us-east-2), both staging and OIDC qualification branches reported archived/unprotected; no SQL or compute activation performed before checking allowances. Two existing Vercel Store-specific private projects (Neon staging and Paynow private testing), both all-deployment SSO and password protection reported enabled, no linked Git repo. No live deployment or provider transaction verified. Prior source staging README explicitly documents owner-observed HTTP witness rather than independent HTTP proof.

FORGE environment creation run 46423434650, verify job 141864290891 recorded forge-store present, protection_rule_types=[] and deployment_branch_policy=null; no credentials configured by that run. Environment GET endpoint not supported by current GitHub connector. Current protections/credentials still need administrator verification. Do not put secrets into an unprotected environment. No fake token, endpoint, or issuer created.

Next integration commit restores isolated existing PostgreSQL, browser/PWA, Android JVM/build and Windows disposable CI definitions with integration-only push triggers, no secret references and checkout credential persistence disabled. Windows concurrency group isolated from historical branches. Real results pending; no claim of full integrated CI. Existing emulator and other historical tests still require review.

## Execution increment 3 — platform and database qualification

Draft main-targeted PR #258 exists and was read back as mergeable, still draft, against unchanged main. Source 4c7ead444ea7def6899ae88f30ec511bfa986632. Actual GitHub jobs and logs:
- 46534717709 / 142257505439: browser/PWA Chromium 69/69 tests, 0 failures/skips; no production deploy.
- 46534717685 / 142257505754: disposable real PostgreSQL16 schema/adversarial mutations and concurrent actor/publisher quota tests PASS.
- 46534717716 / 142257506185 and 142257506537: Windows unsigned denial, disposable ephemeral signer verification, real runner OS package install, version upgrade and signed rollback rejection, cleanup PASS. Not a customer device or production signer.
- 46534717490 / 142257504978: Android debug build SUCCESS; 44 JVM tests, 0 failures/errors/skips, frozen V1 preserved; additional 27 catalog tests passed (overlap with earlier catalog suite, not counted as unique). Not physical-device evidence.
- Existing main-target PR triggers also started unrelated repository CI; no changes were made to those workflows or infrastructure.
- Neon org plan reported Scale; archived branch activation/compute costs remain unverified. No activation or spending performed. TinyFish wallet negative; no paid browser run initiated.

This increment adds five existing Android qualification workflows with only integration-branch triggers, separate concurrency groups and no credential persistence. Reuses latest API24 consent, API26, API30 workflows from PR32 plus PR28 truthful UI unit and API24 instrumentation workflows. Disposable checksums recorded in logs instead of uploading additional artifact storage. Actual emulator results must be read back. No production signing, identity, Store admission or FORGE integration activated.

## Execution increment 4 — emulator regression diagnosis and corrective commit

Emulator workflow source commit 330a48790e48d93c91d4dc0e1aa9402e8560846f. API24 consent run 46535108982/job 142258844337 and API26 run 46535109023/job 142258843730 failed the pre-emulator suite-scope guard because the old workflow names did not exist in the integration tree. Actual logs show FileNotFoundError and two errors, not a device-level defect. Corrective commit 6903b9bcc4757fc18859b2e2a958eea0a5ce4f8d updates only the two paths in test_device_suite_scope.py; original exact test class assertions and API30 exclusion preserved. Readback verified both named workflow files exist and select their original exact instrumentation classes. New CI runs: offline 46535403963, PostgreSQL 46535403961, browser 46535404082, Windows 46535404155, Android JVM 46535404105, API24 consent 46535403999, API26 46535404120, API30 46535404099, truthful UI 46535404109, API24 UI 46535404119. These were queued/running at readback; do not claim green. Full integrated CI and physical acceptance remain incomplete. Historical PR18–20 patches reviewed: manual dispatch and hard-disabled historic jobs; PR17 manual-only promotion and carrier verifier; no obsolete production workflows restored. Full branch/ancestry audit and browser preflight reconciliation remain incomplete. Phase 1 not closed. Next: read current CI and resolve remaining failures, reconcile historical branches and preflight, verify zero-cost provider allowances and FORGE environment protection before implementing/deploying real admission. No new credential, payment, deployment, publisher, release or independent review claim.


## Execution increment 5 — recovered Store CI and isolated FORGE machine trust

All ten Store-specific workflows for source 6903b9bcc4757fc18859b2e2a958eea0a5ce4f8d completed SUCCESS, verified by GitHub run records: offline 46535403963, PostgreSQL 46535403961, browser 46535404082, Windows 46535404155, Android JVM 46535404105, API24 consent 46535403999, API26 46535404120, API30 46535404099, truthful UI 46535404109, API24 UI 46535404119. Historical source/branch reconciliation still incomplete; no physical-device or commercial claim. Main-targeted PR #258 remains draft/mergeable; unrelated MUSITU Connect infrastructure workflow 46535470560 failed and is out of scope.

FORGE workload identity implementation isolated on integration/musitu-store-forge-identity-20261201, branched from 8d38d98a50c511d2505950060fab449529ab2312. Exact GitHub repository and owner IDs bound; fixed product and five submit/read/upload/review-request permissions; RS256 pinned key verification; separate from human MFA. Red run 46537583209: 22 pass, 2 expected failures; green run 46537705171 on 33ce57b2b76c7d175220fa1dcf937b0e7f7f4791: 24 pass, zero fail/skip/cancel. Fixtures only, not live issuer proof. PostgreSQL durable replay and revocable enrollment candidate red run 46537908119 failed VALID_CLAIM_NOT_CONSUMED as intended; implementation run 46538030343 failed SQL serialization, corrected at f11f6ed8f672851dff106cd96769b98cf27086ae; rerun 46538164615 pending verification at this entry. No production migration or keys. Child branch is not merged. Next: verify SQL result, connect trusted parameterized claim adapter, qualify actual provider key acquisition/rotation, issue short-lived service credential only with protected environment and verified durable authority, and integrate admission endpoints. Actual FORGE admission remains BLOCKED.

Neon November project usage read-only query: Scale plan, 236 compute-unit seconds; usage does not establish zero-cost remaining allowance or a hard spending cap. No archived branch activation. Opera connector unavailable (browser not connected); TinyFish previously negative balance; no paid browser execution. FORGE GitHub environment protection must be verified directly before accepting live assertions. No production credentials, payments, signing, release or unrelated service changes.

### Increment 5 verification addendum

Real PostgreSQL 16 replay/enrollment CI run 46538164615, job 142269520965, at f11f6ed8f672851dff106cd96769b98cf27086ae completed SUCCESS; log explicitly records STORE_FORGE_DURABLE_REPLAY_REGRESSION=PASS and ROLLBACK. Earlier SQL serialization failure retained in run history. No hosted migration or real credential issuance. Identity verification and replay enforcement remain isolated on the child branch pending integration review and hosted qualification.
