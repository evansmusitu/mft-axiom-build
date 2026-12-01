# FORGE private metadata stage — operator qualification only

Status: local/disposable qualification; NOT deployed, NOT production-approved.
The machine route can exchange an approved GitHub workload assertion for an Ed25519-signed, 120-second metadata token. The full artifact/review chain is qualified only in the disposable laboratory. This package binds to loopback and cannot serve binary or review endpoints.

## Hard preconditions (do not activate until all pass)
- Review and approve the exact Store and FORGE PR revisions through their normal independent controls. Preserve Store V1 and all production locks.
- Protect FORGE main; require independent review and passing checks, no bypass or force pushes. Configure forge-store required reviewer(s), prevent self-review, and restrict deployment to approved protected main. Verify readback. Do not treat branch protection alone as independent environment review.
- Confirm environment identity from administrator-approved readback. Inventory on 2026-12-01 observed EN_kwDOV_MPcs8AAAAGwa78ow, zero required reviewers, no branch policy, main unprotected. This is observation, not approval.
- Confirm genuinely cost-free, authorized hosting and isolated database capacity. No new paid resource or archived database activation without authorization.
- Review the candidate SQL migration, provision a dedicated restricted login belonging ONLY to store_forge_metadata_runtime, and enroll the exact repository ID, owner ID, immutable subject, environment node ID and workload audience. Do not use the owner/admin or laboratory role for the server.
- Provision operator-controlled Ed25519 key material outside Git and ChatGPT; rotate and revoke using the reviewed process. Never log secrets, connection URLs, bearer tokens or raw assertions.
- Qualify an actual TLS reverse proxy on an owned hostname; forward only the exact metadata routes, preserve strict body/rate/deadline limits, forbid binary/review routes and public database access.

## Configuration
All values must be supplied by the authorized operator; there are no secret defaults.
- FORGE_STAGE_MODE=private-metadata-stage
- FORGE_STAGE_ENABLED=true only after the above checks
- FORGE_STAGE_ARTIFACT_ENABLED=false
- FORGE_STAGE_REVIEW_ENABLED=false
- FORGE_STAGE_ORIGIN: exact approved HTTPS origin under mftintelligence.com
- FORGE_STAGE_PORT: private loopback port, 1024–65535
- FORGE_STAGE_DATABASE_HOST: exact approved Neon endpoint
- FORGE_STAGE_DATABASE_NAME and FORGE_STAGE_DATABASE_LOGIN: dedicated isolated database and restricted store_forge_ login
- FORGE_STAGE_DATABASE_URL: operator secret, matching host/login/database, sslmode=verify-full
- FORGE_STAGE_ENVIRONMENT_NODE_ID: approved immutable environment identity
- FORGE_STAGE_WORKLOAD_AUDIENCE, FORGE_STAGE_ACCESS_ISSUER, FORGE_STAGE_ACCESS_AUDIENCE: distinct approved labels
- FORGE_STAGE_ACCESS_KEY_ID, FORGE_STAGE_ACCESS_PRIVATE_KEY_FILE, FORGE_STAGE_ACCESS_PUBLIC_KEYS_FILE: selected Ed25519 key ID, absolute owner-only private PEM path, trusted JSON map of public PEMs. No symlinks; private key must be mode 0600 or stricter.

Use Node 22 and npm ci --ignore-scripts --no-audit --no-fund from this directory; node start.mjs fails closed without complete configuration. Run under a dedicated OS identity, not root, with secrets supplied by the host. The runtime checks current database authority before opening the listener. A successful loopback startup is not hosted acceptance.

## Acceptance and rollback
Verify denial for unapproved GitHub context, wrong environment identity, wrong audience, expired/replayed assertion, revoked enrollment and cross-commit access. Verify actual HTTPS metadata exchange and receipt readback only with a genuinely qualified build on protected main. Record redacted run/receipt IDs and source hashes, not tokens. Disable the service and revoke enrollment on failure; do not weaken any condition. Binary intake requires separate private durable storage, reconciliation of ambiguous commits/orphans, independent artifact verification and separate authorization. A review request is not a reviewer decision. No signing, commerce, publication or production release is authorized.

## Qualification evidence
- Actual GitHub issuer and protection inventory: FORGE run 46546826434 (real non-admission assertion; environment absent).
- Store unit tests: 46547052662, 57 passed; durable SQL + HTTP/PostgreSQL: 46547097834, 5 end-to-end passed, all fixture tables empty after execution.
- Package lock and missing-config denial: 46546649363, audit reported zero known vulnerabilities at execution time.
- Defaults selected for candidate quotas: 60 claims/hour, 20 admissions/hour, 256 admissions total, 1 GiB recorded quarantine bytes. Journal quota does not prove physical storage capacity; operator approval and storage reconciliation remain necessary.
