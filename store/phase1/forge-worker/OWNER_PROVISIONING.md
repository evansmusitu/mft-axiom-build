# Private FORGE owner provisioning — candidate, not activation authority

## Qualification evidence, 2026-12-01

- Store Worker commit 2f14e482b64bbcfe343f7e224a3c703575449d7f: GitHub run 46581459855, six adapter tests, exact Neon serverless 1.2.1 lock, zero known vulnerabilities in the production audit at execution time, both Wrangler dry-run bundles, local workerd disabled startup and RSA/JWKS/Ed25519 fixture exchange/replay/scope denial passed.
- Shared workload security run 46580967700: 57/57. PostgreSQL/HTTP disposable integration run 46580967856: 5/5.
- Actual Neon branch br-small-math-b559obga, endpoint ep-rough-waterfall-b5ysd6at, database musitu_forge_private_admission. Applied 42 candidate migration statements (blob 31f00ffa26943adbdc33330f2bf96f9a34df1567). Actual restricted-role execution denied claim, session and admission while no enrollment exists. Temporary SET permission and grant restored/removed. Role remains NOLOGIN. This was a role-switch test, not password authentication; actual login acceptance remains required. Other databases on the original branch were not modified.
- FORGE client 2b1f485a84818c6336638bc145c6d05abf54aba2: 11/11 in run 46578512913. No protected-main qualified installable package yet.

## Operator custody preparation (local only)

On an operator-owned Linux/POSIX system with encrypted storage, create an existing owner-only directory outside all Git checkouts. From reviewed source, run:

```sh
FORGE_OPERATOR_ENCRYPTED_STORAGE=confirmed node store/phase1/forge-worker/prepare-owner-secrets.mjs /absolute/private-parent/new-forge-custody
```

The command generates a fresh Ed25519 keypair and strong random database password locally, with no secret output. It refuses existing targets, symlinked parents, permissive directories or a Git checkout. Keep worker-secrets.json in the owner-only encrypted directory. Never upload it to GitHub, ChatGPT or CI artifacts. Public-key.json contains only the verification key and ID. The encrypted-storage assertion is operator-supplied, not remotely verified.

## Provider actions (do not perform until authorized policy and provider access are available)

1. In the existing Cloudflare account, reserve a separate Worker for FORGE. No public route, preview URL or enabled variable at this stage. Use a scoped Worker deployment token with appropriate authorized account/zone permissions; do not reuse a global key.
2. In the exact isolated Neon branch/database, use the authorized database-owner session and PostgreSQL's interactive `\password store_forge_host_login` command to set the password from the local secret bundle. Never paste the password into chat, workflow YAML, command-line arguments or public logs. Leave the role NOLOGIN until the host is secured. No database owner credential belongs in the Worker.
3. Load the bundle via the authenticated Cloudflare secret manager for the exact private candidate Worker. Verify binding names only; do not read or log values. Use current official Wrangler secret-bulk command if the owner has an appropriately scoped CLI session. Verify the disabled Worker and no live route after provisioning.
4. Before activation: confirm approved host/TLS/route, WAF normalization/duplicate-header behavior, dedicated provider rate limiter namespace, protected main, existing governance requirements, and exact immutable environment identity. Run authenticated database-role preflight and denial tests; no production release or commerce. Owner-only acceptance cannot be described as independent approval. Set the FORGE client audience to the exact configured workload audience. Only enroll a genuine qualified exact-main package after the required controls are effective.
5. If any acceptance check fails, leave enrollment disabled, prevent further admission, and restore the private configuration. Do not rotate unrelated credentials or touch other MUSITU services.
