# PR261 reviewed rollout continuation

The owner replied **“Independent review approved”** to the explicit question
about independent source/schema review of PR261 at
`20fd1eca6407d269ef40c9b9b3d74ffdd99110be` on 4 December 2026. This records the
owner's confirmation. It does not fabricate a GitHub review, signature or
separate operator receipt. The already authorized continuity task can proceed
through the documented drift/recovery/rollout gates.

The reviewed application sources, schemas, PR261, main and PR1 stay unchanged.
The operational branch adds only the deployer, its guards, this record and the
source-pinned rollout workflow. Four rebuilt bundles must match the previously
qualified SHA-256 digests. A diff allowlist and reviewed source manifest prevent
unreviewed application changes from entering the rollout.

The deployer accepts only fixed existing services/D1 targets, the exact reviewed
CREATE statements, and empty additive schema namespaces. It reads both D1
Time Travel recovery bookmarks before any mutation. Each stage's original
schema definitions and customer/client/reservation counts must remain intact.
No customer DML, secret endpoint, MCP admission, DNS, IAM or billing operation
is admitted. No mutation is retried after an ambiguous response.

The original signup source is rebuilt unchanged. Its existing flow secret is
inherited with the provider's `inherit` binding and strict resolution. The
latest uploaded version must match the pinned active version before upload;
the resulting version must be its immediate successor with that same parent
in the version list before promotion. No secret value is read or supplied.
All existing compatibility settings are preserved within the qualified dates.

The new private handoff Worker has a 404 default ingress and disabled public
and preview URLs. Private signup, public staging, then OAuth are promoted only
after binding readbacks. Canary failure restores OAuth, public and private
immutable versions in that order, preserving any concurrent third-party version
and leaving additive schema/evidence in place. Database restore is not performed.

Twelve local deployment guards cover authorization/digest refusal, full rollout,
secret inheritance, recovery-point refusal, collision/drift, concurrent secret
upload, canary rollback, ambiguous promotion, third-party version preservation
and strict API/DML denials. Previously qualified application code is unchanged.
CI separately runs actual local Workers/D1 with both relevant issuer runtime
dates before provider credentials are made available.

Deployment canaries are anonymous, using one existing registered public client
and callback. They initialize a flow, traverse the named handoff/inspector to the
pinned IdP login and issue no customer credential or OAuth code/token. Logs omit
the flow values, cookies and registered client identifier. Real user MFA,
connection consent and actual ChatGPT callback acceptance remain separate.

Primary provider contracts: [version upload and inheritance](https://developers.cloudflare.com/api/resources/workers/subresources/scripts/subresources/versions/methods/create/),
[version ordering](https://developers.cloudflare.com/api/resources/workers/subresources/scripts/subresources/versions/methods/list/),
[D1 queries](https://developers.cloudflare.com/api/resources/d1/subresources/database/methods/query/),
[Time Travel](https://developers.cloudflare.com/d1/reference/time-travel/).

Whole product remains NOT_RELEASE. No independent anti-rollback, provider
execution, payment or global signout qualification is implied.


## Predeployment test correction

Run 47329620835 at 42e16285b254c8063e611999051f55c379514492 was cancelled
before the provider credential/deployment step. The original eight runtime
checks passed; a generated extra test using the September issuer date stalled
under the July-pinned simulator. No failure of the reviewed application was
reported by that test before cancellation, and no hosted change was attempted.
The exact cause of the stall was not diagnosed from the incomplete log.

The corrected setup bounds each test process and runs the September-date copy
with Cloudflare's separately pinned miniflare@5.20261129.0-beta test simulator.
The existing simulator/lockfile, production dependencies, reviewed application
and hosted compatibility settings remain unchanged. This is qualification-only
infrastructure; a simulator failure still blocks credential access/deployment.


Run 47330662083 at cebab76d7c697df45be3d9a69d3776130750c372 stopped before
credential access: the original eight runtime checks passed, then the v5-only
copy rejected v4-shaped constructor options with ERR_VALIDATION. The fixture
now uses Cloudflare's documented convertV4MiniflareOptions adapter for that
copy. This does not alter any reviewed
application file or relax a failed application assertion.


Run 47331233187 at 073f43d776d3794e1747f5f9bf75c76a849e3d94 again passed
the original eight checks and stopped before credentials. The v5 converter
accepted options, but did not collect the raw entrypoint imports; workerd
reported missing imported modules at startup. The extra fixture now loads the
four byte-reproduced reviewed bundles used for deployment. This directly tests
the actual upload artifacts and leaves the original source fixture unchanged.
The build/digest check runs before the bundle runtime check, and any failure
continues to block the provider step. The timed-out diagnostic run is retained.


Run 47331837843 at 14065294121152914965700a8fec4f779fb311a9 reproduced all
four bundle digests and passed the original eight checks. Three of four extra
bundle/runtime checks passed; the restart/concurrency check produced zero
successful completions after restart, blocking the provider step. Cloudflare's
pinned v5 adapter source copies resourcePersistencePath but does not convert the
fixture's v4 d1Persist option. The generated v5-only fixture now explicitly sets
resourcePersistencePath to the same per-test temporary directory after option
conversion. All four reviewed test bodies and their one-winner, persisted-code,
terminal-state and refresh assertions are retained. The original reviewed
fixture, application, schemas and deployment bundles remain unchanged. This
records a test setup correction, not a passing restart result before rerun.


## Partial rollout readback

Run 47405704631 at ca29fbd2db580b2923c00e8b3c0bf30af521923d passed all
eight original runtime checks, all four current-date bundle/runtime checks,
the twelve deployment guards and four migration guards. Bundle digests matched.
The hosted step obtained both recovery bookmarks, applied the exact 5/29 added
schema objects, created private handoff version 3ee998a3-d18c-436a-b251-d577e38cf33e
with public/preview URLs disabled, and uploaded signup version
4be12e4e-2b52-4fff-8587-d7153916331a. Its immediate version readback returned
HTTP404/code100146; the run stopped with five attempted provider mutations and
two schema batches. No existing Worker promotion was attempted. The immutable
versions active before this run remain the required baseline.

The next workflow is read-only. Its API rejects even otherwise admitted
migrations, uploads, URL settings and deployments before network access. It
checks the exact partial version IDs, metadata and disabled ingress; all prior
schema hashes plus exact added definitions; unchanged scalar customer/signup
counts; empty new namespaces; latest upload ordering and active-version pins.
No migration or upload is replayed. Three additional guards cover this readback,
drift rejection and read-only operation denial. A successful reconciliation is
required before a separately bounded continuation can promote anything.

Read-only run 47406448029 at 9034301e57baea77f7cbe7b4db4671e26b41fd94
concluded SUCCESS / PARTIAL_READBACK_MATCHED with zero provider mutations and
zero schema writes. The pending signup version is now readable and its bindings
match. It is version 2 immediately after pinned active version 1. Public and
OAuth latest uploads remain their pinned active versions (numbers 7 and 20).
All original schema hashes, added definitions, empty namespaces and scalar
counts match the first rollout. The handoff target remains private and pinned.

The resume API separately denies DDL, private Worker creation, URL settings,
secrets and another signup upload. It begins read-only, repeats the exact partial
state checks, verifies reviewed bundle digests and obtains fresh recovery
bookmarks before permitting only public/OAuth uploads and existing Worker
promotions. It reuses signup version 4be12e4e-2b52-4fff-8587-d7153916331a.
Only GET of a fixed just-uploaded version may retry, at most six times, for
HTTP404/code100146 alone. Mutations are never retried. Twenty-one deployment
guards now include resume success without repeated side effects, denial before
fresh recovery, rollback, third-party preservation and bounded GET propagation.
The reviewed application remains frozen; both bundle/runtime variants are run
before this resumed promotion. Real ChatGPT acceptance is still pending.
