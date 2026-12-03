# Native account form Origin correction — 3 December 2026

The owner completed a fresh secure login-name, password and authenticator flow.
The real setup form loaded. After explicit owner approval, clicking **Create my
AXIOM account** produced the generic account-setup refusal with HTTP 403. This
reproduces the failure on POST rather than callback or initial form GET.

The public ingress applied `Referrer-Policy: no-referrer` to every response,
including native setup/logout forms. Fetch Standard section 3.2 specifies that
native non-CORS form POSTs under that policy carry `Origin: null`. The private
setup and logout handlers correctly require the exact AXIOM origin. Synthetic
tests supplied the expected origin themselves and therefore missed this browser
behavior. The live request's raw headers/cookies were not inspected or exported;
the causal diagnosis is based on the live POST refusal and the normative browser
rule, and must still be checked by fresh real signup after deployment.

Reference: https://fetch.spec.whatwg.org/#append-a-request-origin-header

Only GET/200 HTML at `/account/setup` and `/account` now receives the fixed
`same-origin` referrer policy. This preserves the origin on same-origin form
POSTs and withholds referrers from other origins. Redirects, callbacks, errors,
APIs and other pages retain `no-referrer`. The strict origin, host-only CSRF,
signed MFA, five-minute authentication/session limits, tenant checks, account
store and private application sources are unchanged. Opaque/foreign origins are
still rejected even with a valid signed synthetic session and CSRF token.

The new header regression first failed on the original source. The corrected
source passed 42 focused Node checks, including the added policy regressions,
and eight public-refresh authorization, drift, rollback and operation guards.
Existing fixed-query diagnostic guards passed three checks. Actual Workers/D1
checks run in CI before deployment credentials become available. These synthetic
checks do not establish a real customer or whole-product acceptance.

The refresh has a provider allowlist for the existing public staging Worker;
private services, SQL writes, secrets, production Workers and arbitrary targets
are denied. It requires exact current public/private versions and bindings,
disabled private URLs, a source-bound build digest, explicit version promotion
and anonymous route checks. A failure rolls back the retained immutable public
version unless another party has deployed a different version. Aggregate-only
readback checks the two stores before/after; no customer rows or secrets are
returned. Real account creation, identity/workspace readback and logout remain
pending at this source checkpoint. Whole product remains **NOT_RELEASE**.
