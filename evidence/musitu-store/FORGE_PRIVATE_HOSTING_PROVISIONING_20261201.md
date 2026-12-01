# FORGE private hosting provisioning evidence — 2026-12-01

Scope: isolated owner-authorized provisioning only. No public service, deployment, admission, signing, commerce or commercial release. Store V1 and unrelated products untouched. No independent reviewer invited or approval represented.

## Provider readbacks

- Existing Cloudflare global-key zone inventory run 46584731049 failed HTTP 403; no provider mutation.
- Scoped repository account-token read-only run 46585286818, commit 3a29f2db11faa7257625942401d4effdb0572add: account token verification HTTP 200 active, scripts inventory HTTP 200, canonical zone verified active. No credential value logged.
- FORGE repository ruleset 28451260 independently read via GitHub REST: active, exact refs/heads/main, no bypass actors, deletion and non-fast-forward rules, PR required, zero required approvals. Main protected=true. Browser observed forge-store selected main only. Environment protection-rule checkbox reporting was inconsistent across browser reads; actual reviewer/wait/bypass enforcement needs authoritative API readback before admission. No existing protection removed.
- Empty Worker reservation run 46586061739, commit e92202868902aad3c1d6368f479c399036eac494: HTTP 200, Worker b8936a397e964b7ab97ca3a7222a9333 (musitu-forge-private-admission-candidate), no workers.dev, previews, custom domains, active deployment.
- Version staging run 46586252931, commit 6d7af86efec64aa3f18c2d69d02633ca0987a5f4: eight tests passed, local workerd cryptographic fixture and disabled runtime passed. Version API HTTP 200, version 27d8bcd4-2734-44b6-abc9-96d850ee67dc; bundle SHA256 e67dcc49c6b61ef3919ad19fc63ce87bb1f1fb1e3f359d8d44c55c7f6e4befcd. Version GET confirmed and Worker still isolated, undeployed. Upload contained disabled plain-text configuration only, no secret bindings.
- Neon branch br-small-math-b559obga, endpoint ep-rough-waterfall-b5ysd6at, database musitu_forge_private_admission; restricted role store_forge_host_login NOLOGIN. No enrollment or admission.
- Authenticated GitHub browser secret-name inventory found no explicitly named Neon/PostgreSQL/Store database secret; forge-store has zero secrets and variables. Do not copy credentials to public source or browser task text. Owner-controlled credential provisioning remains outstanding.

## Retire one-shot provider mutations

The two exact one-shot provisioning workflow files are removed from the draft integration head after their verified successful runs; source and evidence remain reachable at the immutable commits above. No privileged push-triggered provider mutation workflow is retained from these provisioning steps. The read-only token probe remains. No active deployment or routing operation was attempted.

## Next admissible operations

Secure DB password and Ed25519 provisioning using an authorized secret-manager path, actual restricted login acceptance, precise environment readback, protected-main qualified FORGE package, governed private deployment and admission receipt. Existing Store main protection remains unchanged. No owner acceptance substitutes for a configured mandatory control.
