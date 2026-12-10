<template>
  <div class="arena-view">
    <header class="arena-header">
      <div class="header-left">
        <button type="button" class="brand-btn" @click="router.push('/')">CrowdLens</button>
        <span class="divider">/</span>
        <span class="page-title">Domain Arenas</span>
        <span v-if="activeSimId" class="sim-chip mono">{{ activeSimId }}</span>
      </div>
      <div class="header-right">
        <button
          v-if="activeSimId"
          type="button"
          class="btn-outline"
          @click="router.push({ name: 'Simulation', params: { simulationId: activeSimId } })"
        >
          ← Env Setup
        </button>
        <button
          v-if="activeSimId"
          type="button"
          class="btn-outline social-feed-nav-btn"
          :disabled="!simulationPrepared"
          :title="!simulationPrepared ? 'Prepare the simulation environment in Step 2 first to run Social Feed.' : ''"
          @click="openSocialFeed"
        >
          Social Feed
        </button>
        <button
          v-if="activeSimId && !staticDemoMode"
          type="button"
          class="btn-outline fork-nav-btn"
          :disabled="!simulationPrepared"
          :title="!simulationPrepared ? 'Prepare the simulation environment in Step 2 first before forking.' : ''"
          @click="openForkBranch"
        >
          Fork &amp; Inject Event
        </button>
        <button type="button" class="btn-outline" @click="router.push('/')">Home</button>
      </div>
    </header>

    <main class="arena-main">
      <div v-if="!simulationPrepared" class="unprepared-banner" role="status">
        <span>
          <strong>Fast-Track Graph Mode:</strong> Decision Arenas run directly from your knowledge graph with zero LLM calls.
          Prepare agent personas in Step 2 Setup before launching Social Feed or Fork &amp; Inject Event.
        </span>
        <button
          type="button"
          class="btn-outline unprepared-setup-btn"
          @click="router.push({ name: 'Simulation', params: { simulationId: activeSimId } })"
        >
          Prepare in Step 2 Setup →
        </button>
      </div>
      <!-- Intro + Mode Tabs -->
      <section class="hero-strip">
        <div class="hero-copy">
          <h1>Decision Flight Arenas</h1>
          <p>
            Stress-test proposals outside passive social feeds using grounded graph provenance
            and CrowdLens's double-entry economic wallet engine.
          </p>
        </div>

        <div class="arena-tabs" role="tablist" aria-label="Domain arena mode">
          <button
            type="button"
            role="tab"
            class="arena-tab"
            :class="{ active: activeTab === 'red_team_war_room' }"
            :aria-selected="activeTab === 'red_team_war_room'"
            @click="switchTab('red_team_war_room')"
          >
            <span class="tab-kicker mono">ARENA 01</span>
            <span class="tab-label">Red-Team War Room</span>
            <span class="tab-desc">Adversarial debate with live [UNSUPPORTED BY SOURCES] guard</span>
          </button>
          <button
            type="button"
            role="tab"
            class="arena-tab"
            :class="{ active: activeTab === 'pricing_adoption_lab' }"
            :aria-selected="activeTab === 'pricing_adoption_lab'"
            @click="switchTab('pricing_adoption_lab')"
          >
            <span class="tab-kicker mono">ARENA 02</span>
            <span class="tab-label">Pricing &amp; Adoption Lab</span>
            <span class="tab-desc">EconomyStore wallets, switching costs &amp; retention curves</span>
          </button>
          <button
            type="button"
            role="tab"
            class="arena-tab"
            :class="{ active: activeTab === 'negotiation_arena' }"
            :aria-selected="activeTab === 'negotiation_arena'"
            @click="switchTab('negotiation_arena')"
          >
            <span class="tab-kicker mono">ARENA 03</span>
            <span class="tab-label">Negotiation &amp; Settlement</span>
            <span class="tab-desc">Offer / counteroffer / walk-away rounds &amp; ZOPA deadlock guard</span>
          </button>
        </div>
      </section>

      <!-- Saved Runs History Strip -->
      <section v-if="savedRuns.length" class="saved-strip" aria-label="Saved arena runs">
        <span class="strip-label mono">SAVED RUNS ({{ savedRuns.length }})</span>
        <div class="saved-chips">
          <button
            v-for="item in savedRuns"
            :key="item.arena_run_id"
            type="button"
            class="saved-chip"
            :class="{ active: activeRun?.arena_run_id === item.arena_run_id }"
            @click="openSavedRun(item.arena_run_id)"
          >
            <span class="chip-type mono">{{ formatArenaChipLabel(item.arena_type) }}</span>
            <span class="chip-id mono">{{ item.arena_run_id }}</span>
          </button>
        </div>
      </section>

      <!-- RED-TEAM WAR ROOM PANEL -->
      <section v-if="activeTab === 'red_team_war_room'" class="arena-workspace" aria-label="Red-Team War Room">
        <div class="controls-grid">
          <div class="config-card">
            <div class="card-head">
              <h2>Configure Adversarial Debate</h2>
              <span class="mono-badge">ZERO-LLM PROVENANCE GUARD</span>
            </div>

            <label class="field">
              <span class="field-label">Motion / Decision to stress-test</span>
              <textarea
                v-model="warMotion"
                rows="2"
                maxlength="1000"
                placeholder="Enter the policy, pricing change, or decision motion to debate…"
              ></textarea>
            </label>

            <div class="field-row">
              <label class="field compact">
                <span class="field-label">Debate rounds (1–6)</span>
                <input v-model.number="warRounds" type="number" min="1" max="6" />
              </label>
            </div>

            <label class="field">
              <span class="field-label">Inject Red-Team challenge(s) (optional, one per line)</span>
              <textarea
                v-model="warChallengesText"
                rows="3"
                placeholder="Paste any adversarial argument — claims lacking source support are live-flagged [UNSUPPORTED BY SOURCES]."
              ></textarea>
            </label>

            <div class="actions-bar">
              <button
                type="button"
                class="btn-primary run-war-room-btn"
                :disabled="running || !activeSimId"
                @click="handleRunWarRoom"
              >
                {{ running ? 'Running War Room…' : 'Run Red-Team War Room' }}
              </button>
              <span v-if="runError" class="error-inline" role="alert">{{ runError }}</span>
            </div>
          </div>

          <!-- Live Source-Citation Guard Sandbox -->
          <div class="config-card guard-sandbox">
            <div class="card-head">
              <h2>Live Source-Citation Guard</h2>
              <span class="mono-badge accent">INSTANT CHECK</span>
            </div>
            <p class="card-note">
              Test any argument against this simulation's extracted knowledge graph before adding it to a brief or debate.
            </p>
            <label class="field">
              <span class="field-label">Statement to verify</span>
              <textarea
                v-model="auditStatement"
                rows="3"
                maxlength="1000"
                placeholder="e.g., Commuter Union opposes the 18% peak-hour fare hike…"
              ></textarea>
            </label>
            <div class="actions-bar">
              <button
                type="button"
                class="btn-accent audit-claim-btn"
                :disabled="auditing || !auditStatement.trim() || !activeSimId"
                @click="handleAuditClaim"
              >
                {{ auditing ? 'Auditing…' : 'Check Source Support' }}
              </button>
              <span v-if="auditError" class="error-inline" role="alert">{{ auditError }}</span>
            </div>

            <div v-if="auditResult" class="audit-result-box" :class="`status-${auditResult.citation_status}`" role="status">
              <div class="audit-result-head">
                <span class="status-pill mono" :class="`pill-${auditResult.citation_status}`">
                  {{ auditResult.flagged_unsupported ? '[UNSUPPORTED BY SOURCES]' : auditResult.citation_status.toUpperCase() }}
                </span>
                <span v-if="auditResult.unverified_numbers?.length" class="unverified-nums mono">
                  Unverified figures: {{ auditResult.unverified_numbers.join(', ') }}
                </span>
              </div>
              <p class="audit-reason">{{ auditResult.reason }}</p>
              <ul v-if="auditResult.evidence_citations?.length" class="citation-list">
                <li v-for="c in auditResult.evidence_citations" :key="c.edge_uuid">
                  <span class="mono-rel">{{ c.relation }}</span> — {{ c.fact }}
                </li>
              </ul>
            </div>
          </div>
        </div>

        <!-- War Room Run Output -->
        <div v-if="activeWarRoom" class="results-stack">
          <div class="kpi-strip">
            <div class="kpi-card">
              <span class="kpi-label mono">TOTAL TURNS</span>
              <span class="kpi-value mono">{{ activeWarRoom.summary.total_turns }}</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">SOURCE-SUPPORTED</span>
              <span class="kpi-value mono ok">{{ activeWarRoom.summary.supported_turns }}</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">UNSUPPORTED FLAGS</span>
              <span class="kpi-value mono danger">{{ activeWarRoom.summary.unsupported_turns }}</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">GROUNDING RATE</span>
              <span class="kpi-value mono">{{ activeWarRoom.summary.grounding_rate_pct }}%</span>
            </div>
          </div>

          <div v-if="activeWarRoom.team_balance_warnings?.length" class="warning-banner" role="status">
            <strong>Team balance notice:</strong>
            <ul>
              <li v-for="(w, idx) in activeWarRoom.team_balance_warnings" :key="idx">{{ w }}</li>
            </ul>
          </div>

          <div class="roster-bar">
            <div class="roster-group">
              <span class="roster-tag blue mono">BLUE TEAM ({{ activeWarRoom.teams.blue.length }})</span>
              <span v-for="m in activeWarRoom.teams.blue" :key="m.entity_uuid" class="roster-member">{{ m.name }}</span>
            </div>
            <div class="roster-group">
              <span class="roster-tag red mono">RED TEAM ({{ activeWarRoom.teams.red.length }})</span>
              <span v-for="m in activeWarRoom.teams.red" :key="m.entity_uuid" class="roster-member">{{ m.name }}</span>
            </div>
            <div v-if="activeWarRoom.teams.arbiter.length" class="roster-group">
              <span class="roster-tag arbiter mono">ARBITERS ({{ activeWarRoom.teams.arbiter.length }})</span>
              <span v-for="m in activeWarRoom.teams.arbiter" :key="m.entity_uuid" class="roster-member">{{ m.name }}</span>
            </div>
          </div>

          <!-- Adversarial Debate Transcript -->
          <div class="transcript-card">
            <div class="card-head">
              <h3>Adversarial Transcript</h3>
              <span class="mono-muted">{{ activeWarRoom.rounds }} round(s) · {{ activeWarRoom.arena_run_id }}</span>
            </div>

            <div class="turns-list">
              <article
                v-for="turn in activeWarRoom.turns"
                :key="turn.turn_id"
                class="turn-item"
                :class="[`team-${turn.team}`, { 'turn-unsupported': turn.flagged_unsupported }]"
              >
                <div class="turn-top">
                  <div class="turn-speaker">
                    <span class="round-chip mono">R{{ turn.round }}</span>
                    <span class="team-pill mono" :class="`team-${turn.team}`">{{ turn.team.toUpperCase() }}</span>
                    <strong>{{ turn.speaker_name }}</strong>
                    <span class="speaker-meta">{{ turn.speaker_type }} · {{ turn.phase.replaceAll('_', ' ') }}</span>
                    <span v-if="turn.target_speaker" class="speaker-meta">→ {{ turn.target_speaker }}</span>
                  </div>
                  <span class="status-pill mono" :class="`pill-${turn.citation_status}`">
                    {{ turn.flagged_unsupported ? '[UNSUPPORTED BY SOURCES]' : turn.citation_status.toUpperCase() }}
                  </span>
                </div>

                <p class="turn-text">{{ turn.display_text }}</p>
                <p class="turn-guard-note">{{ turn.guard_reason }}</p>

                <details v-if="turn.evidence_citations?.length" class="turn-citations">
                  <summary class="mono">Source provenance ({{ turn.evidence_citations.length }} graph fact{{ turn.evidence_citations.length === 1 ? '' : 's' }})</summary>
                  <ul class="citation-list">
                    <li v-for="cit in turn.evidence_citations" :key="cit.edge_uuid">
                      <span class="mono-rel">{{ cit.relation }}</span> — {{ cit.fact }}
                    </li>
                  </ul>
                </details>
              </article>
            </div>
          </div>

          <div class="two-col-summary">
            <div class="summary-box">
              <h3>Surviving Source-Backed Objections</h3>
              <ul v-if="activeWarRoom.surviving_objections?.length" class="summary-list">
                <li v-for="(obj, i) in activeWarRoom.surviving_objections" :key="i">
                  <strong>{{ obj.speaker }}:</strong> {{ obj.statement }}
                </li>
              </ul>
              <p v-else class="muted-text">No source-backed Red Team objections recorded.</p>
            </div>

            <div class="summary-box">
              <h3>Live-Flagged Unsupported Claims</h3>
              <ul v-if="activeWarRoom.unsupported_flags?.length" class="summary-list">
                <li v-for="flag in activeWarRoom.unsupported_flags" :key="flag.turn_id">
                  <span class="flag-inline mono">[UNSUPPORTED BY SOURCES]</span>
                  <strong>{{ flag.speaker }} (R{{ flag.round }}):</strong> {{ flag.reason }}
                </li>
              </ul>
              <p v-else class="muted-text">All debate statements passed the source-citation guard.</p>
            </div>
          </div>

          <p class="honest-note">{{ activeWarRoom.honest_note }}</p>
        </div>
      </section>

      <!-- PRICING & MARKET ADOPTION LAB PANEL -->
      <section v-if="activeTab === 'pricing_adoption_lab'" class="arena-workspace" aria-label="Pricing and Market Adoption Lab">
        <div class="config-card">
          <div class="card-head">
            <h2>Configure Pricing &amp; Wallet Parameters</h2>
            <span class="mono-badge">BACKED BY ECONOMYSTORE DOUBLE-ENTRY LEDGER</span>
          </div>

          <div class="pricing-grid">
            <label class="field">
              <span class="field-label">Base price ({{ pricingCurrency }})</span>
              <input v-model.number="basePriceDollars" type="number" min="1" step="1" />
            </label>
            <label class="field">
              <span class="field-label">Proposed price ({{ pricingCurrency }})</span>
              <input v-model.number="proposedPriceDollars" type="number" min="0" step="1" />
            </label>
            <label class="field">
              <span class="field-label">Switching cost ({{ pricingCurrency }})</span>
              <input v-model.number="switchingCostDollars" type="number" min="0" step="1" />
            </label>
            <label class="field">
              <span class="field-label">Competitor price ({{ pricingCurrency }})</span>
              <input v-model.number="competitorPriceDollars" type="number" min="0" step="1" />
            </label>
            <label class="field">
              <span class="field-label">Initial wallet budget ({{ pricingCurrency }})</span>
              <input v-model.number="initialBudgetDollars" type="number" min="10" step="50" />
            </label>
            <label class="field">
              <span class="field-label">Billing periods (1–12)</span>
              <input v-model.number="pricingRounds" type="number" min="1" max="12" />
            </label>
          </div>

          <div class="actions-bar">
            <button
              type="button"
              class="btn-primary run-pricing-lab-btn"
              :disabled="running || !activeSimId"
              @click="handleRunPricingLab"
            >
              {{ running ? 'Simulating Wallets…' : 'Run Pricing Adoption Lab' }}
            </button>
            <span class="price-delta-hint mono">
              Price change: {{ previewPriceDelta >= 0 ? '+' : '' }}{{ previewPriceDelta }}%
            </span>
            <span v-if="runError" class="error-inline" role="alert">{{ runError }}</span>
          </div>
        </div>

        <!-- Pricing Lab Run Output -->
        <div v-if="activePricingLab" class="results-stack">
          <div class="kpi-strip">
            <div class="kpi-card">
              <span class="kpi-label mono">FINAL RETENTION</span>
              <span class="kpi-value mono ok">{{ activePricingLab.summary.final_retention_rate_pct }}%</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">CUMULATIVE REVENUE</span>
              <span class="kpi-value mono">{{ formatMoney(activePricingLab.summary.cumulative_revenue_cents, activePricingLab.summary.currency) }}</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">CHURN + SWITCH</span>
              <span class="kpi-value mono danger">{{ activePricingLab.summary.final_defection_rate_pct }}%</span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">LEDGER INVARIANTS</span>
              <span class="kpi-value mono ok">
                {{ activePricingLab.economy_ledger_check?.invariants_verified ? 'VERIFIED ✓' : 'CHECK FAILED' }}
              </span>
              <span class="kpi-sub mono">
                {{ activePricingLab.economy_ledger_check?.total_transactions || 0 }} tx · Gini {{ activePricingLab.economy_ledger_check?.gini ?? 0 }}
              </span>
            </div>
          </div>

          <!-- Retention & Revenue Curve + Action Breakdown -->
          <div class="charts-grid">
            <div class="chart-card">
              <div class="card-head">
                <h3>Retention Curve by Period</h3>
                <span class="mono-muted">0–100% retained stakeholders</span>
              </div>
              <svg class="retention-svg" viewBox="0 0 420 180" role="img" aria-label="Retention rate curve across periods">
                <line x1="36" y1="20" x2="400" y2="20" class="grid-line" />
                <line x1="36" y1="80" x2="400" y2="80" class="grid-line" />
                <line x1="36" y1="140" x2="400" y2="140" class="grid-line" />
                <text x="6" y="24" class="axis-label">100%</text>
                <text x="12" y="84" class="axis-label">50%</text>
                <text x="18" y="144" class="axis-label">0%</text>
                <polyline
                  v-if="retentionCurvePoints"
                  :points="retentionCurvePoints"
                  fill="none"
                  stroke="#FF4500"
                  stroke-width="2.5"
                />
                <g v-for="pt in retentionNodes" :key="pt.round">
                  <circle :cx="pt.x" :cy="pt.y" r="4.5" fill="#FF4500" stroke="#FFFFFF" stroke-width="1.5" />
                  <text :x="pt.x" :y="162" text-anchor="middle" class="axis-label">P{{ pt.round }}</text>
                  <text :x="pt.x" :y="Math.max(14, pt.y - 10)" text-anchor="middle" class="point-label">{{ pt.pct }}%</text>
                </g>
              </svg>
            </div>

            <div class="chart-card">
              <div class="card-head">
                <h3>Stakeholder Actions per Period</h3>
                <span class="mono-muted">keep · upgrade · downgrade · switch · churn</span>
              </div>
              <div class="period-bars">
                <div v-for="row in activePricingLab.timeline" :key="row.round" class="period-row">
                  <span class="period-label mono">P{{ row.round }}</span>
                  <div class="stacked-bar">
                    <span
                      v-for="act in ACTION_ORDER"
                      :key="act"
                      class="bar-seg"
                      :class="`act-${act}`"
                      :style="{ width: segmentWidth(row.actions[act], activePricingLab.summary.total_stakeholders) }"
                      :title="`${act}: ${row.actions[act]}`"
                    ></span>
                  </div>
                  <span class="period-rev mono">{{ formatMoney(row.revenue_cents, activePricingLab.summary.currency) }}</span>
                </div>
              </div>
              <div class="legend-row">
                <span v-for="act in ACTION_ORDER" :key="act" class="legend-item">
                  <span class="legend-swatch" :class="`act-${act}`"></span>
                  <span class="mono">{{ act }}</span>
                </span>
              </div>
            </div>
          </div>

          <!-- Stakeholder Wallets & Decision Table -->
          <div class="table-card">
            <div class="card-head">
              <h3>Stakeholder Wallet Ledger &amp; Decisions</h3>
              <span class="mono-muted">{{ activePricingLab.stakeholder_outcomes.length }} grounded personas</span>
            </div>
            <div class="table-scroll">
              <table class="wallet-table">
                <thead>
                  <tr>
                    <th>Stakeholder</th>
                    <th>Stance</th>
                    <th>Final Action</th>
                    <th>Wallet Before</th>
                    <th>Wallet After</th>
                    <th>Paid Vendor</th>
                    <th>Grounded Rationale</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in activePricingLab.stakeholder_outcomes" :key="row.entity_uuid">
                    <td>
                      <strong>{{ row.name }}</strong>
                      <div class="cell-sub">{{ row.entity_type }}</div>
                    </td>
                    <td><span class="mono-tag">{{ row.stance }}</span></td>
                    <td>
                      <span class="action-pill mono" :class="`act-pill-${row.final_action}`">
                        {{ row.final_action.toUpperCase() }}
                      </span>
                    </td>
                    <td class="mono">{{ formatMoney(row.balance_before_cents, activePricingLab.summary.currency) }}</td>
                    <td class="mono">{{ formatMoney(row.balance_after_cents, activePricingLab.summary.currency) }}</td>
                    <td class="mono">{{ formatMoney(row.total_paid_vendor_cents, activePricingLab.summary.currency) }}</td>
                    <td class="rationale-cell">
                      <div>{{ row.reason }}</div>
                      <div v-if="row.evidence_citations?.[0]?.fact" class="cell-source">
                        Source: {{ row.evidence_citations[0].fact }}
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div v-if="activePricingLab.objections?.length" class="summary-box">
            <h3>Qualitative Objections Driving Defection / Downgrade</h3>
            <ul class="summary-list">
              <li v-for="(obj, idx) in activePricingLab.objections" :key="idx">
                <span class="action-pill mono" :class="`act-pill-${obj.action}`">{{ obj.action.toUpperCase() }}</span>
                <strong>{{ obj.stakeholder }}:</strong> {{ obj.reason }}
                <span v-if="obj.source_fact" class="cell-source"> ({{ obj.source_fact }})</span>
              </li>
            </ul>
          </div>

          <p class="honest-note">{{ activePricingLab.honest_note }}</p>
        </div>
      </section>

      <!-- NEGOTIATION & SETTLEMENT ARENA PANEL -->
      <section v-if="activeTab === 'negotiation_arena'" class="arena-workspace" aria-label="Negotiation and Settlement Arena">
        <div class="config-card">
          <div class="card-head">
            <h2>Configure Bargaining &amp; Reservation Constraints</h2>
            <span class="mono-badge">STRICT BATNA / DEADLOCK TRIGGERS</span>
          </div>

          <label class="field">
            <span class="field-label">Dispute / Commercial issue</span>
            <textarea
              v-model="negIssue"
              rows="2"
              maxlength="1000"
              placeholder="Describe the commercial contract, licensing fee, or legal settlement issue…"
            ></textarea>
          </label>

          <div class="pricing-grid">
            <label class="field">
              <span class="field-label">Claimant opening demand ({{ negCurrency }})</span>
              <input v-model.number="claimantOpeningDollars" type="number" min="0" step="1000" />
            </label>
            <label class="field">
              <span class="field-label">Claimant walk-away floor ({{ negCurrency }})</span>
              <input v-model.number="claimantReservationDollars" type="number" min="0" step="1000" />
            </label>
            <label class="field">
              <span class="field-label">Respondent opening offer ({{ negCurrency }})</span>
              <input v-model.number="respondentOpeningDollars" type="number" min="0" step="1000" />
            </label>
            <label class="field">
              <span class="field-label">Respondent walk-away ceiling ({{ negCurrency }})</span>
              <input v-model.number="respondentReservationDollars" type="number" min="0" step="1000" />
            </label>
            <label class="field">
              <span class="field-label">Max bargaining rounds (1–12)</span>
              <input v-model.number="negRounds" type="number" min="1" max="12" />
            </label>
            <label class="field">
              <span class="field-label">Deadlock patience (stalled rounds)</span>
              <input v-model.number="negPatience" type="number" min="1" max="6" />
            </label>
          </div>

          <div class="actions-bar">
            <button
              type="button"
              class="btn-primary run-negotiation-btn"
              :disabled="running || !activeSimId"
              @click="handleRunNegotiation"
            >
              {{ running ? 'Running Negotiation…' : 'Run Negotiation Arena' }}
            </button>
            <span class="zopa-preview mono" :class="previewZopa.exists ? 'zopa-ok' : 'zopa-none'">
              <template v-if="previewZopa.exists">
                ZOPA exists: {{ formatMoney(previewZopa.lowCents, negCurrency) }} – {{ formatMoney(previewZopa.highCents, negCurrency) }}
              </template>
              <template v-else>
                Negative ZOPA ({{ formatMoney(previewZopa.gapCents, negCurrency) }} gap) — walk-away deadlock risk
              </template>
            </span>
            <span v-if="runError" class="error-inline" role="alert">{{ runError }}</span>
          </div>
        </div>

        <div v-if="activeNegotiation" class="results-stack">
          <div class="kpi-strip">
            <div class="kpi-card">
              <span class="kpi-label mono">OUTCOME</span>
              <span class="kpi-value mono" :class="activeNegotiation.outcome === 'settled' ? 'ok' : 'danger'">
                {{ activeNegotiation.outcome === 'settled' ? 'SETTLED' : activeNegotiation.outcome === 'walk_away_deadlock' ? 'WALK-AWAY' : 'TIMEOUT' }}
              </span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">{{ activeNegotiation.outcome === 'settled' ? 'SETTLEMENT AMOUNT' : 'FINAL GAP' }}</span>
              <span class="kpi-value mono">
                {{
                  activeNegotiation.outcome === 'settled'
                    ? formatMoney(activeNegotiation.settlement_amount_cents, activeNegotiation.summary.currency)
                    : formatMoney(activeNegotiation.final_gap_cents, activeNegotiation.summary.currency)
                }}
              </span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">ZOPA BAND</span>
              <span class="kpi-value mono" :class="activeNegotiation.zopa.exists ? 'ok' : 'danger'">
                {{ activeNegotiation.zopa.exists ? formatMoney(activeNegotiation.zopa.width_cents, activeNegotiation.summary.currency) : 'NONE' }}
              </span>
              <span v-if="activeNegotiation.zopa.exists" class="kpi-sub mono">
                {{ formatMoney(activeNegotiation.zopa.low_cents, activeNegotiation.summary.currency) }} – {{ formatMoney(activeNegotiation.zopa.high_cents, activeNegotiation.summary.currency) }}
              </span>
            </div>
            <div class="kpi-card">
              <span class="kpi-label mono">ROUNDS COMPLETED</span>
              <span class="kpi-value mono">{{ activeNegotiation.rounds_completed }} / {{ activeNegotiation.negotiation_inputs.rounds }}</span>
            </div>
          </div>

          <div class="roster-bar">
            <div class="roster-group">
              <span class="roster-tag blue mono">CLAIMANT</span>
              <span class="roster-member">{{ activeNegotiation.parties.claimant.name }}</span>
            </div>
            <div class="roster-group">
              <span class="roster-tag red mono">RESPONDENT</span>
              <span class="roster-member">{{ activeNegotiation.parties.respondent.name }}</span>
            </div>
            <div class="roster-group">
              <span class="roster-tag arbiter mono">MEDIATOR</span>
              <span class="roster-member">{{ activeNegotiation.parties.mediator.name }}</span>
            </div>
          </div>

          <div class="chart-card">
            <div class="card-head">
              <h3>Offer / Counteroffer Convergence</h3>
              <span class="mono-muted">Blue: Claimant demand · Orange: Respondent offer · Shaded: ZOPA</span>
            </div>
            <svg class="negotiation-svg" viewBox="0 0 540 200" role="img" aria-label="Negotiation offer convergence chart">
              <rect
                v-if="negotiationChart.zopaRect"
                x="56"
                :y="negotiationChart.zopaRect.y"
                width="452"
                :height="negotiationChart.zopaRect.height"
                fill="rgba(22, 163, 74, 0.12)"
              />
              <line x1="56" y1="20" x2="508" y2="20" class="grid-line" />
              <line x1="56" y1="90" x2="508" y2="90" class="grid-line" />
              <line x1="56" y1="160" x2="508" y2="160" class="grid-line" />
              <text x="6" y="24" class="axis-label">{{ negotiationChart.maxLabel }}</text>
              <text x="6" y="94" class="axis-label">{{ negotiationChart.midLabel }}</text>
              <text x="6" y="164" class="axis-label">{{ negotiationChart.minLabel }}</text>
              <polyline
                v-if="negotiationChart.claimantPoints"
                :points="negotiationChart.claimantPoints"
                fill="none"
                stroke="#2563EB"
                stroke-width="2.5"
              />
              <polyline
                v-if="negotiationChart.respondentPoints"
                :points="negotiationChart.respondentPoints"
                fill="none"
                stroke="#FF4500"
                stroke-width="2.5"
              />
              <g v-for="pt in negotiationChart.nodes" :key="pt.round">
                <circle :cx="pt.x" :cy="pt.cy" r="4" fill="#2563EB" stroke="#FFFFFF" stroke-width="1.5" />
                <circle :cx="pt.x" :cy="pt.ry" r="4" fill="#FF4500" stroke="#FFFFFF" stroke-width="1.5" />
                <text :x="pt.x" y="182" text-anchor="middle" class="axis-label">R{{ pt.round }}</text>
              </g>
            </svg>
          </div>

          <div class="transcript-card">
            <div class="card-head">
              <h3>Bargaining Round Log</h3>
              <span class="mono-muted">{{ activeNegotiation.arena_run_id }}</span>
            </div>
            <div class="turns-list">
              <article
                v-for="turn in activeNegotiation.turns"
                :key="turn.turn_id"
                class="turn-item"
                :class="[
                  turn.side === 'claimant' ? 'team-blue' : turn.side === 'respondent' ? 'team-red' : 'team-arbiter',
                  { 'turn-unsupported': turn.action === 'walk_away' }
                ]"
              >
                <div class="turn-top">
                  <div class="turn-speaker">
                    <span class="round-chip mono">R{{ turn.round }}</span>
                    <span
                      class="team-pill mono"
                      :class="turn.side === 'claimant' ? 'team-blue' : turn.side === 'respondent' ? 'team-red' : 'team-arbiter'"
                    >
                      {{ turn.side.toUpperCase() }}
                    </span>
                    <strong>{{ turn.speaker_name }}</strong>
                    <span v-if="turn.offer_cents !== null && turn.offer_cents !== undefined" class="mono-tag">
                      {{ formatMoney(turn.offer_cents, activeNegotiation.summary.currency) }}
                    </span>
                  </div>
                  <span
                    class="status-pill mono"
                    :class="turn.action === 'accept' ? 'pill-supported' : turn.action === 'walk_away' ? 'pill-unsupported' : 'pill-partial'"
                  >
                    {{ turn.action.replaceAll('_', ' ').toUpperCase() }}
                  </span>
                </div>
                <p class="turn-text">{{ turn.rationale }}</p>
                <details v-if="turn.evidence_citations?.length" class="turn-citations">
                  <summary class="mono">Grounded leverage ({{ turn.evidence_citations.length }} graph fact{{ turn.evidence_citations.length === 1 ? '' : 's' }})</summary>
                  <ul class="citation-list">
                    <li v-for="cit in turn.evidence_citations" :key="cit.edge_uuid">
                      <span class="mono-rel">{{ cit.relation }}</span> — {{ cit.fact }}
                    </li>
                  </ul>
                </details>
              </article>
            </div>
          </div>

          <p class="honest-note">{{ activeNegotiation.honest_note }}</p>
        </div>
      </section>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProject } from '../api/graph'
import {
  auditArenaClaim,
  getSimulation,
  getSimulationArena,
  getSimulationConfig,
  listSimulationArenas,
  runSimulationArena,
} from '../api/simulation'
import { isDemoMode } from '../demo/demoConfig'

const props = defineProps({
  simulationId: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()
const staticDemoMode = isDemoMode(import.meta.env)

const ACTION_ORDER = ['upgrade', 'keep', 'downgrade', 'switch', 'churn']

const activeSimId = computed(() => String(props.simulationId || route.params.simulationId || '').trim())
const simulationPrepared = ref(true)
let isUnmounted = false

const openSocialFeed = () => {
  if (!activeSimId.value || !simulationPrepared.value) return
  router.push({ name: 'SimulationRun', params: { simulationId: activeSimId.value } })
}
const openForkBranch = () => {
  if (!activeSimId.value || staticDemoMode || !simulationPrepared.value) return
  router.push({ name: 'BranchCompare', query: { baseline: activeSimId.value, fork: '1' } })
}
const activeTab = ref(
  ['pricing_adoption_lab', 'negotiation_arena'].includes(route.query.arena)
    ? route.query.arena
    : 'red_team_war_room'
)

const savedRuns = ref([])
const activeRun = ref(null)
const running = ref(false)
const runError = ref('')

// War Room inputs
const warMotion = ref('')
const warRounds = ref(3)
const warChallengesText = ref('')

// Live citation guard sandbox
const auditStatement = ref('')
const auditing = ref(false)
const auditError = ref('')
const auditResult = ref(null)

// Pricing Lab inputs (UI in currency units, converted to integer cents on submit)
const basePriceDollars = ref(100)
const proposedPriceDollars = ref(125)
const switchingCostDollars = ref(30)
const competitorPriceDollars = ref(100)
const initialBudgetDollars = ref(1000)
const pricingRounds = ref(6)
const pricingCurrency = ref('USD')

// Negotiation & Settlement inputs (UI in dollars, converted to integer cents on submit)
const negIssue = ref('')
const claimantOpeningDollars = ref(500000)
const claimantReservationDollars = ref(300000)
const respondentOpeningDollars = ref(150000)
const respondentReservationDollars = ref(360000)
const negRounds = ref(6)
const negPatience = ref(2)
const negCurrency = ref('USD')

const activeWarRoom = computed(() =>
  activeRun.value?.arena_type === 'red_team_war_room' ? activeRun.value : null
)
const activePricingLab = computed(() =>
  activeRun.value?.arena_type === 'pricing_adoption_lab' ? activeRun.value : null
)
const activeNegotiation = computed(() =>
  activeRun.value?.arena_type === 'negotiation_arena' ? activeRun.value : null
)

const formatArenaChipLabel = (kind) => {
  if (kind === 'red_team_war_room') return 'WAR ROOM'
  if (kind === 'pricing_adoption_lab') return 'PRICING LAB'
  if (kind === 'negotiation_arena') return 'NEGOTIATION'
  return String(kind || 'ARENA').toUpperCase()
}

const previewZopa = computed(() => {
  const lowCents = Math.round((Number(claimantReservationDollars.value) || 0) * 100)
  const highCents = Math.round((Number(respondentReservationDollars.value) || 0) * 100)
  return {
    exists: highCents >= lowCents,
    lowCents,
    highCents,
    gapCents: Math.max(0, lowCents - highCents),
  }
})

const formatCompactMoney = (cents, currency = 'USD') => {
  const amt = Number(cents || 0) / 100
  const prefix = currency === 'USD' ? '$' : ''
  if (Math.abs(amt) >= 1_000_000) return `${prefix}${(amt / 1_000_000).toFixed(1)}M`
  if (Math.abs(amt) >= 1_000) return `${prefix}${Math.round(amt / 1_000)}k`
  return `${prefix}${Math.round(amt)}`
}

const negotiationChart = computed(() => {
  const run = activeNegotiation.value
  const timeline = run?.timeline || []
  if (!timeline.length) {
    return { nodes: [], claimantPoints: '', respondentPoints: '', zopaRect: null, maxLabel: '', midLabel: '', minLabel: '' }
  }
  const currency = run.summary?.currency || 'USD'
  const allVals = []
  for (const row of timeline) {
    allVals.push(Number(row.claimant_offer_cents || 0), Number(row.respondent_offer_cents || 0))
  }
  if (run.zopa?.exists) {
    allVals.push(Number(run.zopa.low_cents || 0), Number(run.zopa.high_cents || 0))
  }
  const minVal = Math.min(...allVals)
  const maxVal = Math.max(...allVals, minVal + 100)
  const span = Math.max(1, maxVal - minVal)
  const toY = (val) => Math.round(160 - ((val - minVal) / span) * 140)
  const count = timeline.length
  const nodes = timeline.map((row, idx) => {
    const x = count === 1 ? 282 : Math.round(72 + (idx * 420) / (count - 1))
    return {
      round: row.round,
      x,
      cy: toY(Number(row.claimant_offer_cents || 0)),
      ry: toY(Number(row.respondent_offer_cents || 0)),
    }
  })
  let zopaRect = null
  if (run.zopa?.exists) {
    const yTop = toY(Number(run.zopa.high_cents || 0))
    const yBot = toY(Number(run.zopa.low_cents || 0))
    zopaRect = { y: Math.min(yTop, yBot), height: Math.max(4, Math.abs(yBot - yTop)) }
  }
  return {
    nodes,
    claimantPoints: nodes.map((n) => `${n.x},${n.cy}`).join(' '),
    respondentPoints: nodes.map((n) => `${n.x},${n.ry}`).join(' '),
    zopaRect,
    maxLabel: formatCompactMoney(maxVal, currency),
    midLabel: formatCompactMoney((maxVal + minVal) / 2, currency),
    minLabel: formatCompactMoney(minVal, currency),
  }
})

const previewPriceDelta = computed(() => {
  const base = Number(basePriceDollars.value) || 0
  const prop = Number(proposedPriceDollars.value) || 0
  if (base <= 0) return 0
  return Math.round(((prop - base) / base) * 1000) / 10
})

const retentionNodes = computed(() => {
  const timeline = activePricingLab.value?.timeline || []
  if (!timeline.length) return []
  const count = timeline.length
  return timeline.map((row, idx) => {
    const x = count === 1 ? 218 : Math.round(52 + (idx * 336) / (count - 1))
    const pct = Math.max(0, Math.min(100, Number(row.retention_rate_pct || 0)))
    const y = Math.round(140 - (pct / 100) * 120)
    return { round: row.round, pct, x, y }
  })
})

const retentionCurvePoints = computed(() =>
  retentionNodes.value.map((pt) => `${pt.x},${pt.y}`).join(' ')
)

const formatMoney = (cents, currency = 'USD') => {
  const amt = (Number(cents || 0) / 100).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  return currency === 'USD' ? `$${amt}` : `${amt} ${currency}`
}

const segmentWidth = (count, total) => {
  if (!total || !count) return '0%'
  return `${Math.max(0, (count / total) * 100)}%`
}

const switchTab = (tab) => {
  activeTab.value = tab
  runError.value = ''
}

const loadInitialData = async () => {
  if (!activeSimId.value) return
  try {
    const [cfgRes, listRes, simRes] = await Promise.all([
      getSimulationConfig(activeSimId.value).catch(() => null),
      listSimulationArenas(activeSimId.value).catch(() => null),
      getSimulation(activeSimId.value).catch(() => null),
    ])
    if (isUnmounted) return

    const hasConfig = Boolean(cfgRes?.success && cfgRes.data)
    const simData = simRes?.data || null
    const simStatus = String(simData?.status || '').toLowerCase()
    simulationPrepared.value = hasConfig || ['ready', 'running', 'completed', 'stopped', 'paused'].includes(simStatus)

    let req = cfgRes?.data?.simulation_requirement || ''
    if (!req && simData?.project_id) {
      const projRes = await getProject(simData.project_id).catch(() => null)
      if (isUnmounted) return
      req = projRes?.data?.simulation_requirement || ''
    }
    if (req && !warMotion.value) {
      warMotion.value = req
    }
    if (req && !negIssue.value) {
      negIssue.value = req
    }
    if (!warMotion.value && simData?.simulation_id) {
      warMotion.value = `Stress-test the decision proposal for ${simData.simulation_id}`
    }
    if (!negIssue.value && simData?.simulation_id) {
      negIssue.value = `Negotiation terms for ${simData.simulation_id}`
    }
    if (listRes?.success && Array.isArray(listRes.data?.runs)) {
      savedRuns.value = listRes.data.runs
      const matching = savedRuns.value.find((r) => r.arena_type === activeTab.value) || savedRuns.value[0]
      if (matching) {
        await openSavedRun(matching.arena_run_id)
      }
    }
  } catch (err) {
    console.warn('Failed to initialize ArenaView:', err)
  }
}

const openSavedRun = async (arenaRunId) => {
  if (!activeSimId.value || !arenaRunId) return
  try {
    const res = await getSimulationArena(activeSimId.value, arenaRunId)
    if (res?.success && res.data) {
      activeRun.value = res.data
      activeTab.value = res.data.arena_type
    }
  } catch (err) {
    runError.value = err?.message || 'Unable to load saved arena run.'
  }
}

const handleRunWarRoom = async () => {
  if (!activeSimId.value) return
  running.value = true
  runError.value = ''
  try {
    const challenges = warChallengesText.value
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)
    const res = await runSimulationArena(activeSimId.value, {
      arena_type: 'red_team_war_room',
      params: {
        motion: warMotion.value.trim(),
        rounds: Number(warRounds.value) || 3,
        red_team_challenges: challenges,
      },
    })
    if (res?.success && res.data) {
      activeRun.value = res.data
      savedRuns.value = [
        {
          arena_run_id: res.data.arena_run_id,
          simulation_id: res.data.simulation_id,
          arena_type: res.data.arena_type,
          created_at: res.data.created_at,
          motion: res.data.motion,
          summary: res.data.summary,
        },
        ...savedRuns.value.filter((r) => r.arena_run_id !== res.data.arena_run_id),
      ]
    } else {
      runError.value = res?.error || 'War Room run failed.'
    }
  } catch (err) {
    runError.value = err?.response?.data?.error || err?.message || 'War Room run failed.'
  } finally {
    running.value = false
  }
}

const handleAuditClaim = async () => {
  if (!activeSimId.value || !auditStatement.value.trim()) return
  auditing.value = true
  auditError.value = ''
  try {
    const res = await auditArenaClaim(activeSimId.value, {
      statement: auditStatement.value.trim(),
    })
    if (res?.success && res.data) {
      auditResult.value = res.data
    } else {
      auditError.value = res?.error || 'Unable to audit statement.'
    }
  } catch (err) {
    auditError.value = err?.response?.data?.error || err?.message || 'Unable to audit statement.'
  } finally {
    auditing.value = false
  }
}

const handleRunPricingLab = async () => {
  if (!activeSimId.value) return
  running.value = true
  runError.value = ''
  try {
    const res = await runSimulationArena(activeSimId.value, {
      arena_type: 'pricing_adoption_lab',
      params: {
        base_price_cents: Math.round((Number(basePriceDollars.value) || 0) * 100),
        proposed_price_cents: Math.round((Number(proposedPriceDollars.value) || 0) * 100),
        switching_cost_cents: Math.round((Number(switchingCostDollars.value) || 0) * 100),
        competitor_price_cents: Math.round((Number(competitorPriceDollars.value) || 0) * 100),
        initial_budget_cents: Math.round((Number(initialBudgetDollars.value) || 0) * 100),
        currency: pricingCurrency.value,
        rounds: Number(pricingRounds.value) || 6,
      },
    })
    if (res?.success && res.data) {
      activeRun.value = res.data
      savedRuns.value = [
        {
          arena_run_id: res.data.arena_run_id,
          simulation_id: res.data.simulation_id,
          arena_type: res.data.arena_type,
          created_at: res.data.created_at,
          summary: res.data.summary,
        },
        ...savedRuns.value.filter((r) => r.arena_run_id !== res.data.arena_run_id),
      ]
    } else {
      runError.value = res?.error || 'Pricing Lab run failed.'
    }
  } catch (err) {
    runError.value = err?.response?.data?.error || err?.message || 'Pricing Lab run failed.'
  } finally {
    running.value = false
  }
}

const handleRunNegotiation = async () => {
  if (!activeSimId.value) return
  running.value = true
  runError.value = ''
  try {
    const res = await runSimulationArena(activeSimId.value, {
      arena_type: 'negotiation_arena',
      params: {
        issue: negIssue.value.trim(),
        claimant_opening_cents: Math.round((Number(claimantOpeningDollars.value) || 0) * 100),
        claimant_reservation_cents: Math.round((Number(claimantReservationDollars.value) || 0) * 100),
        respondent_opening_cents: Math.round((Number(respondentOpeningDollars.value) || 0) * 100),
        respondent_reservation_cents: Math.round((Number(respondentReservationDollars.value) || 0) * 100),
        rounds: Number(negRounds.value) || 6,
        deadlock_patience: Number(negPatience.value) || 2,
        currency: negCurrency.value,
      },
    })
    if (res?.success && res.data) {
      activeRun.value = res.data
      savedRuns.value = [
        {
          arena_run_id: res.data.arena_run_id,
          simulation_id: res.data.simulation_id,
          arena_type: res.data.arena_type,
          created_at: res.data.created_at,
          summary: res.data.summary,
        },
        ...savedRuns.value.filter((r) => r.arena_run_id !== res.data.arena_run_id),
      ]
    } else {
      runError.value = res?.error || 'Negotiation Arena run failed.'
    }
  } catch (err) {
    runError.value = err?.response?.data?.error || err?.message || 'Negotiation Arena run failed.'
  } finally {
    running.value = false
  }
}

onMounted(loadInitialData)
onUnmounted(() => { isUnmounted = true })
</script>

<style scoped>
.arena-view {
  min-height: 100vh;
  background: #FAFAFA;
  color: #171717;
  font-family: 'Space Grotesk', system-ui, -apple-system, sans-serif;
}

.mono {
  font-family: 'JetBrains Mono', monospace;
}

.arena-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 14px 24px;
  background: #FFFFFF;
  border-bottom: 1px solid #E5E7EB;
}

.header-left,
.header-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.brand-btn {
  border: none;
  background: transparent;
  font-size: 16px;
  font-weight: 700;
  color: #171717;
  cursor: pointer;
  padding: 0;
}

.divider {
  color: #9CA3AF;
}

.page-title {
  font-weight: 600;
  font-size: 14px;
}

.sim-chip {
  padding: 3px 8px;
  border-radius: 5px;
  background: #F3F4F6;
  border: 1px solid #E5E7EB;
  font-size: 11px;
  color: #374151;
}

.btn-outline {
  padding: 7px 12px;
  border-radius: 6px;
  border: 1px solid #D1D5DB;
  background: #FFFFFF;
  color: #171717;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.btn-outline:hover:not(:disabled) {
  background: #F3F4F6;
}

.btn-outline:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.unprepared-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 12px 16px;
  border-radius: 8px;
  border: 1px solid #FED7AA;
  background: #FFF7ED;
  color: #9A3412;
  font-size: 13px;
  line-height: 1.45;
}

.arena-main {
  max-width: 1240px;
  margin: 0 auto;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.hero-strip {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.hero-copy h1 {
  margin: 0 0 6px;
  font-size: 26px;
  letter-spacing: -0.02em;
}

.hero-copy p {
  margin: 0;
  color: #4B5563;
  font-size: 14px;
}

.arena-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.arena-tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 16px 18px;
  border-radius: 10px;
  border: 1px solid #E5E7EB;
  background: #FFFFFF;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.arena-tab.active {
  border-color: #FF4500;
  box-shadow: 0 0 0 1px #FF4500;
  background: #FFFBF9;
}

.tab-kicker {
  font-size: 10px;
  font-weight: 700;
  color: #FF4500;
  letter-spacing: 0.06em;
}

.tab-label {
  font-size: 16px;
  font-weight: 700;
  color: #171717;
}

.tab-desc {
  font-size: 12px;
  color: #6B7280;
}

.saved-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 8px;
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
}

.strip-label {
  font-size: 11px;
  font-weight: 700;
  color: #6B7280;
}

.saved-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.saved-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 6px;
  border: 1px solid #D1D5DB;
  background: #F9FAFB;
  cursor: pointer;
  font-size: 11px;
}

.saved-chip.active {
  border-color: #171717;
  background: #171717;
  color: #FFFFFF;
}

.chip-type {
  font-weight: 700;
  font-size: 10px;
}

.arena-workspace {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.controls-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 16px;
}

.config-card,
.transcript-card,
.chart-card,
.table-card,
.summary-box {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 10px;
  padding: 18px 20px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.card-head h2,
.card-head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.mono-badge {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  font-weight: 700;
  padding: 3px 7px;
  border-radius: 4px;
  background: #F3F4F6;
  color: #374151;
}

.mono-badge.accent {
  background: #FFF1EB;
  color: #C2410C;
}

.mono-muted {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  color: #6B7280;
}

.card-note {
  margin: 0 0 12px;
  font-size: 13px;
  color: #4B5563;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-bottom: 12px;
}

.field-label {
  font-size: 12px;
  font-weight: 600;
  color: #374151;
}

.field input,
.field textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 9px 11px;
  border-radius: 6px;
  border: 1px solid #D1D5DB;
  font-family: inherit;
  font-size: 13px;
  color: #171717;
  background: #FFFFFF;
}

.field.compact {
  max-width: 180px;
}

.pricing-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.actions-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 4px;
}

.btn-primary {
  padding: 10px 16px;
  border: none;
  border-radius: 7px;
  background: #171717;
  color: #FFFFFF;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.btn-primary:hover:not(:disabled) {
  background: #000000;
}

.btn-primary:disabled,
.btn-accent:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.btn-accent {
  padding: 9px 14px;
  border: none;
  border-radius: 7px;
  background: #FF4500;
  color: #FFFFFF;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.error-inline {
  font-size: 12px;
  color: #B91C1C;
  font-weight: 600;
}

.price-delta-hint {
  font-size: 12px;
  color: #4B5563;
}

.audit-result-box {
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #E5E7EB;
  background: #F9FAFB;
}

.audit-result-box.status-unsupported {
  border-color: #FCA5A5;
  background: #FEF2F2;
}

.audit-result-box.status-supported {
  border-color: #86EFAC;
  background: #F0FDF4;
}

.audit-result-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.status-pill {
  padding: 3px 7px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 700;
}

.pill-supported {
  background: #DCFCE7;
  color: #166534;
}

.pill-partial {
  background: #FEF3C7;
  color: #92400E;
}

.pill-unsupported {
  background: #FF4500;
  color: #FFFFFF;
}

.unverified-nums {
  font-size: 11px;
  color: #B91C1C;
}

.audit-reason {
  margin: 0;
  font-size: 12px;
  color: #374151;
}

.results-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kpi-label {
  font-size: 10px;
  font-weight: 700;
  color: #6B7280;
}

.kpi-value {
  font-size: 22px;
  font-weight: 700;
  color: #171717;
}

.kpi-value.ok {
  color: #15803D;
}

.kpi-value.danger {
  color: #DC2626;
}

.kpi-sub {
  font-size: 11px;
  color: #6B7280;
}

.warning-banner {
  padding: 12px 16px;
  border-radius: 8px;
  background: #FFFBEB;
  border: 1px solid #FCD34D;
  font-size: 13px;
}

.warning-banner ul {
  margin: 6px 0 0;
  padding-left: 18px;
}

.roster-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 16px;
  border-radius: 8px;
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
}

.roster-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.roster-tag {
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 700;
}

.roster-tag.blue {
  background: #DBEAFE;
  color: #1E40AF;
}

.roster-tag.red {
  background: #FEE2E2;
  color: #991B1B;
}

.roster-tag.arbiter {
  background: #F3F4F6;
  color: #374151;
}

.roster-member {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #F9FAFB;
  border: 1px solid #E5E7EB;
}

.turns-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.turn-item {
  padding: 14px 16px;
  border-radius: 8px;
  border: 1px solid #E5E7EB;
  border-left: 4px solid #9CA3AF;
  background: #FAFAFA;
}

.turn-item.team-blue {
  border-left-color: #2563EB;
}

.turn-item.team-red {
  border-left-color: #DC2626;
}

.turn-item.team-arbiter {
  border-left-color: #171717;
}

.turn-item.turn-unsupported {
  background: #FEF2F2;
  border-color: #FCA5A5;
  border-left-color: #FF4500;
}

.turn-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

.turn-speaker {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  font-size: 13px;
}

.round-chip {
  padding: 2px 6px;
  border-radius: 4px;
  background: #171717;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 700;
}

.team-pill {
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 700;
}

.team-pill.team-blue {
  background: #DBEAFE;
  color: #1E40AF;
}

.team-pill.team-red {
  background: #FEE2E2;
  color: #991B1B;
}

.team-pill.team-arbiter {
  background: #E5E7EB;
  color: #111827;
}

.speaker-meta {
  font-size: 12px;
  color: #6B7280;
}

.turn-text {
  margin: 0 0 6px;
  font-size: 14px;
  line-height: 1.5;
  color: #111827;
}

.turn-guard-note {
  margin: 0;
  font-size: 12px;
  color: #4B5563;
}

.turn-citations {
  margin-top: 8px;
  font-size: 12px;
}

.turn-citations summary {
  cursor: pointer;
  color: #374151;
  font-size: 11px;
  font-weight: 600;
}

.citation-list {
  margin: 6px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.mono-rel {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  font-weight: 700;
  color: #9A3412;
}

.two-col-summary,
.charts-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.summary-box h3 {
  margin: 0 0 10px;
  font-size: 15px;
}

.summary-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}

.flag-inline {
  display: inline-block;
  padding: 1px 5px;
  margin-right: 6px;
  border-radius: 3px;
  background: #FF4500;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 700;
}

.muted-text {
  margin: 0;
  font-size: 13px;
  color: #6B7280;
}

.retention-svg,
.negotiation-svg {
  width: 100%;
  height: auto;
  display: block;
}

.zopa-preview {
  font-size: 12px;
  font-weight: 600;
  padding: 4px 8px;
  border-radius: 5px;
}

.zopa-preview.zopa-ok {
  background: #DCFCE7;
  color: #166534;
}

.zopa-preview.zopa-none {
  background: #FEE2E2;
  color: #991B1B;
}

.grid-line {
  stroke: #E5E7EB;
  stroke-dasharray: 3 3;
}

.axis-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  fill: #6B7280;
}

.point-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  font-weight: 700;
  fill: #171717;
}

.period-bars {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.period-row {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr) 84px;
  align-items: center;
  gap: 10px;
}

.period-label,
.period-rev {
  font-size: 11px;
  color: #374151;
}

.period-rev {
  text-align: right;
}

.stacked-bar {
  height: 18px;
  border-radius: 5px;
  overflow: hidden;
  display: flex;
  background: #F3F4F6;
}

.bar-seg {
  display: block;
  height: 100%;
}

.act-upgrade { background: #15803D; }
.act-keep { background: #2563EB; }
.act-downgrade { background: #D97706; }
.act-switch { background: #7C3AED; }
.act-churn { background: #DC2626; }

.legend-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 12px;
  font-size: 11px;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.legend-swatch {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  display: inline-block;
}

.table-scroll {
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}

.wallet-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.wallet-table th,
.wallet-table td {
  text-align: left;
  padding: 10px 10px;
  border-bottom: 1px solid #E5E7EB;
  vertical-align: top;
}

.wallet-table th {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #6B7280;
  background: #F9FAFB;
}

.cell-sub {
  font-size: 11px;
  color: #6B7280;
}

.cell-source {
  font-size: 11px;
  color: #6B7280;
  margin-top: 3px;
}

.mono-tag {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  background: #F3F4F6;
}

.action-pill {
  padding: 3px 7px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 700;
  color: #FFFFFF;
}

.act-pill-upgrade { background: #15803D; }
.act-pill-keep { background: #2563EB; }
.act-pill-downgrade { background: #D97706; }
.act-pill-switch { background: #7C3AED; }
.act-pill-churn { background: #DC2626; }

.honest-note {
  margin: 0;
  padding: 10px 14px;
  border-radius: 8px;
  background: #F3F4F6;
  color: #4B5563;
  font-size: 12px;
}

@media (max-width: 900px) {
  .arena-tabs,
  .controls-grid,
  .two-col-summary,
  .charts-grid,
  .pricing-grid {
    grid-template-columns: 1fr;
  }

  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 520px) {
  .arena-main {
    padding: 14px;
  }

  .arena-header {
    padding: 12px 14px;
  }

  .kpi-strip {
    grid-template-columns: 1fr;
  }
}
</style>
