# CrowdLens Roadmap

*Updated 2026-12-12.* This is a prioritized capability roadmap, not fixed release dates or a quality certification. See [the capability manifest](docs/product-capabilities.md) for current boundaries and [the historical delivery ledger](docs/tasks/2026-10-10-delivery-sequence.md) for earlier verification receipts.

---

## Product Vision

**CrowdLens is a private, local-first decision flight simulator and counterfactual lab.**

Feed it your real documents (pricing memos, product specs, policy drafts, legal briefs, advisory notes), fork competing options, watch grounded stakeholders and budgets collide, verify every claim against verbatim source passages with SHA-256 provenance, and export an interactive brief that anyone can inspect in a browser with zero setup.

- **Local-first by default:** Sensitive documents stay on your hardware using Ollama or your own API key, with zero telemetry and explicit workflow request/time admission limits.
- **Evidence before theater:** Separate autonomous model actions from setup/scheduled inputs (`ActivityAccounting`), suppress unrequested percentages (`evidence_only` mode), ground persona stances in extracted graph edges, and preserve immutable report revisions alongside structured human claim reviews.
- **Public showcase without hosting overhead:** Ship a zero-backend, zero-LLM static interactive demo (`dist-demo/`) for custom-domain previews ahead of any optional multi-user hosting expansion.

---

## Current State (as of `main` `085dd99` + Phase 4 completion branch)

### Already implemented

| Capability | Current status | Remaining boundary |
| --- | --- | --- |
| Document/URL ingestion, versioned `Cases` & portable bundles | Implemented; Markdown/PDF/URL ingestion, case versions, version-to-version comparison, and `.crowdlens.zip` export/import with SHA-256 manifest verification (`PR #55`, export/bundle hardening in `PR #66`) | Independent extraction fidelity checks across PDF/HTML/URL corpora. |
| Dual-backend knowledge graph (SQLite & Neo4j), provenance & hybrid retrieval reranking | Implemented; zero-container embedded SQLite graph store (`GRAPH_BACKEND=sqlite`, `PR #52`), Neo4j scale-up backend, keyless `EMBEDDING_PROVIDER=none` workflow authorization (`PR #63`), single-pass small-doc graph path (`PR #64`), chunk provenance, SHA-256 hashes, configurable hybrid vector/keyword weights + graph-aware entity/centrality reranking + exponential temporal edge decay with `./scripts/crowdlens retrieval-eval` benchmark | Continuous evaluation on larger real-world corpora as new scenarios accumulate. |
| Stakeholder personas, dual-platform simulation, ensembles & Domain Arenas | Implemented; graph-grounded stance enforcement (`PR #47`), batched personas, pure-Python/random OASIS recsys, in-process `FastTwitterSimRunner` (`PR #64`, `PR #65`), multi-seed ensembles, `ActivityAccounting`, `Red-Team War Room` with live `[UNSUPPORTED BY SOURCES]` flagging (`PR #58`), `Pricing & Market Adoption Lab` wired to `EconomyStore` (`PR #58`), `Negotiation & Settlement Arena` with ZOPA & deadlock triggers (`PR #59`), OASIS/lifecycle/interview hardening (`PR #66`), keyless `vLLM`/`llama.cpp` support (`PR #68`), and first-class **Venice AI** provider (`PR #69`, `PR #70`) | Local Ollama hardware runs (`T06`) are intentionally deprioritized while focusing on hosted API workflows. |
| Counterfactual branching, Cross-Model Diff, Missing Evidence Radar & Forensic Canvas | Implemented; **Fork & Inject Event** with side-by-side Branch A vs. Branch B diff (`PR #56`), forked simulation allowance binding (`PR #65`), **Cross-Model Diff** (`/compare-models` UI + `/api/report/compare-models*` API computing consensus scores, forecast deltas, modal-outcome flips, stakeholder stance shifts, and citation Jaccard overlap), pre-run **Missing Evidence Radar** (`0–100` blind-spot score), and live bidirectional **Claim <-> Graph** highlighting (`PR #57`, diff/arena hardening in `PR #66`) | Independent human evaluation baseline (`T08`) remains open. |
| Reports, `evidence_only` mode, Fast-Track, Interactive Web Briefs & Static Demo | Implemented; GPT-5/reasoning-model compat (`PR #47`), tiered reasoning effort, parallel single-shot fast reports & 3-lane Fast-Track direct evidence flow (`PR #64`), `QUOTE_POST` grounding & Step 5 chat/diagnostics polish (`PR #70`), 1-click self-contained Interactive Web Brief export (`PR #53`), zero-backend static demo build with Project Atlas + BSL Cross-Model Diff showcase (`pnpm build:demo` -> `frontend/dist-demo/`), and automated GitHub Pages deployment workflow (`.github/workflows/deploy-demo.yml`) | Enabling Pages / custom-domain DNS on the repository (`ENABLE_DEMO_PAGES=true`) and `T08` human baseline remain operator actions. |
| Source-scoped proposals, immutable revisions, `HumanClaimReview` & Calibration Ledger | Implemented; side-by-side diff, clickable verbatim source excerpts, immutable child revisions, multi-reviewer disagreement tracking, and **Record Actual Outcome & Calibration Ledger** (Brier score, Brier Skill Score, persona/Radar postmortems, SVG Reliability Diagram — `PR #60`) | Real-world longitudinal case outcomes and independent human source-quality baseline (`T08`) remain open. |
| Headless CLI, Stdio MCP Server, Open Starter Benchmark Packs & CI Gates | Implemented; offline CLI (`./scripts/crowdlens`) with CI exit-code gates, `./scripts/crowdlens retrieval-eval`, zero-dependency stdio MCP server (`crowdlens mcp` — 7 tools + `crowdlens://benchmarks`), 5 reproducible Starter Benchmark Packs (`PR #61`), Markdown scorecard export (`PR #68`), repository-wide `pnpm lint` + `pnpm typecheck` CI gates (`PR #71`), verified Python `3.11` & `3.12` compatibility matrix, opt-in JSON structured logging (`LOG_FORMAT=json`), and SSE live progress streaming (`/api/stream/*`) | All Phase 4 runtime/observability engineering items are shipped. |
| Workflow admission, per-task model routing, pre-auth estimator & quickstart | Implemented; request/time ceilings with active workflow clock (`PR #64`), optional USD reservation admission, per-task model routing (`LLM_MODEL_ONTOLOGY/GRAPH/PROFILES/SIMULATION/REPORT/CHAT` with workflow `task_models` authorization), calibrated pre-authorization request/wall-time estimator (`POST /api/execution/estimate`) + safe UI local model switcher (`PR #68`), and `scripts/quickstart.sh` (`PR #51`) | Pre-authorization estimates and request limits are not provider billing caps or guarantees. |

### Known open quality & operational gaps

- **Independent human quality baseline (`T08`):** Measure source attribution, unsupported claims, omissions, and reviewer effort with human labels (`reviewer_kind=human`) on held-out packets.
- **Public GitHub Pages / custom-domain activation:** `frontend/dist-demo/` and `.github/workflows/deploy-demo.yml` are ready to publish; enable GitHub Pages (Actions source) and set `ENABLE_DEMO_PAGES=true` (plus optional custom domain) when ready to go public.
- **Local Ollama hardware acceptance (`T06`):** Intentionally deprioritized per operator direction (focusing on hosted API runs such as Venice AI); can be resumed anytime if local-model runs are needed.

---

## Forward Roadmap

### Phase 1 — Prove Local-First Quality & Launch Public Static Showcase

*Goal: Land verified fixes, prove end-to-end quality on local Ollama hardware, and publish a zero-cost live interactive demo on a custom domain.*

- [x] **Land PR #47 and PR #48** after reconciling [PR #45](https://github.com/alinojoumi8/crowdlens/pull/45) on `llm_client.py` and completing CrowdLens branding cleanup (`PR #54`).
- [ ] **Local Ollama end-to-end acceptance (`T06`):** Execute a fresh full workflow (ingest -> graph -> personas -> simulation -> evidence-only report -> proposal review) on a local Ollama model and verify zero hallucinated neutral stances, zero invented percentages on qualitative-only requests, zero `<tool_result>` leakage, and matching `simulated_hours`. *(Deferred until local-model runs are re-enabled.)*
- [ ] **First human source-quality baseline (`T08`):** Record human claim-review judgments and timing on held-out packets (replacing AI-only review stand-ins).
- [ ] **Deploy static interactive demo to custom domain:** Publish `frontend/dist-demo/` with SPA fallback and link the live showcase from [README.md](README.md). *(Static build and local verification shipped in `PR #48`.)*
- [x] **Fix pre-existing UI overflow bugs:** Resolved `Step5Interaction.vue` tab clipping at `1440px`, `ReportView.vue` header wrapping at `390px` (`PR #50`), `GraphPanel.vue` forensic detail banner offset (`PR #57`), and `HistoryDatabase.vue` mobile card stacking & tall-list scroll stability at `390px`.
- [x] **Streamline 1-command local quickstart:** Shipped `scripts/quickstart.sh` with preflight checks, Compose startup, `--gpu`, and `--manual` modes (`PR #51`).

*Exit criteria:* All three PRs reconciled/merged cleanly (`done`), UI regressions covered by tests and live Chromium checks (`done`), 1-command quickstart shipped (`done`); remaining human/ops gates are one recorded passing local Ollama E2E run (`T06`), human claim-review baseline (`T08`), and live custom-domain static demo hosting.

---

### Phase 2 — Zero-Friction Local Runtime & Shareable Web Briefs

*Goal: Eliminate Neo4j setup friction for first-time local users and turn the static demo engine into a viral sharing feature for every local run.*

- [x] **Embedded default graph store (Neo4j optional):** Shipped zero-container local SQLite graph storage (`SqliteGraphStorage`, `GRAPH_BACKEND=sqlite`) behind the existing graph storage boundary while preserving Neo4j as the scale-up backend for large graphs (`PR #52`).
- [x] **Portable `.crowdlens` project bundles:** Shipped `.crowdlens.zip` export and import packaging sources, graph, simulation logs, reports, and human reviews with SHA-256 manifest verification (`PR #55`).
- [x] **Local model auto-detection, safe UI model selector & calibrated pre-authorization estimator (`PR #51`, `PR #67`):** Startup model discovery (`GET /api/tags` for Ollama and `/v1/models` for `vLLM`/`llama.cpp`), missing-model pull hints, purpose-filtered model suggestions, `<7B` undersized-model warnings, RAM-aware quickstart defaults (`PR #51`), safe in-process UI model switching (`POST /api/status/select-local-model`), and calibrated pre-authorization request/wall-time estimates (`POST /api/execution/estimate`, `PR #67`).
- [x] **1-Click "Export Interactive Web Brief":** Generalized the static demo adapter so any completed project/report exports into a self-contained, zero-backend interactive HTML/ZIP brief (graph + personas + timeline + evidence-linked report + verbatim SHA-256 source excerpts + in-browser `HumanClaimReview`) (`PR #53`).

*Exit criteria:* Embedded zero-Neo4j graph backend (`PR #52`), portable `.crowdlens` bundles (`PR #55`), 1-click offline Interactive Web Brief export (`PR #53`), local model discovery + `<7B` warnings (`PR #51`), safe UI installed-model selection, and calibrated pre-authorization request/wall-time estimates (`PR #67`) are implemented and verified; live local-Ollama end-to-end acceptance (`T06`) remains tracked under Phase 1.

---

### Phase 3 — Decision Flight Simulator (Counterfactuals, Arenas & Forensic Canvas)

*Goal: Move beyond passive social-feed roleplay into an active counterfactual lab that changes real decisions.*

- [x] **Counterfactual Branching ("Git for Scenarios"):** Added **"Fork & Inject Event"** from any baseline scenario or round (price lock, price change, competitor move, or new policy document) while preserving persona identities and base graph memory (`PR #56`).
- [x] **Visual Branch A vs. Branch B Diff:** Implemented side-by-side branch comparison showing stakeholder stance flips (`opposing -> neutral`), resolved objections, emerging risks, and citations to driving source facts (`PR #56`).
- [x] **Domain-Native Arenas (alongside the social feed):**
  - *Red-Team War Room:* Structured adversarial debate between grounded personas where arguments lacking source support are live-flagged `[UNSUPPORTED BY SOURCES]` (`PR #58`).
  - *Pricing & Market Adoption Lab:* Connected `backend/app/services/economy.py` double-entry wallets, budgets, and switching costs to stakeholder actions (*keep, upgrade, downgrade, churn, switch*) producing adoption/retention/revenue curves alongside qualitative objections (`PR #58`).
  - *Negotiation & Settlement Arena:* Structured offer / counteroffer / walk-away rounds with reservation constraints, ZOPA detection, and deadlock triggers for commercial and legal scenarios (`PR #59`).
- [x] **Fused Forensic Canvas & Missing Evidence Radar:**
  - Live bidirectional **Claim <-> Graph** highlighting linking clicked report claims to supporting/contradicting D3 graph nodes, edges, and verbatim document passages (`PR #57`).
  - Pre-run **Missing Evidence Radar** inspecting the extracted graph before simulation and scoring structural blind spots (`0–100`) absent from uploaded documents (`PR #57`).

*Exit criteria:* **Complete.** Users can fork a scenario with an injected event, inspect a deterministic side-by-side Branch A vs. Branch B diff, run all three Domain-Native Arenas with live source-citation guards, audit missing evidence pre-run, and click report claims to highlight graph provenance.

---

### Phase 4 — Closed-Loop Calibration & Developer/Agent Ecosystem

*Goal: Build measurable, verifiable trust that generic chat interfaces and uncalibrated simulators cannot match.*

- [x] **"Record Actual Outcome" & Calibration Ledger:** Record actual outcomes on any `Case`, automatically computing Brier calibration scores, Brier Skill Score (BSS), SVG Reliability Diagram, and postmortems showing which persona/assumption predicted reality vs. which Missing Evidence Radar blind spot contributed to the miss (`PR #60`).
- [x] **Open Starter Benchmark Packs & Markdown Scorecard Generator (`PR #61`, `PR #67`):** Shipped 5 transparent, reproducible starter scenarios (`saas_pricing_shock`, `oss_license_change`, `product_recall_crisis`, `legal_motion_risk`, `regulatory_compliance_shift`) verifying stance accuracy, source fidelity, Missing Evidence Radar readiness, Domain Arena invariants, and wall time headlessly on embedded SQLite (`PR #61`), plus Markdown scorecard export via `crowdlens benchmark run all --scorecard` (`PR #67`), ready for Ollama vs. hosted API comparisons.
- [x] **Headless CLI (`./scripts/crowdlens`) & Stdio MCP Server (`crowdlens mcp`):** Enabled developers, CI pipelines, and AI coding agents to trigger CrowdLens Missing Evidence Radar audits, Red-Team War Room debates, claim checks, Domain Arenas, benchmarks, and Calibration Ledger inspection programmatically via CLI exit-code gates or 7 MCP tools + `crowdlens://benchmarks` (`PR #61`).
- [x] **First-class `vLLM`, `llama.cpp` & `Venice AI` provider support (`PR #68`, `PR #69`, `PR #70`):** Added keyless OpenAI-compatible runtime support (`LLM_DEFAULT_PROVIDER=vllm|llamacpp`), Venice AI provider with `venice_parameters` control, `/v1/models` readiness discovery, `<7B` chat warnings, and safe in-UI local model switching alongside Ollama.
- [x] **Cross-Model Comparison ("Model Diff"):** Compare any two completed reports side by side (`/compare-models` UI + `/api/report/compare-models*` API + offline static demo showcase) with consensus scoring, forecast probability deltas, modal-outcome flip alerts, stakeholder stance shifts, and citation Jaccard overlap.
- [x] **Per-Task Model Routing, Hybrid Retrieval Reranking & CI Lint/Typecheck Gates:** Configurable `LLM_MODEL_*` task routing with workflow `task_models` authorization, hybrid vector/keyword weighting + graph-aware entity/centrality reranking + exponential temporal edge decay verified by `./scripts/crowdlens retrieval-eval`, and automated `pnpm lint` + `pnpm typecheck` CI gates.
- [x] **Python 3.12 compatibility, JSON structured logging & SSE live progress streaming:** Verified full locked dependency install (`camel-oasis==0.2.5`, `camel-ai==0.2.78`, `torch`, `PyMuPDF`, `neo4j`) and full pytest suite on Python `3.12` alongside `3.11` (wired into CI matrix), added opt-in `LOG_FORMAT=json` structured logging enriched with `request_id`/`workflow_id`, and added Server-Sent Events progress streaming (`/api/stream/{report,simulation,task}/<id>` + `subscribeProgressStream`).
- [ ] **Remaining human evaluation item:**
  - Record an independent human claim-review baseline (`T08`) on the validated blinded packets (`evaluate_evidence_quality.py` `206/206` structural pass; `score_evidence_quality_reviews.py` verified on 4 pending packets).

*Exit criteria:* All Phase 4 engineering capabilities — Calibration Ledger (`PR #60`), Starter Benchmark Packs + CLI + MCP server (`PR #61`, `PR #68`), Venice AI & keyless local server support (`PR #68`–`#70`), Cross-Model Diff (live-verified across Venice DeepSeek vs. MiniMax M3), per-task model routing, hybrid retrieval reranking + temporal decay benchmark, static demo GitHub Pages deploy workflow, `pnpm lint`/`pnpm typecheck` CI gates (`PR #71`), Python 3.12 CI matrix, JSON structured logging, and SSE live streaming — are implemented and verified. Remaining open item is independent human reviewer labeling (`T08`).

---

## Deferred: Optional Hosted Multi-User Expansion

These items remain intentionally deferred while CrowdLens prioritizes local-first adoption and static-demo distribution. Each requires an explicit product decision and separate acceptance gate before shipping:

- [ ] Hosted beta networking, least-privilege secret storage, and minimal public diagnostics (`B11` remaining slice).
- [ ] Production IdP/MFA/recovery, second-device HTTPS verification, and multi-tenant isolation (`B10` remaining slice).
- [ ] Authorized production release, rollback, and operator handoff rehearsal (`T12`).
- [ ] Plugin interfaces for custom extractors/arenas/report templates, Kubernetes/Helm packaging, fine-tuned extraction models, and voice/mobile clients.

---

## Hardware Guidance & Contributing

- **Hardware sizing:** Model/hardware pairings in [README.md](README.md) are starting points, not guaranteed quality or speed tiers. Context window, quantization, concurrency, and local RAM/VRAM affect reliability; measure on a fixed workload before promising performance.
- **Contributing (AGPL-3.0):** High-value contributions include local Ollama/vLLM runtime testing, embedded graph storage, counterfactual UI/diffing, held-out source-quality evaluations, and regression tests. See [GitHub Issues](https://github.com/alinojoumi8/crowdlens/issues) and [the ECC workflow](docs/ECC-WORKFLOW-PLAN.md).

---

## Historical Verification & Audit Baseline (October–November 2026)

Preserved references from prior verification cycles (each retains its own candidate revision identity and is not a blanket certification of current `main`):

- **Runtime identity, serving & coordinated recovery (`898bb25`, 2026-10-11):** [delivery ledger](docs/tasks/2026-10-10-delivery-sequence.md), [coordinated recovery rehearsal](docs/audits/2026-10-10-coordinated-recovery.md), [recovery & retention boundaries](docs/recovery-retention.md), [Neo4j reconnect rehearsal](docs/audits/2026-10-11-recovery-retention.md), [release verification](docs/audits/2026-10-02-milestone5-release-verification.md).
- **Workflow admission & browser acceptance (`7f4d68e`, 2026-10-02–10-03):** [workflow execution contract](docs/workflow-execution.md), [control recovery](docs/audits/2026-10-03-control-recovery.md), [ECC handoff](docs/audits/2026-10-02-ecc-milestones-3-5.md), [H1 integration review](docs/audits/2026-10-02-h1-integration-review.md), [browser QA](docs/audits/2026-10-02-milestone4-browser-qa.md), [visible-browser acceptance plan](docs/visible-browser-acceptance.md).
- **Source grounding, evidence-only reports & proposal contracts (2026-10-03–10-10):** [live Cedarbrook run](docs/audits/2026-10-03-live-cedarbrook.md), [report reliability](docs/audits/2026-10-03-report-reliability.md), [semantic review](docs/audits/2026-10-03-semantic-review.md), [source review v2](docs/evaluations/2026-10-03-source-review-v2.md), [source coverage repair](docs/audits/2026-10-03-source-coverage-repair.md), [draft contract completion](docs/audits/2026-10-04-draft-contract-completion.md), [output reliability](docs/audits/2026-10-05-output-reliability.md), [conditional fidelity](docs/audits/2026-10-05-conditional-fidelity.md), [conditional completion](docs/audits/2026-10-05-conditional-completion.md), [focused correction & participants](docs/audits/2026-10-10-focused-correction-participants.md), [wording corrections](docs/audits/2026-10-10-wording-corrections.md), [evidence-only reports](docs/audits/2026-10-10-evidence-only-reports.md).
- **Production-readiness roadmap (historical beta plan, 2026-10-14):** [2026-10-14 production-readiness roadmap](docs/tasks/2026-10-14-production-readiness-roadmap.md).
