# CrowdLens Roadmap

*Updated 2026-12-03.* This is a prioritized capability roadmap, not fixed release dates or a quality certification. See [the capability manifest](docs/product-capabilities.md) for current boundaries and [the historical delivery ledger](docs/tasks/2026-10-10-delivery-sequence.md) for earlier verification receipts.

---

## Product Vision

**CrowdLens is a private, local-first decision flight simulator and counterfactual lab.**

Feed it your real documents (pricing memos, product specs, policy drafts, legal briefs, advisory notes), fork competing options, watch grounded stakeholders and budgets collide, verify every claim against verbatim source passages with SHA-256 provenance, and export an interactive brief that anyone can inspect in a browser with zero setup.

- **Local-first by default:** Sensitive documents stay on your hardware using Ollama or your own API key, with zero telemetry and explicit workflow request/time admission limits.
- **Evidence before theater:** Separate autonomous model actions from setup/scheduled inputs (`ActivityAccounting`), suppress unrequested percentages (`evidence_only` mode), ground persona stances in extracted graph edges, and preserve immutable report revisions alongside structured human claim reviews.
- **Public showcase without hosting overhead:** Ship a zero-backend, zero-LLM static interactive demo (`dist-demo/`) for custom-domain previews ahead of any optional multi-user hosting expansion.

---

## Current State (as of `main` `f2f0999`)

### Already implemented on `main`

| Capability | Current status | Remaining boundary |
| --- | --- | --- |
| Document/URL ingestion & versioned `Cases` | Implemented; Markdown ingestion, case versions, and version-to-version comparison | Independent extraction fidelity checks across PDF/HTML/URL corpora. |
| Neo4j knowledge graph, provenance & embeddings | Implemented; chunk provenance, SHA-256 hashes, embedding status/repair/benchmark | Requires external Neo4j today; embedded zero-setup graph default planned in Phase 2. |
| Stakeholder personas, dual-platform simulation & ensembles | Implemented; capped type-aware selection, multi-seed ensembles, `ActivityAccounting`, optional `Economic Twin` (`economy.py`) | Social-feed arena only today; domain arenas and economic-to-adoption wiring planned in Phase 3. |
| Root reports, `evidence_only` mode & recovery | Implemented; progress polling, resume, section regeneration, frozen forecast authority | Independent human quality ratings (`T08`) and live local Ollama retest remain open. |
| Source-scoped proposals, immutable revisions & `HumanClaimReview` | Implemented; side-by-side diff, clickable verbatim source excerpts, immutable child revisions, multi-reviewer disagreement tracking & ZIP export | Cross-packet real-model reliability and human evaluation baseline remain open. |
| Workflow admission, Stop, `/api/status` & recovery | Implemented; request/time ceilings, optional USD reservation admission, disk/provider readiness, coordinated cold restore rehearsal | Admission estimates are not provider billing caps; lossless mid-run restart is not promised. |

### CI-green in open Draft PRs (pending CodeRabbit review & merge)

- **[PR #47](https://github.com/alinojoumi8/crowdlens/pull/47) (`fix/output-quality-and-model-compat`):** GPT-5 & reasoning-model JSON hardening (`openai_chat_compat.py`, `LLMClient.chat_json`), graph-grounded neutral-stance enforcement (`stance.py`, `SimulationConfigGenerator`), automatic `evidence_only` enforcement for qualitative-only requests plus zero-section outline fallback, `<tool_result>` leakage stripping/validation, and `simulated_hours` API/UI alignment.
- **[PR #48](https://github.com/alinojoumi8/crowdlens/pull/48) (`feat/static-interactive-demo`):** Opt-in zero-backend static demo build (`pnpm build:demo` -> `frontend/dist-demo/`) driving CrowdLens's real 5-step Vue workbench on the fictional *Project Atlas* scenario with zero live LLM calls, Evidence-Only vs. 5-Seed Forecast switching, in-browser `HumanClaimReview`, immutable revision creation, and deployment docs.
- **Needs triage:** **[PR #45](https://github.com/alinojoumi8/crowdlens/pull/45)** (`fix/general-mode-and-halted-personas`) overlaps PR #47 on `backend/app/utils/llm_client.py` and has open CodeRabbit findings to reconcile before merging.

### Known open quality & UI gaps

- **Live local Ollama end-to-end verification (`T06`):** Run one full fictional workflow on a local Ollama model after PR #47 lands to supersede the failed 2026-10-29 local Qwen run.
- **Independent human quality baseline (`T08`):** Measure source attribution, unsupported claims, omissions, and reviewer effort with human labels (`reviewer_kind=human`) on held-out packets.
- **Two pre-existing UI layout overflows:** Right-pane tab clipping in `Step5Interaction.vue` at `1440px` (`Send survey to the world` clipped), and fixed `60px` `.app-header` overlap in `ReportView.vue` at `390px` mobile width.

---

## Forward Roadmap

### Phase 1 — Prove Local-First Quality & Launch Public Static Showcase

*Goal: Land verified fixes, prove end-to-end quality on local Ollama hardware, and publish a zero-cost live interactive demo on a custom domain.*

- [ ] **Land PR #47 and PR #48** after completing CodeRabbit review and reconciling [PR #45](https://github.com/alinojoumi8/crowdlens/pull/45) on `llm_client.py`.
- [ ] **Local Ollama end-to-end acceptance (`T06`):** Execute a fresh full workflow (ingest -> graph -> personas -> simulation -> evidence-only report -> proposal review) on a local Ollama model and verify zero hallucinated neutral stances, zero invented percentages on qualitative-only requests, zero `<tool_result>` leakage, and matching `simulated_hours`.
- [ ] **First human source-quality baseline (`T08`):** Record human claim-review judgments and timing on held-out packets (replacing AI-only review stand-ins).
- [ ] **Deploy static interactive demo to custom domain:** Publish `frontend/dist-demo/` with SPA fallback and link the live showcase from [README.md](README.md).
- [ ] **Fix pre-existing UI overflow bugs:** Resolve `Step5Interaction.vue` tab clipping at `1440px` and `ReportView.vue` header wrapping at `390px`.
- [ ] **Streamline 1-command local quickstart:** Provide a single verified local startup path (Ollama + Neo4j Compose profile / quickstart script) so visitors moving from the live demo to local install succeed in minutes.

*Exit criteria:* All three PRs reconciled/merged cleanly, one recorded passing local Ollama E2E run with human claim-review packet, live static demo reachable on custom domain with 0 console/network errors, and both UI regressions covered by tests.

---

### Phase 2 — Zero-Friction Local Runtime & Shareable Web Briefs

*Goal: Eliminate Neo4j setup friction for first-time local users and turn the static demo engine into a viral sharing feature for every local run.*

- [ ] **Embedded default graph store (Neo4j optional):** Add a zero-container local graph backend (SQLite / embedded graph store behind the existing graph storage boundary) for quick single-machine workspaces while preserving Neo4j as the scale-up backend for large graphs.
- [ ] **Portable `.crowdlens` project bundles:** Package a project's sources, graph, simulation logs, reports, and human reviews cleanly for backup or handoff without manual database dumps.
- [ ] **Ollama model & hardware auto-detection:** Query local Ollama (`GET /api/tags`) on startup, auto-select installed chat + embedding models, warn honestly when a model is undersized or lacks JSON reliability, and show an estimated runtime before authorization.
- [ ] **1-Click "Export Interactive Web Brief":** Generalize PR #48's static adapter so any local user can export any completed project/report into a self-contained, zero-backend static web bundle (graph + personas + timeline + evidence-linked report + verbatim SHA-256 source excerpts + in-browser `HumanClaimReview`) ready to share with teammates, clients, or co-counsel.

*Exit criteria:* Fresh local user runs a 3-document scenario end-to-end using only Python/Node + Ollama (no Docker/Neo4j required), and exports a completed report into a standalone static bundle that opens cleanly offline with zero backend calls.

---

### Phase 3 — Decision Flight Simulator (Counterfactuals, Arenas & Forensic Canvas)

*Goal: Move beyond passive social-feed roleplay into an active counterfactual lab that changes real decisions.*

- [ ] **Counterfactual Branching ("Git for Scenarios"):** Add **"Fork & Inject Event"** from any baseline scenario or round (e.g., add a legacy price lock, change price point, inject a competitor move, or add a new document) while keeping persona identities and base graph memory intact.
- [ ] **Visual Branch A vs. Branch B Diff:** Compare forked branches side by side — showing which stakeholders flipped stance (`opposing -> neutral`), which objections resolved, which new risks emerged, and exact citations to the source facts driving the shift.
- [ ] **Domain-Native Arenas (alongside the social feed):**
  - *Red-Team War Room:* Structured adversarial debate between grounded personas where arguments lacking source support are live-flagged `[UNSUPPORTED BY SOURCES]`.
  - *Pricing & Market Adoption Lab:* Connect `backend/app/services/economy.py` wallets, budgets, and switching costs to stakeholder actions (*keep, upgrade, downgrade, churn, switch*) to produce tangible adoption/retention curves alongside qualitative objections.
  - *Negotiation & Settlement Arena:* Structured offer / counteroffer / walk-away rounds with reservation constraints and deadlock triggers for commercial and legal scenarios.
- [ ] **Fused Forensic Canvas & Missing Evidence Radar:**
  - Live bidirectional **Claim <-> Graph** highlighting: clicking any claim in the report highlights its supporting or contradicting entity nodes, edges, and verbatim document passages in the D3 graph.
  - Pre-run **Missing Evidence Radar**: inspect the extracted graph before running a simulation and surface key structural blind spots absent from the uploaded documents (e.g., missing revenue split, missing competitor pricing, unrepresented stakeholder side).

*Exit criteria:* A user can fork a scenario with one injected policy change, inspect a deterministic visual stance/objection diff between Branch A and Branch B, run at least one non-social arena (War Room or Pricing Lab) with real source-citation guards, and click any report claim to highlight its graph provenance.

---

### Phase 4 — Closed-Loop Calibration & Developer/Agent Ecosystem

*Goal: Build measurable, verifiable trust that generic chat interfaces and uncalibrated simulators cannot match.*

- [ ] **"Record Actual Outcome" & Calibration Ledger:** Record what actually happened 30/60/90 days later on any `Case`, automatically computing Brier calibration scores and postmortems showing which persona/assumption predicted reality vs. which missing document caused the miss.
- [ ] **Open Local-Model Benchmark Packs:** Ship 5 transparent, reproducible starter scenarios (SaaS Pricing Shock, Open-Source License Change, Product Recall Crisis, Legal Motion Risk, Regulatory Compliance Shift) to benchmark local Ollama models vs. hosted APIs on source fidelity, stance accuracy, and latency.
- [ ] **Headless CLI (`crowdlens run`) & MCP Server:** Allow developers, CI pipelines, and AI coding agents to trigger CrowdLens red-teams and evidence audits programmatically against PRDs, RFCs, architecture docs, and policy drafts.
- [ ] **Retrieval & runtime engineering backlog (measured against fixed baselines):**
  - Verify Python 3.12+ compatibility for the pinned CAMEL/OASIS dependency set (Python 3.11 remains the verified baseline until then).
  - Evaluate hybrid-search weights, graph-aware reranking, temporal edge decay, and per-task model routing against held-out extraction/retrieval benchmarks.
  - Verify vLLM and `llama.cpp` server compatibility before listing them as supported backends.
  - Add optional JSON structured logging and WebSocket progress only where measured polling/diagnostics fall short.

*Exit criteria:* At least 5 reproducible benchmark packs runnable headlessly on Ollama with published scorecards (source fidelity, stance accuracy, wall time), and working outcome-calibration tracking on `Cases`.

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
