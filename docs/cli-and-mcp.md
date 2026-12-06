# CrowdLens Headless CLI, MCP Server & Starter Benchmark Packs

CrowdLens ships a zero-local-model, deterministic offline CLI (`scripts/crowdlens` / `python -m app.cli`), a stdio **Model Context Protocol (MCP)** server (`crowdlens mcp`), and **5 Open Starter Benchmark Packs** so developers, CI pipelines, and AI coding agents can red-team PRDs, RFCs, architecture docs, and policy drafts programmatically.

## Headless CLI (`scripts/crowdlens`)

Run from the repository root (or via `(cd backend && uv run python -m app.cli ...)`):

```bash
# 1. Run Missing Evidence Radar + Red-Team War Room on any PRD / RFC / policy draft
./scripts/crowdlens run docs/my-prd.md \
  --requirement "Evaluate pricing hike churn, competitor switching, and Q3 rollout risks" \
  --challenge "An unverified rumor claims 80% of customers will leave next month"

# 2. Enforce CI quality gates (non-zero exit codes on low radar readiness or unsupported claims)
./scripts/crowdlens run docs/my-prd.md \
  --requirement "Evaluate Q3 rollout pricing impact" \
  --min-radar-score 60 \
  --fail-on-unsupported \
  --json --output audit-report.json

# 3. Run Pricing & Market Adoption Lab (EconomyStore double-entry wallets) or Negotiation Arena
./scripts/crowdlens run docs/my-prd.md --arena pricing_adoption_lab --rounds 6 --json
./scripts/crowdlens run docs/dispute.md --arena negotiation_arena --rounds 6 --json

# 4. Audit a single claim live via the Source-Citation Guard (exits 3 if [UNSUPPORTED BY SOURCES])
./scripts/crowdlens audit docs/my-prd.md --claim "Annual churn will jump 75% in 2031"

# 5. List and run the 5 Open Starter Benchmark Packs
./scripts/crowdlens benchmark list
./scripts/crowdlens benchmark run --pack all
./scripts/crowdlens benchmark run --pack saas_pricing_shock --json

# 6. Inspect the Phase 4 Calibration Ledger
./scripts/crowdlens calibration --json
```

## 5 Open Starter Benchmark Packs

| Pack ID | Scenario | Domain Arena Verified |
| --- | --- | --- |
| `saas_pricing_shock` | SaaS Pricing Shock (+28% seat hike & legacy lock sunset) | Pricing & Adoption Lab (`EconomyStore`) |
| `oss_license_change` | Open-Source License Change (Apache-2.0 → BSL-1.1) | Pricing & Adoption Lab (`EconomyStore`) |
| `product_recall_crisis` | Product Recall Crisis (180,000-unit battery recall) | Negotiation & Settlement Arena (ZOPA) |
| `legal_motion_risk` | Legal Motion Risk (Preliminary injunction & settlement) | Negotiation & Settlement Arena (ZOPA) |
| `regulatory_compliance_shift` | Regulatory Compliance Shift (90-day data residency mandate) | Pricing & Adoption Lab (`EconomyStore`) |

Each pack measures **stance accuracy**, **source fidelity** (supported claim recall + fabricated claim `[UNSUPPORTED BY SOURCES]` catch rate), **Missing Evidence Radar readiness**, **Domain Arena invariants**, and **wall time (ms)** on embedded SQLite (`GRAPH_BACKEND=sqlite`, `EMBEDDING_PROVIDER=none`).

## Stdio MCP Server (`crowdlens mcp`)

Connect any MCP-compatible coding agent or IDE by configuring the stdio command:

```json
{
  "mcpServers": {
    "crowdlens": {
      "command": "/absolute/path/to/repo/scripts/crowdlens",
      "args": ["mcp"]
    }
  }
}
```

### Exposed MCP Tools
- `crowdlens_evidence_radar` — Pre-run structural blind-spot audit (0–100 score + gaps).
- `crowdlens_red_team` — Red-Team War Room debate with live `[UNSUPPORTED BY SOURCES]` flagging.
- `crowdlens_audit_claim` — Single-claim live source-citation check.
- `crowdlens_run_arena` — Run `pricing_adoption_lab`, `negotiation_arena`, or `red_team_war_room`.
- `crowdlens_list_benchmarks` — List the 5 Open Starter Benchmark Packs.
- `crowdlens_run_benchmark` — Execute 1 or all 5 Starter Benchmark Packs and return scorecards.
- `crowdlens_calibration_ledger` — Inspect the workspace Phase 4 Brier Calibration Ledger.

### Exposed MCP Resources
- `crowdlens://benchmarks` — JSON catalog of all 5 Open Starter Benchmark Packs.
