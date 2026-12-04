# Published ChatGPT locale compatibility correction

The reviewed PR261 source at 20fd1eca6407d269ef40c9b9b3d74ffdd99110be was
deployed successfully in run 47407002967. A subsequent real secure website
login, password and authenticator challenge succeeded and displayed the same
previously created account. The published ChatGPT app (version 2.0.4) then
started a new account connection. Its authorization request included
`ui_locales=en-US` and no optional OIDC nonce. The retained account-key page
accepted that request; choosing website sign-in returned HTTP400 with
“Invalid OAuth authorization request.” No new consent/code/token was reached.

The new website handler's closed query allowlist rejects ui_locales. This was
reproduced against the exact deployed router with two failing positive locale
regressions; six ambiguity/unsupported-parameter checks still passed.

The correction is limited to the new website router: reject duplicate
ui_locales fields, then discard that advisory language preference before the
existing strict handler. Other unknown and duplicate fields remain rejected.
All authority-bearing fields, client/redirect registration, resource, PKCE,
state, nonce when supplied, browser cookie, canonical identity, MFA, consent,
one-use grant, signed token, refresh and revocation checks are unchanged. No
customer identity or tenant can be supplied through the locale preference.
The original account-key issuer and shared legacy handoff source are unchanged.

OpenID Connect Core 1.0 §3.1.2.1 defines ui_locales as an optional UI preference
and says unsupported locales should not produce an error:
https://openid.net/specs/openid-connect-core-1_0.html#AuthRequest
The authorization-code nonce is optional; when supplied it remains bound and
verified, and no nonce is invented when absent.

Eight new local regressions cover an en-US request without optional nonce, a
language preference list with nonce, duplicate locale/client/PKCE/state values,
and unsupported customer/prompt fields. An added actual Workers/D1 test follows
the published request shape through signed MFA, explicit consent, original
canonical identity, PKCE refusal/success, valid RS256 ID token, UserInfo and
refresh/replay. Full existing qualification and both issuer compatibility dates
must pass in CI. Qualification uses synthetic identities and local databases,
no hosted credential and no provider mutation or customer-data operation.

This is a separate candidate based on frozen PR261, not a modification of the
already reviewed PR261 head or protected branches. Source qualification is not
live callback acceptance. The new exact source still needs the applicable
independent review before hosted application. The previous review applies to
20fd1eca, not a fabricated review of this correction.

Any approved activation must update only musitu-axiom-oauth from active version
3511cb1c-ecbb-4380-81a4-f6327db3809c, retain every admitted binding and its
2026-09-05 compatibility date, verify the fixed bundle digest, read back the new
version and run registered-client canaries including ui_locales. No schema,
secret, private/public service, customer, main, PR1 or execution admission
change is required. Rollback is the exact previous OAuth immutable version;
unknown/concurrent versions must be preserved. Fresh real ChatGPT connection
and disconnect/reconnect acceptance remain pending. Whole product NOT_RELEASE.
