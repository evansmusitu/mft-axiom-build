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
