# Studio unified source handoff — NOT RELEASE

Canonical source remains `musitu_studio/`. Parent: `f842e59f497c5d4b4ec8ff49b7d4f0068c4688bc`. This source continuation combines C11 reconciliation, C02 restricted GLB inspection, MSL V2.0/V2.1 asset revisions and MIX free-only atomic quota candidate. No other product code or workflow is changed. Original private archives and owner evidence are not published. Read `AGENT_COMMAND.md`, `ASSET_ARCHITECTURE.md`, `MSL_ARCHITECTURE.md`, and `INFRASTRUCTURE_RESEARCH.md`. The design texts are historical; current source/manifest and gate policy take precedence. Static model quota ceilings are metadata, not live quota or dispatch authorization. No new native Blender execution, provider dispatch, payment or deployment. Gate 5/6 OPEN; 0/12 independent approvals; release NO-GO.

Verify `python -B musitu_studio/docs/engineering_handoff_20261204/verify_source.py` from repository root. Run focused suites locally without credentials or network:

```sh
python -B -m unittest discover -s musitu_studio/studio/asset_intelligence/tests
python -B -m unittest discover -s musitu_studio/studio/msl_v2/tests
python -B -m unittest discover -s musitu_studio/studio/msl_v21/tests
python -B -m unittest discover -s musitu_studio/mix -t . -p 'test_*.py'
python -B -m unittest discover -s musitu_studio/gates56 -p 'test_*.py'
node --experimental-sqlite --test musitu_studio/gates56/test_*.mjs musitu_studio/mix/test_*.mjs
```

Prior combined local result: 238 Python and 68 Node tests pass; SQLite ResourceWarnings persist. Missing `jose` edge dependency remains unresolved; Neon and edge were not rerun in this handoff. No execution or acceptance authority is conferred. Continue actual implementation in the same repository; do not merge or activate workflows without separate approval.
