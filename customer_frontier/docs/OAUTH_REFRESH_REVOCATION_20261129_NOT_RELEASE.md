# OAuth refresh revocation repair — 29 November 2026

This candidate prevents an OAuth refresh from restoring access through a revoked
or disabled parent credential. Replacement credentials and retirement of the
original credentials now use one D1 batch transaction. No schema, deployment,
provider permissions or production record is changed. Whole product: NOT_RELEASE.

## Owner decision about shared Cloudflare tokens

The owner instructed: “Let's just accept the risk of this and do other needed for
release since if we keep focusing on this token we might disrupt other projects”.

Record the unresolved-zone and all-zone scope issue as
`DEFERRED_OWNER_ACCEPTED_RISK`, and continue independent release work. Leave all
shared tokens and their consumers unchanged. The earlier scope readback remains
partial: eleven token projections reference an unresolved zone and four have
all-zone grants. Risk acceptance does not establish effective credential
separation, alter the earlier evidence, or implement an admission-policy bypass.
The owner is not being asked to repeat the token-name lookup.

## Confirmed candidate defect

Base: PR247, commit `2c9902437a9d0b1ae133289bd4f715a93147f493`, tree
`9d81507e5d0b4314a0d6c2bea9a114f9fae0a478`. This repair stacks on that exact
candidate rather than main or the published OAuth service.

The refresh handler checked the refresh record, identity and customer, but did
not check the parent API key's active/unrevoked state at issuance. A revoked key
could therefore produce a new active key. A completed public revocation between
the initial refresh lookup and minting could also lose to the refresh. Separately,
retirement committed before replacement issuance, so a failed insertion could
leave the old credentials unusable without returning replacements.

On unchanged base source, the first seven regression checks produced two passes
and five failures for these mechanisms. The original failing output is retained
in `../evidence/oauth_refresh_revocation_20261129_not_release/baseline.log`.
These findings qualify the inspected candidate; no live customer exploit is
asserted from local tests.

## Resulting behavior

- The replacement-key insertion joins the exact refresh record to its parent key
  and customer within the issuance transaction. It rechecks client, resource,
  scope, customer, refresh expiry and unrevoked/active credential state.
- Child token and immutable identity-link records are inserted only when that
  replacement key exists. The old refresh, access token and key retire in the
  same batch, conditional on successful replacement admission.
- A revocation completed before this transaction prevents issuance. Concurrent
  refresh requests have one winner. A failed statement rolls the batch back,
  preserving the original credentials when their authority remains valid.
- Expiry of the short-lived access credential alone does not invalidate the
  longer-lived refresh grant. Both legacy and linked-identity OAuth paths retain
  their existing contracts. Discovery, registration, consent, userinfo, revocation
  endpoint and production entrypoint code are unchanged.

The batch/rollback mechanism follows the existing D1 Worker API contract:
https://developers.cloudflare.com/d1/worker-api/d1-database/#batch
Actual local workerd/D1 checks exercise it rather than relying on that description.

## Fresh local verification

| Evidence | Result |
| --- | --- |
| New SQLite/public-OAuth regression cases | 9 passed |
| Full candidate Node suite | 568 passed, 0 failed/skipped |
| Independent Python reference/schema suite | 348 passed |
| Actual local workerd/D1 suite | 39 passed, 0 failed/skipped; includes 6 new cases |
| Syntax and NOT_CERTIFIED benchmark guard | Passed |
| Existing public route/handler lines outside mint/refresh | Unchanged |

Local Node is v24.22.3; the exact submitted tree still requires remote Node22 CI.
The runtime tests use Miniflare 4.20260730.0, separate actual local D1 databases,
synthetic identities/accounts/execution, persisted restarts, failed-batch
injection and denied external egress. They read no hosted customer database,
provider archive, owner signer or production credential.

## Limits and next acceptance

This is not global signout, descendant-grant-family revocation, cancellation of
already admitted work, or distributed atomicity across the separate canonical
customer and OAuth databases. Existing canonical pre/post checks remain. Portal
logout semantics are unchanged. A revocation occurring after this transaction
must act on the applicable issued credentials; no new lineage policy is invented.

Independent source review, integration with the separately reviewed live issuer,
actual IdP MFA/account ownership, ChatGPT/website continuity and physical-device
logout/reconnect acceptance remain needed. No hosted application, merge or
release is authorized by the local results. Source rollback is the exact parent
tree; no database rollback or credential change is required for this unactivated
candidate.

Other release work remains: admit the execution route, establish genuine payment
settlement/refunds and invoices, complete real customer/device acceptance, and
perform integration/canary/rollback and public reviewer checks. These should
proceed independently of the deferred shared-token investigation where possible.

Gate3 and Gate4 evidence remain incomplete; `gate3_closed=false`,
`gate4_closed=false`, `B27=FAILED_IN_SYNTHETIC_ATTACK`, parity/superiority
`NOT_CERTIFIED`, unavailable final usage `UNKNOWN`, release `NOT_RELEASE`.
