# Website–ChatGPT continuity for the fresh-account cohort

Status: source candidate, **NOT_RELEASE**. No hosted schema, binding, Worker,
customer record, token or execution admission is changed by its qualification CI.

## Verified live gap

Read-only run [47323618326](https://github.com/evansmusitu/mft-axiom-build/actions/runs/47323618326),
source `ecadabf810a28dbc68f9b0d7460e17b0a68c6553`, job `145009047878`, succeeded.
The website uses `__Host-axiom_signup` and `customer_signup_*`; the legacy Gate4
handoff reads `__Host-axiom_customer` and `customer_idp_*`. Production OAuth has
no `oauth_identity_links`, `oauth_identity_code_links` or
`oauth_identity_token_links` tables. Its active source is the published
`8ba0dbc1b6dd1533c6c26bff23991429e03a71a5` module, with RS256 OIDC and the Android
HTTP-200 callback contract absent from the older keyless candidate.

The read returned schema metadata, counters and source hashes only: 13 customers,
11 active, 48 registered clients, two verified-email claims, one expected active
RS256 signing key; zero SQL writes/provider mutations. No actual private JWK,
cookie, key, token, email, subject or customer row was returned. Source GET and
public metadata are observations, not a real ChatGPT acceptance test.

| Existing service | Observed active version to recheck before activation |
| --- | --- |
| `musitu-axiom-oauth` | `cfb345fe-63a1-4b98-b27e-4019b24e6280` |
| `musitu-axiom-customer-staging` | `b6492a0a-f56e-4915-a62d-6e2d0efee9be` |
| `musitu-axiom-new-customer-staging-20261203` | `a8f3a5e6-4671-4e94-b222-a8a74e0f225d` |

## Resulting customer path

An account already created through the accepted new website signup can choose
**Sign in with your AXIOM website account** from the existing ChatGPT OAuth page.
The original registered callback, resource, scope, PKCE and state are preserved.
The website accepts its fresh signup session or requests signed MFA login with
the exact handoff sealed in state. The owner explicitly allows the connection,
then completes it on the original OAuth browser. Only that OAuth host's cookie
crosses the private verifier boundary. A one-use grant stays in form POST bodies.
The callback returns the registered ChatGPT code/state through the existing
mobile-compatible HTTP-200 document. This does not create a second customer.

The public ingress dispatches only `/auth/oauth/authorize?handoff=<opaque43>` to
the separately admitted handoff browser. It validates the signed callback's
resumption URL. Consent forms use `Referrer-Policy: same-origin`; the final
portal-to-auth form uses `origin`, preserving exact Origin checks without
disclosing the handoff query. Errors retain `no-referrer`.

## Authority and isolation

Fresh-account authority is the actual signed-MFA signup session plus its active,
immutable signup reservation, fresh canonical link, owner membership, active
tenant and production customer with the exact reserved UUID/email/creation time.
The stored signup proof is recomputed. No browser field chooses a customer or
tenant; matching an old customer's email cannot authorize a link.

Only explicit connection consent creates the fresh customer's immutable OAuth
identity link and verified-email claim. Its witness is domain-separated as a
**fresh-signup receipt**, not an independent legacy ownership decision. GETs
create no identity link, authorization code or credential. The original legacy
service still requires its independently imported ownership decision; no row or
qualification is fabricated to satisfy that service.

Cross-database reads/writes are not a distributed transaction. A failure can
leave the immutable OAuth mapping but cannot return a grant/code/token after
session revocation. Identical mappings can be reused on a new, consenting flow;
revoked/conflicting mappings cannot be repaired or reactivated. A private
redemption response lost after consumption is terminal.

The router retains the published issuer module byte-for-byte under
`auth/continuity/published_oauth_20260909.mjs`. Registration, discovery, JWKS,
existing keys/codes/tokens/refresh and mobile callbacks keep that implementation.
An immutable new-flow marker prevents account-key downgrade of a website flow.
Only marked new flows and immutable linked credentials enter the new handler;
private failure never falls back to the old handler. The new handler preserves
the published signing kid, issuer, customer-derived subject, audience, nonce,
claims and mobile callback contract. It never generates/rotates the signing key.
Its transactional refresh-revocation repair remains intact.

New-token exchange, refresh and UserInfo recheck durable fresh-account authority
and canonical membership. Established OAuth grants outlive website login, so
refresh does not require an unexpired five-minute website cookie. Website logout
prevents pending handoff redemption; it does not claim global OAuth logout.
Established grants remain separately revocable at `/oauth/revoke`.

## Exact proposed hosted changes — not applied

These are a concrete review scope. Existing Gate4 hosted-review, recovery-point,
rollback and private-binding admission requirements still apply. Passing CI does
not supply an independent review or owner deployment approval.

1. Re-read exact versions, schema bodies, existing bindings, counters and private
   URL settings. Reject drift. Record recovery bookmarks for both existing D1
   stores and retain immutable rollback Worker versions before mutation.
2. Apply **only empty additive schema**: staging
   `auth/new_signup_handoff_candidate.sql`; OAuth account D1
   `auth/keyless_customer_link_candidate.sql`,
   `auth/keyless_token_revocation_candidate.sql`, then
   `auth/new_signup_oauth_routes_candidate.sql`. Review the existing-table
   triggers explicitly. Collision or mismatched prior objects is a stop, not an
   instruction to drop/replace anything. No legacy decision/customer/key row is
   imported, rewritten or deleted.
3. Create a separately named private fresh-signup handoff Worker from
   `auth/new_signup_handoff_worker_candidate.mjs`; disable public subdomain and
   preview URLs. Its default fetch returns 404.
4. Retain the exact existing new-signup private source and flow secret; add only
   its named inspector binding and handoff qualification. Preserve the secret
   through provider-supported inheritance, never reading or rotating it.
5. Promote the reviewed staging ingress with the named browser binding. Promote
   the OAuth router only after exact schema/binding checks and reviewed canaries.
   Keep the existing issuer/resource, AXIOM_DB, 48 registered clients and signing
   key. Neither main nor PR1 is a deployment source for this candidate.
6. Read back final versions, bindings, schema and unchanged historical counters.
   On failure restore the retained OAuth version first, then public/private
   staging versions. Leave immutable additive tables/evidence in place; never
   reset consumed/revoked states. Source rollback is the candidate's parent.

| Caller | Binding | Named capability |
| --- | --- | --- |
| OAuth router | `OAUTH_SESSION_VERIFIER` | `NewSignupOAuthHandoff` |
| Existing new-signup private Worker | `OAUTH_HANDOFF_INSPECTOR` | `NewSignupOAuthInspector` |
| Public staging ingress | `CUSTOMER_OAUTH_HANDOFF_BROWSER` | `NewSignupOAuthBrowser` |
| Public staging ingress | `NEW_CUSTOMER_BROWSER` | Existing new-signup private default fetch |

Handoff primary D1 bindings: `OAUTH_HANDOFF_DB`, `IDP_SESSION_DB`, `CUSTOMER_DB`
all reference the existing staging database
`ccc473f1-fbb5-4b8d-8a24-45f3696ac10f`; `AXIOM_DB` references existing account D1
`504029cc-f9a5-495e-818f-63c6144b4ea4`. OAuth additionally needs `CUSTOMER_DB`
pointing to that staging authority. Existing new-signup bindings are retained.

Handoff and OAuth require `OAUTH_HANDOFF_QUALIFIED`, `OAUTH_NEW_SIGNUP_QUALIFIED`
and `OAUTH_KEYLESS_QUALIFIED` equal to `qualified_private_binding`, exact existing
ZITADEL issuer pins, and `OAUTH_OIDC_COMPATIBILITY=published_20260909`. The public
ingress requires its existing `NEW_CUSTOMER_ROUTE_ADMITTED` plus
`CUSTOMER_OAUTH_HANDOFF_ROUTE_ADMITTED` and `OAUTH_HANDOFF_QUALIFIED`. The existing
new-signup private service adds only `OAUTH_HANDOFF_QUALIFIED` and its inspector.
These flags are routing predicates, not proof of qualification.

## Qualification and remaining acceptance

Focused Node tests cover real RSA verification with synthetic provider tokens,
two SQLite databases, explicit-consent mapping, identical UUID/tenant, strict
Origin/redirect handling, legacy compatibility, signed ID tokens, nonce,
refresh/revocation, canonical/ownership changes, wrong-browser replay, failed
cross-database completion, terminal schema and separately gated MCP identity.
Python tests rehearse additive schema preservation, collision rollback and
failed state transitions. Workers tests exercise the actual named services/D1,
PKCE, signing, logout, restart, concurrent redemption/refresh and issuance
transaction rollback. Exact CI results must be recorded after observation.

Real ChatGPT callback/account matching, disconnect/reconnect, Android/desktop
continuity and hosted rollback remain **NOT_RUN**. First-time signup initiated
from a ChatGPT handoff is not admitted by this slice; the accepted website signup
precedes connection. No real customer credential or bearer is used in CI.

Current MCP production admission is not changed. A local gated identity check
can resolve the same customer/tenant without executing anything; real tools,
provider execution/cancellation/final usage, payments, broader anti-rollback and
release acceptance remain separate. B27 remains FAILED_IN_SYNTHETIC_ATTACK;
superiority remains NOT_CERTIFIED. Whole product remains **NOT_RELEASE**.
