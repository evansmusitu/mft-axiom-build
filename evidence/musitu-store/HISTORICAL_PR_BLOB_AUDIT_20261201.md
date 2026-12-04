# Historical Store PR blob audit — 2026-12-01

Comparison target: 087bc046f9bf9c50103771eb73e71f8c06d4e278 (draft #258). Every changed path enumerated for the original 13 PRs and compared by Git blob SHA with the integration tree and latest PR32 tree. Counts are per-PR path occurrences, not distinct files. All original PRs remain open, unmerged and untouched.

| PR | Changed | Exact historical blob | Latest PR32 blob | Modified integration | Absent |
|---|---:|---:|---:|---:|---:|
|17|8|2|0|0|6|
|18|5|0|0|0|5|
|19|4|0|0|0|4|
|20|3|0|0|0|3|
|21|4|0|3|0|1|
|22|14|6|4|2|2|
|23|8|6|1|0|1|
|24|4|2|1|0|1|
|25|3|2|0|0|1|
|26|7|4|1|1|1|
|27|98|68|9|2|19|
|28|9|5|0|1|3|
|32|122|106|0|0|16|

## Disposition
- PR17 shared install-carrier contract and tests are exact. Original four obsolete production/preflight workflows and two legacy verification tests absent. Legacy browser verifier directly targets the Chemistry application and production hostname; do not restore it as a production deployment step. The retained current native-install-handoff and Chromium runtime tests cover browser-first discovery, explicit native carriers, browser fallback, no raw primary package action, and approval before PWA prompting, without deploying the application.
- PR18/19/20 archival guard tests assumed the old workflow files existed. The integration workflow forbids all musitu-store*production*.yml files entirely. Old production deployment, native-install production, hotfix and archival workflow files are not restored. No assertion of historical workflow equivalence.
- PR21–26: superseded workflows absent. New scoped integration CI replaces current test coverage; modified PR22 paths V2AndroidApi24InstrumentedTest and V2AndroidAppBrowser; modified PR26 path V2AndroidApi30VisibilityTest. Latest PR32 blobs retained where appropriate.
- PR27: 19 absent paths are old workflows only. Modified paths are V2AndroidApi30VisibilityTest and test_device_suite_scope.py. PR28: five exact files, one modified V2AndroidApi30VisibilityTest, three old workflows absent. Separate historical API30 truthful-install workflow equivalence is not certified; current API30 visibility + truthful UI + API24 UI suites passed independently.
- PR32: all 106 non-workflow changed paths exact; 16 historical workflows absent. Do not restore obsolete workflows just to achieve file-count parity.
- This is a provenance/coverage audit, not independent reviewer approval, release readiness, real physical-device evidence, or semantic equivalence of every historical path. Other handoff branches require separate scope/provenance assessment.

## Existing integration CI evidence
At exact source 6903b9bcc4757fc18859b2e2a958eea0a5ce4f8d the ten scoped Store workflows passed:
46535403963 offline; 46535403961 PostgreSQL; 46535404082 browser; 46535404155 Windows; 46535404105 Android JVM; 46535403999 API24 consent; 46535404120 API26; 46535404099 API30; 46535404109 truthful UI; 46535404119 API24 UI. No production deploy was performed.

## FORGE integration dependency
Draft #259 is the isolated workload/admission implementation dependent on #258; FORGE draft #2 implements the corresponding guarded client. Real non-admission GitHub issuer verification passed in FORGE run 46546826434. Store candidate workload tests 46547052662 (57), disposable PostgreSQL + HTTP tests 46547097834 (5), package lock/audit 46546649363 passed. These are not a live hosted admission, actual installable-package receipt or independent review. No production activation. 
