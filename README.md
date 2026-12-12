<div align="center">

<img src="./docs/images/readme/crowdlens-hero.jpg" alt="A magnifying lens over a miniature crowd gathered around an orange product box" width="100%"/>

# CrowdLens

### Test your idea on a simulated crowd before you take it to market.

Give CrowdLens your pitch, pricing page, or launch post. It builds a crowd of AI
participants from your own sources, lets them react, and shows you the
conversation and the evidence behind the analysis.

[![CI](https://github.com/alinojoumi8/crowdlens/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/alinojoumi8/crowdlens/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)
![Python 3.11 | 3.12](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
![Node 22](https://img.shields.io/badge/Node-22-339933?logo=nodedotjs&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

[Quick start](#quick-start) · [How it works](#how-it-works) · [What you can test](#what-you-can-test) · [Limits](#a-rehearsal-not-a-crystal-ball) · [Docs](#documentation)

</div>

<p align="center">
  <img src="./docs/images/readme/crowdlens-report.png" alt="A CrowdLens scenario report with a summary, outcome estimates, a section list, and report checks" width="100%"/>
</p>
<p align="center"><sub>A report from a fictional city policy scenario. The same workflow runs on a product pitch, a pricing page, or a launch post. Generated analysis is not a verified forecast.</sub></p>

## Why CrowdLens

Most ideas meet their audience on launch day. By then the product is built, the
campaign is paid for, and the pricing page is public. If people react badly, you
learn it late and at full price.

CrowdLens moves that moment earlier. You describe your idea with the documents
you already have. CrowdLens reads them and maps the people and groups they
mention: customers, competitors, critics, partners. It turns them into simulated
participants and lets them talk. You watch where the conversation goes, read an
analysis that points back to your sources, and ask the participants your own
questions.

Then you change the idea and run it again. You see where your idea could go
before you commit to it.

| The usual way | With CrowdLens |
| --- | --- |
| You learn the objections after you launch. | You read simulated objections before you spend. |
| You get one launch and one result. | You change an assumption and run the scenario again. |
| Feedback comes from one person at a time. | Participants react to your idea and to each other. |
| An analysis asks you to trust it. | The report shows source excerpts, so you can check the claims. |

## What you can test

- **A new product idea.** Upload the pitch deck or the product brief. Inspect the pre-run **Missing Evidence Radar** for blind spots, then explore which groups get interested, which groups push back, and what they ask first.
- **A pricing change.** Upload the pricing page and announcement. Run the **Pricing & Market Adoption Lab** (backed by double-entry wallet & switching-cost accounting) or **Fork & Inject Event** to diff two pricing options side by side.
- **A launch message or policy draft.** Stress-test arguments in the **Red-Team War Room** (where claims lacking document support are live-flagged `[UNSUPPORTED BY SOURCES]`) and click any report claim to highlight its knowledge-graph provenance.
- **A commercial or legal negotiation.** Explore offers, counteroffers, ZOPA overlap, and deadlock triggers in the **Negotiation & Settlement Arena**.
- **Cross-Model Diff & Calibration:** Run the same scenario through multiple LLM providers or models and open **Model Diff** (`/compare-models`) to inspect consensus scores, forecast probability deltas, modal-outcome flip alerts, stakeholder stance shifts, and citation Jaccard overlap.
- **Automated PRDs & RFCs in CI or coding agents.** Run the headless CLI (`./scripts/crowdlens`), evaluate hybrid retrieval reranking (`./scripts/crowdlens retrieval-eval`), or connect the stdio MCP server (`crowdlens mcp`) directly from your editor or pipeline.

## How it works

```mermaid
flowchart LR
    A["Your sources<br/>pitch · brief · pricing page · links"] --> B["Source graph<br/>people · topics · relationships"]
    B --> C["Simulated<br/>participants"]
    C --> D["Conversation<br/>posts and responses"]
    D --> E["Report<br/>with source excerpts"]
    E --> F["Follow-up<br/>chat · interviews · surveys"]
```

1. **Connect your sources.** Upload PDF, Markdown, or text files, or paste website links. Describe the scenario you want to explore. CrowdLens organizes the people, topics, and relationships into a source-linked knowledge graph (on embedded SQLite or Neo4j) and runs the **Missing Evidence Radar** to surface structural blind spots before simulation starts.
2. **Set up participants.** CrowdLens creates simulated participants with graph-grounded stances. You select who takes part and choose the scenario settings.
3. **Explore reactions & counterfactuals.** Run participants on the dual-platform social feed or in a **Domain Arena** (*Red-Team War Room*, *Pricing & Market Adoption Lab*, or *Negotiation & Settlement Arena*), and **Fork & Inject Event** to compare Branch A vs. Branch B side by side.
4. **Review the report & share offline.** Read a structured analysis with verbatim SHA-256 source excerpts and bidirectional **Claim ↔ Graph** highlighting. Choose **Evidence-only** for zero forecast percentages, export a 1-click **Interactive Web Brief** or portable `.crowdlens.zip` bundle, and later record real-world results in the **Calibration Ledger** (Brier score & postmortems).
5. **Ask follow-up questions.** Chat with the report assistant, talk to one participant, or send a survey to the simulated crowd. Agent interviews require an available simulation environment.

A report is a draft that you can improve. **Draft with sources** proposes a
corrected section with a claim ledger and the original excerpts. **Save as new
revision** keeps your original report unchanged.

<details>
<summary>The full workflow, step by step</summary>

1. **Upload** — Provide PDF, Markdown, or text files and/or website URLs with a scenario requirement. CrowdLens stores source documents, creates project/case-version metadata, and generates an ontology.
2. **Graph** — Build entities, relationships, and source-linked chunks in Neo4j. Inspect graph progress and embedding readiness before continuing.
3. **Scenario** — Select entities and settings, generate agent profiles, and prepare the simulation configuration. Agent count and behavior depend on the sources and settings.
4. **Simulation** — Run agents on the selected simulated platform and inspect effective settings, unique posts, model actions and separately labelled initial/scheduled inputs. Run metadata and artifacts persist; file-backed agent memory and optional Neo4j memory updates do not guarantee complete history or lossless restart continuity.
5. **Report** — Generate a structured analysis with bounded original-source excerpts and actual simulation actions distinguished from graph/persona paraphrases and input posts. Choose **Evidence-only report (no forecast percentages)** before generation, or **Generate evidence-only report** in report tools, to analyze sources and hypothetical activity without numerical outcome forecasts. Otherwise new reports save provenance and freeze the forecast before prose so the headline table and panel share one authority. Inspect source evidence and review warnings; mechanical checks and report completion do not certify factual correctness.
6. **Proposal review** — On an eligible saved report, use **Draft with sources** to review a proposed section, summary changes, claim ledger, original excerpts and precise validation findings. Private diagnostics retain completion text and parsed model output. **Save as new revision** preserves the parent and creates a separate immutable report that remains `needs_review`.
7. **Saved human judgments** — Reopen a saved proposal and use **Record your review** to retain claim ratings, source references, notes, omissions and optional measured time. Review versions and disagreements survive reloads; export the frozen packet and labels using the existing rubric. [Review guide](docs/human-claim-review.md).

Report chat and agent interviews are optional follow-up tools. Agent interviews
require an available simulation environment. See the
[capability manifest](docs/product-capabilities.md) for API contracts, persistence
boundaries, current verification evidence, and remaining gaps.

</details>

<p align="center">
  <img src="./docs/images/readme/crowdlens-follow-up.png" alt="The CrowdLens follow-up screen with the report on the left and chat, interview, and survey tools on the right" width="100%"/>
</p>
<p align="center"><sub>Step 5: ask the report assistant, one participant, or the whole simulated crowd.</sub></p>

## You stay in control

- **Local-first & zero-container option.** Run completely locally with embedded SQLite (`GRAPH_BACKEND=sqlite`) — no external Neo4j required — or scale up with Docker Compose (Ollama + Neo4j). Keyless local open-weight servers are supported out of the box for **Ollama**, **vLLM**, and **llama.cpp** (`LLM_DEFAULT_PROVIDER=ollama|vllm|llamacpp`, no API key required), with live installed-model discovery and safe in-UI local model switching. Hosted generation and embedding providers are optional; enabling them sends only the corresponding inputs to the configured provider. Website ingestion and optional market lookups also require network access.
- **You set the limits.** Before generation starts, CrowdLens shows a calibrated pre-authorization request and wall-time estimate, and you explicitly authorize a maximum number of requests and minutes for the workflow. Estimates and request limits are not provider billing caps or guarantees.
- **Open source.** CrowdLens is AGPL-3.0. You can read the code that produces your report.

## A rehearsal, not a crystal ball

CrowdLens is a place to rehearse. It does not predict the future.

- Simulated participants are AI models. They are not your real customers.
- Simulation output is generated behavior, not a verified forecast of real people or markets.
- Reports show their sources, but mechanical checks and report completion do not certify factual correctness. Review source attribution and factual claims before using a report to inform a decision.

Use CrowdLens to find the questions, objections, and blind spots early. Then
take them to real people.

## Quick Start

You need Docker and Docker Compose (or Python 3.11 / 3.12 + `uv` + Node 22 + `pnpm` for
local development with `--manual`). Optional `LOG_FORMAT=json` enables single-line JSON structured logs enriched with `request_id` and `workflow_id`, and `/api/stream/{report,simulation,task}/<id>` provides live Server-Sent Events (SSE) progress streaming alongside polling. For full configuration details, see
[Setup and configuration](docs/setup.md).

The container serves the built frontend and API with Gunicorn. See the
[production release and rollback guide](docs/CI-AND-RELEASE-WORKFLOW.md) for
image verification, upload ownership, release gates and recovery.

### 1-command local quick start

```bash
git clone https://github.com/alinojoumi8/crowdlens.git crowdlens
cd crowdlens
./scripts/quickstart.sh
```

`scripts/quickstart.sh` runs a preflight check, creates `.env` from `.env.example`
with a generated `NEO4J_PASSWORD` and Docker service URLs if `.env` does not exist
(existing `.env` files are preserved), selects a RAM-appropriate local Ollama
model, starts the Compose stack, and pulls any missing local models.

Useful flags:

- `./scripts/quickstart.sh --check` — read-only preflight check (inspects Docker/toolchain, `.env`, RAM, and local Ollama models without making changes)
- `./scripts/quickstart.sh --model qwen2.5:14b` — pick a lighter local chat model
- `./scripts/quickstart.sh --gpu` — enable NVIDIA GPU acceleration via `docker-compose.gpu.yml`
- `./scripts/quickstart.sh --manual` — launch local Python/Node dev servers against host Ollama and Neo4j

Open `http://localhost:3000` — that's it.

<details>
<summary>Manual Docker Compose commands</summary>

```bash
cp .env.example .env

# Generate a password, then paste it into NEO4J_PASSWORD= in .env
openssl rand -hex 24

# For local Ollama in Docker, set these two values in .env:
# LLM_BASE_URL=http://ollama:11434/v1
# OPENAI_API_BASE_URL=http://ollama:11434/v1
# For MiniMax M3, use the hosted configuration in docs/setup.md instead.

# Start all services in CPU-compatible mode
CROWDLENS_BUILD_REVISION="$(git rev-parse HEAD)" docker compose up -d --build

# Pull the required models into Ollama
docker compose exec ollama ollama pull qwen2.5:32b
docker compose exec ollama ollama pull nomic-embed-text
```

All published ports bind to loopback. To opt into NVIDIA GPU acceleration,
start the same stack with the GPU override:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

</details>

Local models need a capable machine. See the
[hardware requirements](docs/setup.md#hardware-requirements) for memory, VRAM,
and lighter model options.

### Keyless local open-weight servers (`Ollama`, `vLLM`, `llama.cpp`)

CrowdLens works out of the box with local OpenAI-compatible servers without setting `LLM_API_KEY`:

- **Ollama:** `LLM_DEFAULT_PROVIDER=ollama`, `LLM_BASE_URL=http://localhost:11434/v1` (probes `/api/tags`).
- **vLLM:** `LLM_DEFAULT_PROVIDER=vllm`, `LLM_BASE_URL=http://localhost:8000/v1` (probes `/v1/models`).
- **llama.cpp (`llama-server`):** `LLM_DEFAULT_PROVIDER=llamacpp` (or `llama.cpp`), `LLM_BASE_URL=http://localhost:8080/v1` (probes `/v1/models`).

Hosted OpenAI-compatible and Anthropic-compatible providers are also supported, including **Venice AI** (`LLM_DEFAULT_PROVIDER=venice`, `VENICE_API_KEY`, `VENICE_BASE_URL=https://api.venice.ai/api/v1`, with `/v1/models` readiness probing and automatic `venice_parameters` control). Optional **per-task model routing** (`LLM_MODEL_ONTOLOGY`, `LLM_MODEL_GRAPH`, `LLM_MODEL_PROFILES`, `LLM_MODEL_SIMULATION`, `LLM_MODEL_REPORT`, `LLM_MODEL_CHAT`) lets you pair faster models for graph/simulation steps with stronger synthesis models for final reports on the same authorized endpoint.

Once reachable, the Readiness panel lists detected models and allows switching the active in-process model to any installed local model without modifying `.env` or triggering hidden downloads.

### Zero-setup CLI, MCP server & static demo (no Docker or local LLM required)

```bash
# Run all 5 deterministic Starter Benchmark Packs on embedded SQLite
./scripts/crowdlens benchmark run --pack all

# Export a Markdown benchmark scorecard across all 5 starter packs
./scripts/crowdlens benchmark run all --scorecard -o scorecard.md

# Evaluate graph-aware temporal retrieval reranking against the baseline
./scripts/crowdlens retrieval-eval --format markdown

# Run repository lint & static typecheck gates
UV_PYTHON=3.11 pnpm lint && UV_PYTHON=3.11 pnpm typecheck

# Audit a PRD, RFC, or policy draft with Missing Evidence Radar + Red-Team War Room
./scripts/crowdlens run docs/my-prd.md --requirement "Evaluate Q3 pricing rollout risks" --min-radar-score 60

# Start the stdio MCP server (7 tools + crowdlens://benchmarks) for coding agents
./scripts/crowdlens mcp

# Build the zero-backend static interactive demo (writes to frontend/dist-demo/)
pnpm build:demo && pnpm preview:demo
```

See [Headless CLI, MCP server & benchmark packs](docs/cli-and-mcp.md) and
[Static interactive demo deployment](docs/static-demo.md) for full details.

## Documentation

- [Setup and configuration](docs/setup.md) — manual install, providers, architecture, hardware, development checks
- [Headless CLI, MCP server & benchmark packs](docs/cli-and-mcp.md) — offline CLI CI gates, stdio MCP tools, and 5 starter benchmark packs
- [Static interactive demo deployment](docs/static-demo.md) — zero-backend `dist-demo/` showcase build and custom-domain hosting
- [Product capabilities, contracts, and verification gaps](docs/product-capabilities.md)
- [Architecture](docs/architecture.md)
- [Evidence-first report proposals and revisions](docs/evidence-first-reports.md)
- [Workflow request/time authorization and Stop contract](docs/workflow-execution.md)
- [Roadmap](ROADMAP.md)
- [Verification history](docs/verification-history.md)

<details>
<summary>All documentation</summary>

- [Report reliability tasks and fresh actual-provider acceptance](docs/audits/2026-10-03-report-reliability.md)
- [Completed corrective task checklist](docs/tasks/2026-10-03-report-reliability.md)

- [Control/recovery repairs and exact-candidate synthetic verification](docs/audits/2026-10-03-control-recovery.md)
- [Previous fictional live-run request accounting](docs/audits/2026-10-03-bike-lane-request-accounting.md)
- [Real MiniMax browser tests, saved revision, blocked drafts and remaining gaps](docs/audits/2026-10-03-live-cedarbrook.md)
- [Visible-browser acceptance plan and execution status](docs/visible-browser-acceptance.md)
- [Workflow request/time authorization and Stop contract](docs/workflow-execution.md)
- [Product capabilities, contracts, and verification gaps](docs/product-capabilities.md)
- [ECC workflow and adoption plan](docs/ECC-WORKFLOW-PLAN.md)
- [Local ECC execution handoff and exact-candidate verification](docs/audits/2026-10-02-ecc-milestones-3-5.md)
- [Synthetic evidence evaluations and pending human review](docs/evaluations/evidence-quality.md)
- [Browser QA, screenshots, and test substitutions](docs/audits/2026-10-02-milestone4-browser-qa.md)
- [Local release verification and operational gaps](docs/audits/2026-10-02-milestone5-release-verification.md)
- [Evidence-first report proposals and revisions](docs/evidence-first-reports.md)
- [Architecture](docs/architecture.md)
- [Storage migration, backup, and recovery](docs/control-plane-migration.md)
- [Coordinated cold backup and recovery](docs/coordinated-backup.md)
- [Coordinated restore verification](docs/audits/2026-10-10-coordinated-recovery.md)
- [Economic twin scenarios](docs/economic-twin-v1.md)
- [Jev evaluation and promotion boundaries](docs/jev-evaluation.md)
- [Roadmap](ROADMAP.md)
- [CrowdLens brand and rebrand plan](docs/rebranding.md)
- [Historical migration progress](docs/progress.md)

</details>

## What's original in CrowdLens

CrowdLens was built into a standalone local-first decision simulator and evidence-review workbench with major architectural, reliability, and product engineering beyond its original ancestor:

- **Zero-friction local runtime & shareable artifacts:** Embedded SQLite graph storage (`GRAPH_BACKEND=sqlite`) with optional Neo4j scale-up, portable `.crowdlens.zip` project bundles with SHA-256 manifests, 1-click self-contained **Interactive Web Brief** exports, and an opt-in zero-backend static demo build (`frontend/dist-demo/`).
- **Counterfactual branching & Domain-Native Arenas:** **Fork & Inject Event** with side-by-side Branch A vs. Branch B stance/objection diffing, plus three structured arenas alongside the social feed — **Red-Team War Room** (live `[UNSUPPORTED BY SOURCES]` guard), **Pricing & Market Adoption Lab** (wired to `EconomyStore` double-entry wallets), and **Negotiation & Settlement Arena** (ZOPA detection & deadlock triggers).
- **Forensic provenance, Evidence-first reporting & Calibration Ledger:** Pre-run **Missing Evidence Radar**, live bidirectional **Claim ↔ Graph** highlighting, SHA-256 verbatim source excerpts, **Draft with sources** proposal audits, saved immutable child revisions, multi-reviewer `HumanClaimReview`, **Evidence-only** report mode, and Case **Record Actual Outcome & Calibration Ledger** (Brier score, Brier Skill Score, postmortems, SVG Reliability Diagram).
- **Headless CLI, MCP server & open benchmarks:** Zero-local-model CLI (`./scripts/crowdlens`) with CI quality gates, zero-dependency JSON-RPC 2.0 stdio MCP server (`crowdlens mcp`, 7 tools + `crowdlens://benchmarks`), and 5 reproducible Starter Benchmark Packs.
- **Transactional control plane, security & regression coverage:** WAL-mode SQLite persistence (`crowdlens.db`), startup recovery of interrupted runs, GPT-5/reasoning-model compatibility, explicit per-workflow request/time authorization controls, non-root production container with offline smoke testing, optional OIDC sign-in boundary, and 1,700+ automated backend and frontend tests.

## License & Upstream Attribution

CrowdLens is licensed under **AGPL-3.0**. See [LICENSE](./LICENSE).

In accordance with AGPL-3.0, CrowdLens acknowledges that it is a modified derivative of the original open-source work by [666ghj](https://github.com/666ghj) (originally supported by [Shanda Group](https://www.shanda.com/)), incorporating local-runtime work by [nikmcfly](https://github.com/nikmcfly). The multi-agent simulation runtime uses [OASIS](https://github.com/camel-ai/oasis) from the CAMEL-AI team. See [docs/rebranding.md](docs/rebranding.md) for the identifier migration and compatibility notes.
