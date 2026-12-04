# PR264 OAuth-only operational continuation

Reviewed source candidate: 8e08c7ca7cc182db268e04e8057de3f027a409d5,
draft PR264. Qualification run 47414723472 passed 1062 checks. Its OAuth bundle
is 86800 bytes with SHA-256
70eb08ea652a8b4d94fa10d94378eeb9fe795c7d77d0ce63439d9a8f82c5548a.
The prior real website login/MFA succeeded, and the actual ChatGPT request
exposed ui_locales=en-US as the remaining pre-consent compatibility blocker.

The owner replied **“Approved”** to the pending independent-review confirmation
for PR264 at this exact source on 4 December 2026. This records owner-confirmed
independent review; it does not fabricate a GitHub review or signature. Earlier
PR261 approval is retained separately. The initial read-only preparation run
47418139265 passed with zero writes, exact bundle reproduction and 12 passing
operational guards. The workflow now selects the already rehearsed apply mode
and supplies this new exact-source review confirmation only at the final step.

Before credential access, the workflow enforces the frozen candidate manifest,
its own three operational file hashes and a four-file diff allowlist against
the exact candidate. It rehearses 12 deployment/failure guards and reproduces
the exact qualified bundle. Only then does the read-only provider step inspect
the four active service versions/bindings, disabled public/preview URLs, OAuth
runtime, latest upload ordering, existing host routes, aggregate account/signup
counts, schema hashes and fresh recovery bookmarks for both fixed D1 stores.
It creates no OAuth flow and issues no code/token. Schema/row content, customer
identities, signing-key material, cookies and registered client IDs are not
exported. The only SQL statements are fixed metadata and aggregate SELECTs.

Once exact new-source independent review is confirmed, the separately selected
apply mode requires that confirmation and the same source/bundle/live checks.
Only musitu-axiom-oauth can be uploaded/promoted, starting from immutable active
version 3511cb1c-ecbb-4380-81a4-f6327db3809c. All 11 bindings, September runtime
date and standard usage model are retained. The other three private/public
services, schemas, secrets, customers, DNS, IAM, main, PR1 and MCP/execution
admission cannot be mutated through the helper's operation allowlist.

Successful apply is one version upload and one promotion. Immediate GETs of
that fixed version may retry at most six times for HTTP404/code100146 alone;
mutations never retry. The upload must be the immediate successor of the
pinned latest version. Canary checks retain existing OIDC/account-key behavior
and follow an anonymous registered-client request including ui_locales and no
optional nonce through the private handoff/inspector to pinned IdP sign-in.
They create flow records but issue no customer code/token. Historical schema
and aggregate counters must match afterward; business admission remains closed.

Canary/promotion failure restores only the known previous OAuth version. An
ambiguous acknowledgement is resolved by GET rather than replaying the write;
any concurrent third-party active version is preserved and requires readback.
The 12 guards cover pre-review/digest denial, zero-write preparation, exact
OAuth-only rollout, drift, missing recovery, version propagation, canary
rollback, third-party preservation, ambiguous upload/promotion and API denial
of DML, secret operations, other services, and unapproved versions.

The initial operational workflow was read-only preparation. This continuation
uses the owner's subsequent exact-source confirmation for guarded application.
Real ChatGPT connection/reconnection acceptance remains pending. Whole product
NOT_RELEASE; source-qualified behavior is not represented as a successful
published-app callback or release of provider execution/payment capabilities.

## First apply outcome and fixed-upload reconciliation

Owner-confirmed apply run 47419747364 at
c9364d9de7b76354c10734f14ae85d5421bca394 passed the unchanged-source/bundle
pins and 12 guards. It uploaded version 0975df29-1303-4701-a0ff-09802f61e186,
promoted it, and stopped at CHATGPT_LOCALE_CANARY_FAILED. The guard restored
3511cb1c-ecbb-4380-81a4-f6327db3809c and verified that exact active version and
bindings. Three provider mutations were attempted: upload, promotion, rollback.
No SQL write, secret operation or other service promotion occurred. The owner
confirmed approval again while this result was being recovered; the exact
PR264 source approval remains in force.

The first canary lacked a status/body classification, so its exact cause is
not established. Cloudflare documents that deployment changes can take a few
seconds to reach all locations; a control-plane deployment read alone is not
an edge-behavior proof. The continuation adds eight bounded anonymous locale
GET checks, separated by three seconds, with only HTTP status, body byte count,
SHA-256 and known non-sensitive response markers recorded. An actual expected
handoff page is required to pass. Continued refusal still triggers rollback.
No cookie, state, flow URL, client identifier or raw response body is logged.

The continuation's reuse-only API forbids another version upload. Before a
promotion it must reconcile this exact known uploaded version, its bindings
and September runtime, immediate successor ordering, all previous active pins,
unchanged source/bundle digest, current scalar/schema snapshots and both fresh
recovery bookmarks. It then promotes the existing upload once; mutations are
never retried. Six added guards cover read-only reconciliation, no repeated
upload, review/latest-version drift, transient old-edge responses, persistent
refusal with rollback and API-level denial of another upload (18 total).
The application and its independently approved head remain unchanged.

Primary propagation contract:
https://developers.cloudflare.com/workers/versions-and-deployments/version-skew/

## Deployed source and real consent diagnostic

Run 47420615393 at b23092bfc0b913c0c226ce478ab4b4416fcbf1be passed all 18
guards and fresh reconciliation, reused the existing reviewed upload and made
one mutation (promotion). All canaries passed on the first locale observation,
and historical schema/counters were preserved. OAuth active version is now
0975df29-1303-4701-a0ff-09802f61e186. The earlier failed-canary cause remains
unknown; no propagation delay was observed in this successful attempt.

A subsequent fresh real secure login/password/MFA reopened the same website
customer. The actual published ChatGPT request passed the corrected locale
path and reached Allow ChatGPT connection on the signed-in portal. The owner
took over and replied Done. Fresh page observation instead showed HTTP401:
Unable to connect this account. Return to ChatGPT and start again.

The next operational run is strictly read-only. It checks the four deployed
pins and returns only aggregate/schema digests plus the latest website flow
and handoff status/timing, expiry flags and non-identifying canonical authority
flags. No ID, email, subject, cookie, CSRF, grant, code, token, signing material,
raw URL or personal row is returned. Fixed SELECT syntax was checked against
the exact source schemas. Two new guards verify read-only bounded diagnostics
and denial on mutation capability or active-version drift (20 total).
The cause is not assumed to be expiry; no browser authentication retry or
customer-data repair will occur before this readback. The owner-approved
application source and deployed version stay unchanged.

## Actual callback observed; canonical acceptance readback

Read-only diagnostic run 47427056003 at
6f9ae32b8f9f2fe71d12ba4047398a0508b0b88b passed 20 guards and observed an
expired old consent handoff/session, an active reserved owner mapping, one
canonical OAuth identity link, a third email claim, and no linked code/token.
That proves a partial immutable account mapping was recorded, not a completed
grant; expiry at readback alone does not establish the earlier POST's cause.

A fresh secure login/password/MFA subsequently reopened the same website
customer. The same registered ChatGPT app, account and three requested scopes
were retried under the owner's existing consent confirmation. The fresh consent
returned Your account consent is recorded, then Complete ChatGPT connection
reached the ChatGPT callback. A newly opened app-settings page positively showed
the new website-account email beside the preserved Primary support connection.
No customer repair, source change or further deployment was needed.

The next read-only run compares bounded reservation/canonical and OAuth
identifier pairs solely in runner memory, emitting only match booleans. Fixed
aggregate SELECTs verify customer/workspace/client/resource/scope consistency,
active verified linked credentials, used code linkage and redeemed handoff.
Expired browser sessions do not invalidate a grant already correctly redeemed.
No identifier pair, email, code/token/hash credential, cookie or signing material
is logged. All fixed SELECTs compile against the exact source schemas. Two
additional guards require complete matching acceptance and deny cross-tenant,
inactive or unconsumed records (22 operational guards). The 1062 application
checks and frozen reviewed source remain unchanged. Real disconnect/reconnect,
global logout, devices, execution/payment and destructive recovery remain
outside this readback's acceptance claim. Whole product NOT_RELEASE.
