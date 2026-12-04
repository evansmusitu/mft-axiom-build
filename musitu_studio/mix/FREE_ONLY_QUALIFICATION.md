# MUSITU Studio MIX — Zero-payable qualification boundary (4 Dec 2026)

**SOURCE / TEST EVIDENCE ONLY — NO HOSTED SERVICE, LIVE INFERENCE, OR RELEASE**

## Engineering restrictions

- Studio is the only owner of MIX. No AXIOM, WhatsApp AI Employee, Store V2 or Mail Fabric request can use MIX.
- Shared provider naming does not authorize cross-product integration. Preserve separate product quota and admission boundaries.
- $0 **additional payable** spend is mandatory. Do not enable paid tier, paid models, paid tools, paid credentials, billable GPU/hosted resources, or any automatic billing activation.
- The checked-in candidate registry contains static free-tier ceilings and model identity metadata; neither guarantees zero-billable live calls nor independently verifies current headroom.

## Source qualification improvements

1. `gates56/mix_connector.py` now denies a `PAID` provider tier and nonzero reported payable budget/spend, checks trusted project binding and freshness, revalidates before offline queue admission, checks zero cost on new plans and quarantines legacy nonzero-cost plan witnesses. All existing original financial, CPU-only and kill-switch controls remain intact.
2. `mix/free_quota_do.mjs` implements a **non-executable** candidate for a *single actor per provider project* Cloudflare SQLite-backed Durable Object model-quota ledger. It uses `storage.transactionSync` for an atomic insert after checking rolling 60-second RPM/TPM and rolling 24-hour RPD. Each cap is the minimum of (a) pinned UI maximum and (b) independent, fresh live quota evidence; no fallback to dashboard-only headroom.
3. The JS controller requires trusted authorization, project/free-tier evidence, capability evidence and emergency-stop reader. Missing readers fail closed. Idempotency, cross-tenant aggregate model quota, storage restart, invalid identity, obsolete free-rate data and stale/missing proofs are tested.
4. The controller has no transport, API fetch, worker dispatch, cancel/refund, quota reset, secret retrieval or paid fallback. Its only result says `QUALIFICATION_HOLD_NO_DISPATCH` and `dispatchAuthorized:false`.

## Durable Object deployment prerequisites — not yet met

- **Do not deploy:** Cloudflare Durable Object hosting/storage has its own billing rules and could violate the unchanged $0 payable veto even if Gemini is free. The code and tests are offline only.
- A deployment must route **all Studio tenants and projects sharing the Gemini provider project** to **one canonical Durable Object ID** derived from an independently verified provider project identity. Never shard the counter per tenant, worker or key.
- Independently verify *Gemini project* current quota and billing state (not just model listing, UI maxima, or self-asserted JSON). Verify tool-specific quotas and prices before allowing any tool; unsupported/missing proofs remain disabled.
- Confirm cloud isolation, service authentication and access controls, globally unique idempotency, clock and reset semantics, provider usage reconciliation, cancellation ambiguity, atomic MIX-to-G56 handoff and recovery from worker failures.
- The prior G56 Modal guard is separate. Nothing in this package arms the existing kill switch, proves a Modal hard $0 payable ceiling, verifies deployment-level private artifacts/payment settlement, or grants the 12 independent acceptance approvals.

## Design clarification

This checkpoint **does not prove hosted/global active quota enforcement**. It verifies the SQLite-DO storage *contract* with Node's real SQLite and demonstrates how a single project-level actor could enforce conservative holds. The MIX/G56 databases are still separate offline components; there is no atomic cross-service commit and no production request endpoint. All reservations here deliberately retain their holds on failure until independent reconciliation.

## Existing Blender proof remains valid, but not a complete hosted E2E

The unchanged previously observed GitHub Actions run `47344394022` verified official Blender 4.5.17 LTS (release SHA-256 check), one `.blend`, one animated `.glb`, one PNG output, and independent artifact SHA-256 attestations. It did not invoke Gemini, Modal, payments or hosted workers.

## Reproducibility

From `SOURCE`:

```bash
python3 -m unittest musitu_studio.mix.test_engine musitu_studio.mix.test_registry \
  musitu_studio.gates56.test_mix_connector musitu_studio.gates56.test_ledger \
  musitu_studio.gates56.test_blender_bridge musitu_studio.gates56.test_durable_queue_schema \
  musitu_studio.gates56.test_gemini_canary_dispatch \
  musitu_studio.gates56.test_gemini_free_canary \
  musitu_studio.gates56.test_gemini_runtime_evidence \
  musitu_studio.gates56.test_modal_budget_observer
node --test musitu_studio/gates56/test_durable_queue_controller.mjs \
  musitu_studio/gates56/test_zero_payable_queue.mjs \
  musitu_studio/mix/test_free_quota_do.mjs
```

**Gate 5 OPEN · Gate 6 OPEN · 0/12 independent approvals · NO GO · $0 spend.**
