# New-account cohort — 3 December 2026

Owner direction: stop using the failed legacy-key linking path and onboard new
accounts from today onward. The boundary is 2026-12-03 00:00 Africa/Harare.

The implemented slice is registration, verified email and signed MFA, explicit
account-creation consent, a new customer in the existing account authority, a
personal workspace/canonical mapping, subsequent account access and durable
local logout. It does not qualify execution, payment, ChatGPT continuity,
cross-device/global revocation, recovery or whole-product release.

The IdP callback/client/issuer remain the registered ones. A separate new
private Worker and new flow secret use only the customer_signup_* namespace in
the existing staging D1. The original IdP Worker, flow secret and historical
records are preserved. Registration state has a fifteen-minute lifetime to
accommodate email/MFA setup; signed authentication and portal sessions retain
the existing five-minute limits. The pinned organization is requested via its
documented reserved scope. Self-registration/MFA policy and a real new customer
remain live acceptance checks; no test fixture becomes hosted identity proof.

Only provider-verified email is used for the contact address. Browser fields
cannot choose email, subject, tenant, customer, role or assurance. Duplicate
email and any preexisting historical identity fail without rebinding. Each
reservation has random UUIDs and immutable consent/proof metadata. New customer
INSERTs use the existing database default developer plan and no key, price,
payment, unit override or copied entitlement. There are no production customer
UPDATE/DELETE statements. Retries resume the same reserved UUID.

The account store and staging mapping are separate databases. A successfully
inserted customer can remain reserved if mapping activation fails or the
session expires. No active mapping is exposed in that case. Fresh consent from
the same verified subject/email can resume its existing reservation. This is
not a distributed atomic-transaction or destructive-recovery certificate.

Activation requires actual local workerd/D1 and signed-provider checks before
the existing deployment credential is provided. It retains a fresh provider
Time Travel bookmark, compares the old schema and counts, refuses namespace
collisions, applies only new staging objects, disables private public URLs,
uploads/promotes an explicit public version, and inspects anonymous redirects
without following the IdP or submitting credentials. Rollback restores the
retained public version and leaves new schema/private resources inert. It
never automatically restores a database or drops evidence.

Acceptance still required: create a genuine new identity, verify its email and
MFA, submit creation consent, observe its actual canonical customer/workspace,
and prove logout rejects the previous session. Website–ChatGPT continuity,
Paynow and execution remain subsequent release blockers. Main and PR1 remain
unchanged. B27 and superiority decisions are not superseded by this slice.
