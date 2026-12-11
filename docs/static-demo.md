# Static Interactive Demo Deployment

CrowdLens can be built as a **zero-backend, zero-LLM static demo bundle** (`frontend/dist-demo/`) suitable for hosting on a custom domain so visitors can explore the real 5-step Vue workbench before installing locally.

## What Is Included

- **100% fictional scenario (*Project Atlas — \$49/mo Pro Tier Pricing Change*):** 3 fictional source documents, 10 knowledge-graph entities, 12 typed edges, 6 graph-grounded stakeholder personas, and 4 completed simulation rounds.
- **Cross-Model Diff showcase (*CoreDB BSL 1.1 Relicensing Stress Test*):** Pre-loaded side-by-side comparison of **Venice (`deepseek-v4-1-flash-1017-uncensored`)** vs. **MiniMax (`MiniMax-M3`)** at `/compare-models` showing consensus scoring, modal-outcome flip alerts, stakeholder stance shifts, citation Jaccard overlap, and evidence-only fallback.
- **Evidence-only vs. 5-seed forecast modes:** Switch directly between the source-grounded evidence-only report (zero invented probabilities) and the calibrated 5-seed scenario forecast report.
- **Interactive in-browser workflows (session-only, no backend):**
  - Explore the D3 knowledge graph and ontology schema (Step 1).
  - Inspect persona cards, graph-grounded stances, and active timelines (Step 2).
  - Inspect activity accounting, dual-platform timeline, and diagnostics JSON export (Step 3).
  - Open the pre-saved Section 1 evidence proposal, click source links to inspect verbatim excerpts with SHA-256 provenance, record/save/export a human claim review, download report Markdown, and accept a proposal into an immutable child revision in-memory (Step 4).
  - Ask follow-up questions to the Report Agent or interview/survey simulated personas with deterministic scenario-grounded demo replies (Step 5).
  - Compare case versions `v1` vs `v2` (`/case/case_demo_atlas/compare`).

Normal local builds (`pnpm build`) exclude all demo data and adapters completely.

## Build and Preview Locally

From the repository root:

```bash
pnpm build:demo
pnpm preview:demo
```

The static files are written to `frontend/dist-demo/`.

## Hosting on a Custom Domain

Upload `frontend/dist-demo/` to any static host.

### Root domain with SPA fallback (Cloudflare Pages, Netlify, Vercel, nginx)

Configure single-page-app fallback so direct deep links (such as `/report/report_demo_atlas_evidence`) serve `index.html`:

- **nginx:**
  ```nginx
  location / {
    root /var/www/crowdlens-demo;
    try_files $uri $uri/ /index.html;
  }
  ```
- **Cloudflare Pages / Netlify:** SPA fallback or `_redirects` rule `/* /index.html 200`.

### Automated GitHub Pages Deployment

The repository includes [`.github/workflows/deploy-demo.yml`](../.github/workflows/deploy-demo.yml) to build `frontend/dist-demo/` with hash routing, `.nojekyll`, and a `404.html` SPA fallback and deploy it directly to GitHub Pages:

1. In your GitHub repository, open **Settings → Pages** and set **Source** to **GitHub Actions**.
2. Trigger **Actions → Deploy Static Demo to GitHub Pages → Run workflow** for a one-off deploy, or set repository variable `ENABLE_DEMO_PAGES=true` (and optional `DEMO_BASE_PATH=/` for a custom domain) to auto-deploy whenever `frontend/` changes on `main`.

### Subpath or hosts without SPA rewrites (e.g. GitHub Pages)

Build with `VITE_DEMO_BASE` and hash routing (`VITE_DEMO_HISTORY=hash`):

```bash
(cd frontend && VITE_DEMO_MODE=true VITE_DEMO_BASE=/crowdlens/ VITE_DEMO_HISTORY=hash npx vite build --outDir dist-demo)
```

## Privacy & Cost Notes

- Zero external API requests, zero telemetry, and zero LLM charges.
- All sample documents, people, and numbers are fictional.
- In-browser changes (such as saving a human review or accepting a revision) exist in memory only and reset on page reload.
