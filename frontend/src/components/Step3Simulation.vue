<template>
  <div class="simulation-panel">
    <header class="simulation-guide">
      <h1>Explore simulated reactions</h1>
      <p>Watch activity, check the run status, then generate a report for review. Simulated posts and responses are not observed public opinion.</p>
      <p class="run-summary" role="status"><strong>{{ runStateLabel }}</strong> · {{ progressGuidance }}</p>
    </header>
    <!-- Top Control Bar -->
    <div class="control-bar">
      <div class="status-group">
        <!-- Twitter Platform Progress -->
        <div v-if="selectedPlatforms.includes('twitter')" class="platform-status twitter" :class="{ active: runStatus.twitter_running, completed: runStatus.twitter_completed }">
          <div class="platform-header">
            <svg class="platform-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="10"></circle><line x1="2" y1="12" x2="22" y2="12"></line><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path>
            </svg>
            <span class="platform-name">Public feed</span>
            <span v-if="runStatus.twitter_completed" class="status-badge">
              <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="3">
                <polyline points="20 6 9 17 4 12"></polyline>
              </svg>
            </span>
          </div>
          <div class="platform-stats">
            <span class="stat">
              <span class="stat-label">ROUND</span>
              <span class="stat-value mono">{{ runStatus.twitter_current_round || 0 }}<span class="stat-total">/{{ runStatus.total_rounds || effectiveRounds || '-' }}</span></span>
            </span>
            <span class="stat">
              <span class="stat-label">Elapsed Time</span>
              <span class="stat-value mono">{{ twitterElapsedTime }}</span>
            </span>
            <span class="stat">
              <span class="stat-label">Generated actions</span>
              <span class="stat-value mono">{{ runStatus.platform_activity?.twitter?.model_actions ?? 0 }}</span>
            </span>
          </div>
          <!-- Available Actions Tooltip -->
          <div class="actions-tooltip">
            <div class="tooltip-title">Available Actions</div>
            <div class="tooltip-actions">
              <span class="tooltip-action">POST</span>
              <span class="tooltip-action">LIKE</span>
              <span class="tooltip-action">REPOST</span>
              <span class="tooltip-action">QUOTE</span>
              <span class="tooltip-action">FOLLOW</span>
              <span class="tooltip-action">IDLE</span>
            </div>
          </div>
        </div>
        
        <!-- Reddit Platform Progress -->
        <div v-if="selectedPlatforms.includes('reddit')" class="platform-status reddit" :class="{ active: runStatus.reddit_running, completed: runStatus.reddit_completed }">
          <div class="platform-header">
            <svg class="platform-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path>
            </svg>
            <span class="platform-name">Discussion community</span>
            <span v-if="runStatus.reddit_completed" class="status-badge">
              <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="3">
                <polyline points="20 6 9 17 4 12"></polyline>
              </svg>
            </span>
          </div>
          <div class="platform-stats">
            <span class="stat">
              <span class="stat-label">ROUND</span>
              <span class="stat-value mono">{{ runStatus.reddit_current_round || 0 }}<span class="stat-total">/{{ runStatus.total_rounds || effectiveRounds || '-' }}</span></span>
            </span>
            <span class="stat">
              <span class="stat-label">Elapsed Time</span>
              <span class="stat-value mono">{{ redditElapsedTime }}</span>
            </span>
            <span class="stat">
              <span class="stat-label">Generated actions</span>
              <span class="stat-value mono">{{ runStatus.platform_activity?.reddit?.model_actions ?? 0 }}</span>
            </span>
          </div>
          <!-- Available Actions Tooltip -->
          <div class="actions-tooltip">
            <div class="tooltip-title">Available Actions</div>
            <div class="tooltip-actions">
              <span class="tooltip-action">POST</span>
              <span class="tooltip-action">COMMENT</span>
              <span class="tooltip-action">LIKE</span>
              <span class="tooltip-action">DISLIKE</span>
              <span class="tooltip-action">SEARCH</span>
              <span class="tooltip-action">TREND</span>
              <span class="tooltip-action">FOLLOW</span>
              <span class="tooltip-action">MUTE</span>
              <span class="tooltip-action">REFRESH</span>
              <span class="tooltip-action">IDLE</span>
            </div>
          </div>
        </div>

        <div class="platform-status runtime" :class="{ active: runStatus.runner_status === 'running', completed: runStatus.runner_status === 'completed' }">
          <div class="platform-header">
            <span class="platform-name">Run status</span>
          </div>
          <div class="platform-stats">
            <span class="stat">
              <span class="stat-label">Elapsed time</span>
              <span class="stat-value mono">{{ formatWallDuration(runTiming?.total_seconds || runTiming?.duration_seconds) }}</span>
            </span>
            <span class="stat">
              <span class="stat-label">STATUS</span>
              <span class="stat-value mono">{{ runStateLabel }}</span>
            </span>
          </div>
        </div>

        <!-- Ensemble (multi-seed) run progress -->
        <div v-if="ensemble.active || ensemble.done || ensemble.message" class="platform-status ensemble-card" :class="{ active: ensemble.active, completed: ensemble.done }">
          <div class="platform-header">
            <span class="platform-name">Ensemble</span>
            <span v-if="ensemble.done" class="status-badge">
              <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="3">
                <polyline points="20 6 9 17 4 12"></polyline>
              </svg>
            </span>
          </div>
          <div class="platform-stats">
            <span class="stat">
              <span class="stat-label">RUNS</span>
              <span class="stat-value mono">{{ ensemble.result ? `${ensemble.result.completed_runs}/${ensemble.result.runs}` : ensembleRuns }}</span>
            </span>
            <span class="stat">
              <span class="stat-label">NET</span>
              <span class="stat-value mono">{{ ensemble.result ? formatSigned(ensemble.result.mean_net) : `${ensemble.progress}%` }}</span>
            </span>
          </div>
          <div class="ensemble-progress-track">
            <div class="ensemble-progress-fill" :style="{ width: ensemble.progress + '%' }"></div>
          </div>
        </div>
      </div>

      <label class="report-option"><input v-model="evidenceOnly" type="checkbox" :disabled="isGeneratingReport"> Evidence-only report (no forecast percentages)</label>
      <div class="action-controls">
        <button
          type="button"
          class="action-btn secondary back-step2"
          :disabled="isStarting || isStopping"
          @click="emit('go-back')"
        >
          ← Step 2 Setup
        </button>
        <button v-if="phase === 0" class="action-btn primary start" :disabled="isStarting" @click="doStartSimulation()">Start simulation</button>
        <button v-if="phase === 1 || isStarting" class="action-btn stop" :disabled="isStopping" @click="handleStopSimulation">{{ isStopping ? 'Stopping…' : 'Stop workflow' }}</button>
        <button
          v-if="phase === 2"
          type="button"
          class="action-btn secondary rerun"
          :disabled="isStarting || ensemble.active || isGeneratingReport"
          @click="doStartSimulation({ force: true })"
        >
          Re-run simulation
        </button>
        <button
          v-if="canRunEnsemble"
          class="action-btn ensemble"
          :disabled="ensemble.active || isGeneratingReport || isStarting || phase !== 2 || runStatus.runner_status !== 'completed'"
          :title="`Re-run the simulation ${ensembleRuns} times with different seeds and aggregate the grounded forecast into a confidence-bearing distribution`"
          @click="doRunEnsemble"
        >
          <span v-if="ensemble.active" class="loading-spinner-small"></span>
          <span v-if="ensemble.active">Ensemble {{ ensemble.progress }}%</span>
          <span v-else-if="ensemble.done">Re-run ensemble</span>
          <span v-else>Run {{ ensembleRuns }}-seed ensemble</span>
        </button>
        <button
          v-if="simulationId"
          type="button"
          class="action-btn arena-nav"
          @click="openDomainArenas"
        >
          Domain Arenas
        </button>
        <button
          v-if="simulationId && !staticDemoMode"
          type="button"
          class="action-btn fork-nav"
          @click="openForkBranch"
        >
          Fork &amp; Inject Event
        </button>
        <button
          class="action-btn primary"
          aria-describedby="simulation-next-help"
          :disabled="(!evidenceOnly && phase !== 2) || isGeneratingReport"
          @click="handleNextStep"
        >
          <span v-if="isGeneratingReport" class="loading-spinner-small"></span>
          {{ isGeneratingReport ? 'Starting...' : 'Generate review report' }}
          <span v-if="!isGeneratingReport" class="arrow-icon">→</span>
        </button>
      </div>
    </div>

    <p id="simulation-next-help" class="next-help" role="status">{{ nextActionHelp }}</p>
    <p v-if="ensemble.message" class="start-error" :role="ensemble.active || ensemble.done ? 'status' : 'alert'">{{ ensemble.message }}</p>
    <p v-if="canRunEnsemble && runStatus.runner_status !== 'completed' && !ensemble.active" class="next-help">Complete the first simulation before running a seeded ensemble.</p>
    <p v-if="startError" class="start-error" role="alert">{{ startError }}</p>
    <details v-if="effectiveConfig" class="run-settings"><summary>Run settings and limits</summary>
    <p class="effective-settings" role="status">Effective run: {{ effectiveConfig.prediction_settings?.platform || 'parallel' }} · {{ effectiveConfig.time_config?.total_simulation_hours }} hours · {{ effectiveConfig.time_config?.minutes_per_round }} min/round · effective rounds {{ effectiveRounds }} (requested cap {{ maxRounds || effectiveConfig.prediction_settings?.max_rounds || 'none' }}) · seed {{ effectiveConfig.seed ?? effectiveConfig.prediction_settings?.seed ?? 42 }} · memory {{ runtimeMode === 'fast' ? 'off (Fast override)' : effectiveConfig.prediction_settings?.memory_mode || 'practical' }} · report {{ effectiveConfig.report_mode }} / {{ effectiveConfig.report_depth }}</p>
    </details>
    <p v-if="effectiveConfig?.prediction_settings?.activation_mode === 'smoke_round_robin'" class="effective-settings" role="status">Deterministic smoke test: agents rotate up to the active-per-round limit regardless of sleep hours or activation probability. This tests execution, not realistic activity. Workflow limits still apply.</p>
    <ActivityAccounting :summary="runStatus.activity_summary" />
    <p v-if="['stopped','failed'].includes(runStatus.runner_status)" class="effective-settings" role="status">Simulation {{ runStatus.runner_status }}: {{ runStatus.error || 'operator stop' }}. Partial activity is retained. Generation requires an available workflow allowance.</p>

    <!-- Main Content: Dual Timeline -->
    <div class="main-content-area" ref="scrollContainer" tabindex="0" role="region" aria-label="Simulation activity">
      <!-- Timeline Header -->
      <div class="timeline-header" v-if="allActions.length > 0">
        <div class="timeline-stats">
          <span class="total-count">TOTAL EVENTS: <span class="mono">{{ allActions.length }}</span></span>
          <span class="platform-breakdown">
            <span v-if="selectedPlatforms.includes('twitter')" class="breakdown-item twitter">
              <svg class="mini-icon" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><line x1="2" y1="12" x2="22" y2="12"></line><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path></svg>
              <span class="mono">{{ twitterActionsCount }}</span>
            </span>
            <span v-if="selectedPlatforms.length > 1" class="breakdown-divider">/</span>
            <span v-if="selectedPlatforms.includes('reddit')" class="breakdown-item reddit">
              <svg class="mini-icon" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>
              <span class="mono">{{ redditActionsCount }}</span>
            </span>
          </span>
        </div>
      </div>
      
      <!-- Timeline Feed -->
      <div class="timeline-feed" :class="{ 'single-platform': selectedPlatforms.length === 1 }">
        <div class="timeline-axis"></div>
        
        <TransitionGroup name="timeline-item">
          <div 
            v-for="action in chronologicalActions" 
            :key="action._uniqueId || action.id || `${action.timestamp}-${action.agent_id}`" 
            class="timeline-item"
            :class="action.platform"
          >
            <div class="timeline-marker">
              <div class="marker-dot"></div>
            </div>
            
            <div class="timeline-card">
              <div class="card-header">
                <div class="agent-info">
                  <div class="avatar-placeholder">{{ (action.agent_name || 'A')[0] }}</div>
                  <span class="agent-name">{{ action.agent_name }}</span>
                </div>
                
                <div class="header-meta">
                  <div class="platform-indicator">
                    <svg v-if="action.platform === 'twitter'" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><line x1="2" y1="12" x2="22" y2="12"></line><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path></svg>
                    <svg v-else viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>
                  </div>
                  <span class="origin-label">{{ originLabel(action.origin) }}</span>
                  <div class="action-badge" :class="getActionTypeClass(action.action_type)">
                    {{ getActionTypeLabel(action.action_type) }}
                  </div>
                </div>
              </div>
              
              <div class="card-body">
                <!-- CREATE_POST: Post Publication -->
                <div v-if="action.action_type === 'CREATE_POST' && action.action_args?.content" class="content-text main-text">
                  {{ action.action_args.content }}
                </div>

                <!-- QUOTE_POST: Quote Post -->
                <template v-if="action.action_type === 'QUOTE_POST'">
                  <div v-if="action.action_args?.quote_content" class="content-text">
                    {{ action.action_args.quote_content }}
                  </div>
                  <div v-if="action.action_args?.original_content" class="quoted-block">
                    <div class="quote-header">
                      <svg class="icon-small" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>
                      <span class="quote-label">@{{ action.action_args.original_author_name || 'User' }}</span>
                    </div>
                    <div class="quote-text">
                      {{ truncateContent(action.action_args.original_content, 150) }}
                    </div>
                  </div>
                </template>

                <!-- REPOST: Repost -->
                <template v-if="action.action_type === 'REPOST'">
                  <div class="repost-info">
                    <svg class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><polyline points="17 1 21 5 17 9"></polyline><path d="M3 11V9a4 4 0 0 1 4-4h14"></path><polyline points="7 23 3 19 7 15"></polyline><path d="M21 13v2a4 4 0 0 1-4 4H3"></path></svg>
                    <span class="repost-label">Reposted from @{{ action.action_args?.original_author_name || 'User' }}</span>
                  </div>
                  <div v-if="action.action_args?.original_content" class="repost-content">
                    {{ truncateContent(action.action_args.original_content, 200) }}
                  </div>
                </template>

                <!-- LIKE_POST: Like Post -->
                <template v-if="action.action_type === 'LIKE_POST'">
                  <div class="like-info">
                    <svg class="icon-small filled" viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"></path></svg>
                    <span class="like-label">Liked @{{ action.action_args?.post_author_name || 'User' }}'s post</span>
                  </div>
                  <div v-if="action.action_args?.post_content" class="liked-content">
                    "{{ truncateContent(action.action_args.post_content, 120) }}"
                  </div>
                </template>

                <!-- CREATE_COMMENT: Create Comment -->
                <template v-if="action.action_type === 'CREATE_COMMENT'">
                  <div v-if="action.action_args?.content" class="content-text">
                    {{ action.action_args.content }}
                  </div>
                  <div v-if="action.action_args?.post_id" class="comment-context">
                    <svg class="icon-small" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>
                    <span>Reply to post #{{ action.action_args.post_id }}</span>
                  </div>
                </template>

                <!-- SEARCH_POSTS: Search Posts -->
                <template v-if="action.action_type === 'SEARCH_POSTS'">
                  <div class="search-info">
                    <svg class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>
                    <span class="search-label">Search Query:</span>
                    <span class="search-query">"{{ action.action_args?.query || '' }}"</span>
                  </div>
                </template>

                <!-- FOLLOW: Follow User -->
                <template v-if="action.action_type === 'FOLLOW'">
                  <div class="follow-info">
                    <svg class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"></path><circle cx="8.5" cy="7" r="4"></circle><line x1="20" y1="8" x2="20" y2="14"></line><line x1="23" y1="11" x2="17" y2="11"></line></svg>
                    <span class="follow-label">Followed @{{ action.action_args?.target_user || action.action_args?.user_id || 'User' }}</span>
                  </div>
                </template>

                <!-- UPVOTE / DOWNVOTE -->
                <template v-if="action.action_type === 'UPVOTE_POST' || action.action_type === 'DOWNVOTE_POST'">
                  <div class="vote-info">
                    <svg v-if="action.action_type === 'UPVOTE_POST'" class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><polyline points="18 15 12 9 6 15"></polyline></svg>
                    <svg v-else class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>
                    <span class="vote-label">{{ action.action_type === 'UPVOTE_POST' ? 'Upvoted' : 'Downvoted' }} Post</span>
                  </div>
                  <div v-if="action.action_args?.post_content" class="voted-content">
                    "{{ truncateContent(action.action_args.post_content, 120) }}"
                  </div>
                </template>

                <!-- DO_NOTHING: No Action (Idle) -->
                <template v-if="action.action_type === 'DO_NOTHING'">
                  <div class="idle-info">
                    <svg class="icon-small" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>
                    <span class="idle-label">Action Skipped</span>
                  </div>
                </template>

                <!-- Generic Fallback: Unknown types or content not handled above -->
                <div v-if="!['CREATE_POST', 'QUOTE_POST', 'REPOST', 'LIKE_POST', 'CREATE_COMMENT', 'SEARCH_POSTS', 'FOLLOW', 'UPVOTE_POST', 'DOWNVOTE_POST', 'DO_NOTHING'].includes(action.action_type) && action.action_args?.content" class="content-text">
                  {{ action.action_args.content }}
                </div>
              </div>

              <div class="card-footer">
                <span class="time-tag">R{{ action.round_num }} • {{ formatActionTime(action.timestamp) }}</span>
                <!-- Platform tag removed as it is in header now -->
              </div>
            </div>
          </div>
        </TransitionGroup>

        <div v-if="allActions.length === 0" class="waiting-state">
          <div class="pulse-ring"></div>
          <span>{{ phase === 0 ? 'No activity yet. Start the simulation when you are ready.' : phase === 1 ? 'Waiting for simulated activity…' : 'This run has no recorded activity.' }}</span>
        </div>
      </div>
    </div>

    <div v-if="economySummary" class="economy-panel">
      <div class="diagnostics-header">
        <span class="diagnostics-title">Economic Twin</span>
        <span class="diagnostics-badge">{{ economySummary.status || 'ready' }}</span>
      </div>
      <div class="diagnostics-grid economy-grid">
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ formatCurrency(economyMetrics.total_supply_cents) }}</span>
          <span class="metric-label">Agent Supply</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ economyMetrics.employed_count || 0 }} / {{ economyMetrics.open_jobs || 0 }}</span>
          <span class="metric-label">Employed / Open Jobs</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ formatCurrency(economyMetrics.trade_volume_cents) }}</span>
          <span class="metric-label">Latest Tick Volume</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ economyMetrics.gini ?? '0.000' }}</span>
          <span class="metric-label">Gini</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ economySummary.rejected_intents || 0 }}</span>
          <span class="metric-label">Rejected Intents</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ economySummary.ticks?.running || 0 }}</span>
          <span class="metric-label">Running Ticks</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ economySummary.ticks?.failed || 0 }}</span>
          <span class="metric-label">Failed Ticks</span>
        </div>
      </div>
      <div v-if="economySummary.latest_tick?.error" class="economy-error">
        <strong>Latest tick error:</strong> {{ economySummary.latest_tick.error }}
      </div>
      <div class="economy-events">
        <span class="list-title">Settled events</span>
        <div v-for="event in economyEvents.slice(0, 4)" :key="event.event_id" class="list-row economy-event-row">
          <span><strong>{{ event.event_type }}</strong> · {{ event.actor_name || 'system' }}<template v-if="event.counterparty_name"> → {{ event.counterparty_name }}</template></span>
          <span class="mono">{{ event.amount_cents ? formatCurrency(event.amount_cents) : `T${event.tick}` }}</span>
        </div>
        <div v-if="!economyEvents.length" class="list-empty">Wallets initialized; waiting for the first daily economic tick.</div>
      </div>
    </div>

    <div v-if="diagnostics" class="diagnostics-panel">
      <div class="diagnostics-header">
        <span class="diagnostics-title">Activity Log Diagnostics</span>
        <div class="diagnostics-header-right">
          <span class="diagnostics-badge">{{ diagnostics.quality_report?.recommended_next_run || 'none' }}</span>
          <button class="diagnostics-export-btn" title="Download full diagnostics as JSON" @click="exportDiagnostics">Export JSON</button>
        </div>
      </div>
      <p>These counts include initial posts and scheduled events. Topic flags and activity scores are heuristics; they do not measure model-only activity or real-world influence.</p>
      <div class="diagnostics-grid">
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ diagnostics.summary?.actions_count || 0 }}</span>
          <span class="metric-label">Log Entries</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ diagnostics.summary?.useful_actions_count || 0 }}</span>
          <span class="metric-label">Non-idle Entries</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ diagnostics.off_track_agents?.length || 0 }}</span>
          <span class="metric-label">Heuristic Flags</span>
        </div>
        <div class="diagnostic-metric">
          <span class="metric-value mono">{{ diagnostics.high_impact_agents?.length || 0 }}</span>
          <span class="metric-label">Activity-ranked</span>
        </div>
      </div>
      <div class="diagnostics-lists">
        <div class="diagnostics-list">
          <span class="list-title">Activity-ranked agents</span>
          <div v-for="agent in (diagnostics.high_impact_agents || []).slice(0, 4)" :key="`impact-${agent.agent_id}`" class="list-row">
            <span>{{ agent.agent_name }}</span>
            <span class="mono">{{ agent.influence_score }}</span>
          </div>
          <div v-if="!(diagnostics.high_impact_agents || []).length" class="list-empty">No agents above the activity threshold yet</div>
        </div>
        <div class="diagnostics-list">
          <span class="list-title">Issues</span>
          <div v-for="agent in (diagnostics.off_track_agents || []).slice(0, 4)" :key="`off-${agent.agent_id}`" class="list-row">
            <span>{{ agent.agent_name }}</span>
            <span class="mono">{{ Math.round((agent.off_topic_rate || 0) * 100) }}%</span>
          </div>
          <div v-if="!(diagnostics.off_track_agents || []).length" class="list-empty">No off-track agents flagged</div>
        </div>
      </div>
      <div v-if="topicRows.length" class="diagnostics-topics">
        <span class="list-title">Topic coverage</span>
        <div class="topic-chips">
          <span v-for="t in topicRows" :key="t.topic" class="topic-chip">
            {{ t.topic }}
            <span class="topic-chip-count mono">{{ t.actions }}</span>
          </span>
        </div>
      </div>
    </div>

    <!-- Bottom Info / Logs -->
    <div class="system-logs">
      <div class="log-header">
        <span class="log-title">SIMULATION MONITOR</span>
        <span class="log-id">{{ simulationId || 'NO_SIMULATION' }}</span>
      </div>
      <div class="log-content" ref="logContent" tabindex="0" role="region" aria-label="System log">
        <div class="log-line" v-for="(log, idx) in systemLogs" :key="idx">
          <span class="log-time">{{ log.time }}</span>
          <span class="log-msg">{{ log.msg }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { noOverlap } from '../utils/poller'
import { isDemoMode } from '../demo/demoConfig'
import { subscribeProgressStream } from '../api/stream'
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import {
  startSimulation,
  stopSimulation,
  getRunStatus,
  getSimulationConfig,
  getRunStatusDetail,
  getRunDiagnostics,
  runEnsemble,
  getEnsembleStatus,
  getDiagnosticsExportUrl,
  getEconomySummary,
  getEconomyEvents
} from '../api/simulation'
import ActivityAccounting from './ActivityAccounting.vue'
import { generateReport } from '../api/report'
import {
  DEFAULT_ECONOMY_SETTINGS,
  normalizeEconomySettings
} from '../utils/economySettings'

const props = defineProps({
  simulationId: String,
  maxRounds: Number, // Max rounds passed from Step2
  economySettings: {
    type: Object,
    default: null
  },
  minutesPerRound: {
    type: Number,
    default: 30 // Default: 30 minutes per round
  },
  projectData: Object,
  graphData: Object,
  systemLogs: Array,
  // 'realistic' (default): agents get per-round forecast/stance grounding and the
  // graph is updated live. 'fast': cheap preview with grounding disabled.
  runtimeMode: {
    type: String,
    default: 'realistic'
  },
  // Number of seeded ensemble runs configured in Step 2. When > 1, the user can run a
  // multi-seed ensemble that aggregates the grounded forecast across runs (stronger,
  // confidence-bearing forecast) instead of relying on a single stochastic run.
  ensembleRuns: {
    type: Number,
    default: 1
  }
})

const emit = defineEmits(['go-back', 'next-step', 'add-log', 'update-status'])

const router = useRouter()
const staticDemoMode = isDemoMode(import.meta.env)

const openDomainArenas = () => {
  if (!props.simulationId) return
  router.push({ name: 'SimulationArena', params: { simulationId: props.simulationId } })
}

const openForkBranch = () => {
  if (!props.simulationId || staticDemoMode) return
  router.push({ name: 'BranchCompare', query: { baseline: props.simulationId, fork: '1' } })
}

// State
const isGeneratingReport = ref(false)
const phase = ref(0) // 0: Not started, 1: Running, 2: Completed
const isStarting = ref(false)
const effectiveConfig = ref(null)
const isStopping = ref(false)
const startError = ref(null)
const runStatus = ref({})
const diagnostics = ref(null)
const economySummary = ref(null)
const economyEvents = ref([])
const allActions = ref([]) // All actions (incremental accumulation)
const actionIds = ref(new Set()) // Action IDs set for deduplication
const scrollContainer = ref(null)

// Ensemble (multi-seed) run state
const ensemble = ref({
  active: false,      // an ensemble run is in progress
  done: false,        // an ensemble run has completed for this simulation
  taskId: null,
  progress: 0,        // 0-100
  message: '',        // latest status message ("Ensemble run 2/5 complete")
  result: null        // aggregated ensemble_signal on completion
})

// Computed
const runStateLabel = computed(() => {
  if (isStarting.value) return 'Starting'
  if (runStatus.value.runner_status === 'completed' && runStatus.value.activity_summary?.activity_outcome === 'no_autonomous_activity') return 'Rounds ended — no autonomous activity'
  return ({ idle: 'Not started', running: 'Running', starting: 'Starting', stopping: 'Stopping', completed: 'Rounds ended', stopped: 'Stopped', failed: 'Failed' })[runStatus.value.runner_status] || 'Not started'
})
const progressGuidance = computed(() => {
  if (['stopped', 'failed'].includes(runStatus.value.runner_status)) return 'The run ended early. Partial activity is retained; review it before generating a report.'
  if (phase.value === 2 && runStatus.value.activity_summary?.activity_outcome !== 'responses_recorded') return 'The run ended without verified written responses. Inspect the activity evidence; a source-only report remains available. A new run requires an available workflow allowance.'
  if (phase.value === 2) return 'Recorded responses are ready to inspect. Their quality and coverage still need review.'
  if (phase.value === 1 || isStarting.value) return 'Generated activity will appear below. You can stop the workflow to block new calls.'
  return 'Review the settings, then start when a workflow allowance is available.'
})
const nextActionHelp = computed(() => {
  if (isGeneratingReport.value) return 'Starting report generation. Please wait.'
  if (phase.value !== 2 && evidenceOnly.value) return 'Evidence-only mode enabled: generate a source-based review report without running social rounds. Generation requires an available workflow allowance.'
  if (phase.value !== 2) return 'Report generation becomes available after the simulation ends, or check Evidence-only report to generate a source-based report now.'
  if (['stopped', 'failed'].includes(runStatus.value.runner_status)) return 'A report will use partial activity from this run. Generation still requires an available workflow allowance.'
  return 'Inspect the simulated activity, then generate a report. Generation requires an available workflow allowance.'
})
const selectedPlatforms = computed(() => {
  const platform = effectiveConfig.value?.prediction_settings?.platform || 'parallel'
  return platform === 'parallel' ? ['twitter', 'reddit'] : [platform]
})
const effectiveRounds = computed(() => {
  const config = effectiveConfig.value
  const hours = config?.time_config?.total_simulation_hours
  const minutes = config?.time_config?.minutes_per_round
  if (!hours || !minutes) return config?.effective_settings?.round_limit || props.maxRounds
  const duration = Math.floor(hours * 60 / minutes)
  const cap = props.maxRounds || config?.prediction_settings?.max_rounds
  return cap ? Math.min(duration, cap) : duration
})
const evidenceOnly = ref(false)
const originLabel = (origin) => ({ initial_post: 'Initial input', scheduled_event: 'Scheduled input', model_action: 'Model action' }[origin] || 'Unknown origin')

// Display actions in chronological order (newest at the bottom)
const chronologicalActions = computed(() => {
  return allActions.value
})

// Count actions per platform
const twitterActionsCount = computed(() => {
  return allActions.value.filter(a => a.platform === 'twitter').length
})

const redditActionsCount = computed(() => {
  return allActions.value.filter(a => a.platform === 'reddit').length
})

const runTiming = computed(() => runStatus.value.timing?.run || null)
const economyMetrics = computed(() => economySummary.value?.latest_metrics || {})
const effectiveEconomyInput = () => {
  if (props.economySettings !== null && props.economySettings !== undefined) {
    return props.economySettings
  }
  return effectiveConfig.value?.economy
    || effectiveConfig.value?.prediction_settings?.economy
    || { ...DEFAULT_ECONOMY_SETTINGS }
}
const isEconomyEnabled = computed(() => Boolean(effectiveEconomyInput()?.enabled))
let isUnmounted = false

const formatCurrency = (cents) => {
  const currency = economySummary.value?.settings?.currency || 'USD'
  const amount = (Number(cents) || 0) / 100
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      maximumFractionDigits: 0
    }).format(amount)
  } catch {
    return `${amount.toLocaleString('en-US')} ${currency}`
  }
}

const formatWallDuration = (seconds) => {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '--'
  const totalSeconds = Math.max(0, Math.round(Number(seconds)))
  const minutes = Math.floor(totalSeconds / 60)
  const remainingSeconds = totalSeconds % 60
  const hours = Math.floor(minutes / 60)
  const remainingMinutes = minutes % 60
  if (hours > 0) return `${hours}h ${remainingMinutes}m`
  if (minutes > 0) return `${minutes}m ${remainingSeconds}s`
  return `${remainingSeconds}s`
}

// Format simulated elapsed time (calculated based on rounds and minutes per round)
const formatElapsedTime = (currentRound) => {
  if (!currentRound || currentRound <= 0) return '0h 0m'
  const totalMinutes = currentRound * props.minutesPerRound
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  return `${hours}h ${minutes}m`
}

// Simulated elapsed time for Twitter platform
const twitterElapsedTime = computed(() => {
  return formatElapsedTime(runStatus.value.twitter_current_round || 0)
})

// Simulated elapsed time for Reddit platform
const redditElapsedTime = computed(() => {
  return formatElapsedTime(runStatus.value.reddit_current_round || 0)
})

// The ensemble run re-runs the simulation with multiple seeds and grounds the forecast
// on the aggregate. Only offered in realistic mode (fast mode disables the per-round
// grounding the ensemble depends on) and when Step 2 configured more than one run.
const canRunEnsemble = computed(() => props.ensembleRuns > 1 && props.runtimeMode !== 'fast')

// Topic coverage derived from the diagnostics payload already fetched (topics is a dict
// keyed by topic name → { actions_count, agents[], rounds[], platforms{} }).
const topicRows = computed(() => {
  const topics = diagnostics.value?.topics || {}
  return Object.entries(topics)
    .map(([topic, row]) => ({
      topic,
      actions: row.actions_count || 0,
      agents: (row.agents || []).length
    }))
    .sort((a, b) => b.actions - a.actions)
})

const triggerJsonDownload = (blob, filename) => {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const exportDiagnostics = async () => {
  if (!props.simulationId) return
  const filename = `${props.simulationId}-diagnostics.json`
  if (staticDemoMode) {
    const blob = new Blob([JSON.stringify(diagnostics.value || {}, null, 2)], { type: 'application/json' })
    triggerJsonDownload(blob, filename)
    return
  }
  try {
    startError.value = null
    const response = await fetch(getDiagnosticsExportUrl(props.simulationId), { credentials: 'same-origin' })
    if (!response.ok) {
      let detail = `Export failed (HTTP ${response.status})`
      try {
        const body = await response.json()
        if (body?.error) detail = `Export failed: ${body.error}`
      } catch { /* non-JSON error body */ }
      throw new Error(detail)
    }
    const blob = await response.blob()
    triggerJsonDownload(blob, filename)
  } catch (err) {
    startError.value = err?.message || 'Failed to export diagnostics JSON.'
    addLog(`✗ Diagnostics export failed: ${startError.value}`)
  }
}

// Methods
const addLog = (msg) => {
  emit('add-log', msg)
}

// Reset all states (for restarting simulation)
const resetAllState = () => {
  phase.value = 0
  runStatus.value = {}
  diagnostics.value = null
  economySummary.value = null
  economyEvents.value = []
  allActions.value = []
  actionIds.value = new Set()
  prevTwitterRound.value = 0
  prevRedditRound.value = 0
  startError.value = null
  isStarting.value = false
  isStopping.value = false
  stopPolling()  // Stop any existing polling
  stopEnsemblePolling()
  ensemble.value = { active: false, done: false, taskId: null, progress: 0, message: '', result: null }
}

// Start simulation
const doStartSimulation = async (options = {}) => {
  const shouldForce = options?.force === true
  if (isStarting.value || (!shouldForce && phase.value !== 0)) return
  if (!props.simulationId) {
    addLog('Error: Missing simulationId')
    return
  }

  // Reset all states first to avoid impact from previous simulation
  resetAllState()

  isStarting.value = true
  startError.value = null
  addLog(`${shouldForce ? 'Re-running' : 'Starting'} ${selectedPlatforms.value.join(' + ')} simulation...`)
  emit('update-status', 'starting')

  try {
    const realistic = props.runtimeMode !== 'fast'
    const configResponse = await getSimulationConfig(props.simulationId)
    if (isUnmounted) return
    effectiveConfig.value = configResponse.data
    const selected = configResponse.data?.prediction_settings || {}
    const economy = normalizeEconomySettings(effectiveEconomyInput())
    const params = {
      simulation_id: props.simulationId,
      platform: selected.platform || 'parallel',
      force: shouldForce,
      // Realistic mode grounds agents each round (forecast target + their graph-derived
      // stance) and writes activity back to the graph; fast mode skips both for speed.
      enable_graph_memory_update: realistic && selected.memory_mode !== 'off',
      scenario_id: configResponse.data?.active_scenario_id || 'baseline',
      seed: configResponse.data?.seed ?? selected.seed ?? 42,
      memory_mode: realistic ? (selected.memory_mode || 'practical') : 'off',
      runtime_mode: props.runtimeMode || undefined,
      economy
    }

    if (props.maxRounds) {
      params.max_rounds = props.maxRounds
      addLog(`Set max simulation rounds: ${props.maxRounds}`)
    }

    addLog(realistic
      ? `Realistic runtime mode: memory ${params.memory_mode}; graph memory ${params.enable_graph_memory_update ? 'enabled' : 'disabled'}`
      : 'Fast preview mode: forecast memory and live graph updates disabled')
    addLog(
      economy.enabled
        ? 'Economic twin enabled: shared identities, synchronized decisions, and balanced settlement'
        : 'Economic twin disabled for this run'
    )

    const res = await startSimulation(params)
    if (isUnmounted) return

    if (res?.success && res.data) {
      if (res.data.force_restarted) {
        addLog('✓ Cleaned old simulation logs and restarted simulation')
      }
      addLog('✓ Simulation engine started successfully')
      addLog(`  ├─ PID: ${res.data.process_pid || '-'}`)

      phase.value = 1
      runStatus.value = res.data
      emit('update-status', res.data.runner_status || 'starting')

      startStatusPolling()
      startDetailPolling()
      if (economy.enabled) startEconomyPolling()
    } else {
      startError.value = res.error || 'Start failed'
      addLog(`✗ Start failed: ${res.error || 'Unknown error'}`)
      emit('update-status', 'error')
    }
  } catch (err) {
    if (isUnmounted) return
    startError.value = err.message
    addLog(`✗ Start exception: ${err.message}`)
    emit('update-status', 'error')
  } finally {
    if (!isUnmounted) isStarting.value = false
  }
}

// Stop simulation
const handleStopSimulation = async () => {
  if (!props.simulationId) return

  isStopping.value = true
  addLog('Stopping simulation...')

  try {
    const res = await stopSimulation({ simulation_id: props.simulationId })

    if (res.success) {
      addLog('✓ Simulation stopped')
      phase.value = 2
      runStatus.value = { ...runStatus.value, ...res.data, runner_status: 'stopped' }
      stopPolling()
      fetchRunStatusDetail()
      loadDiagnostics()
      emit('update-status', 'stopped')
    } else {
      addLog(`Stop failed: ${res.error || 'Unknown error'}`)
    }
  } catch (err) {
    addLog(`Stop exception: ${err.message}`)
  } finally {
    isStopping.value = false
  }
}

// --- Ensemble (multi-seed) run ---
let ensembleTimer = null

const stopEnsemblePolling = () => {
  if (ensembleTimer) {
    clearInterval(ensembleTimer)
    ensembleTimer = null
  }
}

// Run the simulation N times with different seeds and aggregate the grounded forecast.
// This replaces the single stochastic run as the forecast basis: the backend persists
// ensemble_signal.json, which the report's forecast prefers over any single run.
const doRunEnsemble = async () => {
  if (!props.simulationId || ensemble.value.active || isStarting.value || phase.value !== 2 || runStatus.value.runner_status !== 'completed') return
  const priorPhase = phase.value
  const priorStatus = runStatus.value.runner_status
  stopPolling()

  ensemble.value = {
    active: true,
    done: false,
    taskId: null,
    progress: 0,
    message: `Starting ${props.ensembleRuns}-seed ensemble…`,
    result: null
  }
  phase.value = 1
  emit('update-status', 'processing')
  addLog(`Starting ${props.ensembleRuns}-seed ensemble (each seed re-runs the simulation and grounds the forecast)…`)

  try {
    const realistic = props.runtimeMode !== 'fast'
    const selected = effectiveConfig.value?.prediction_settings || {}
    const memoryMode = realistic ? (selected.memory_mode || 'practical') : 'off'
    const res = await runEnsemble({
      simulation_id: props.simulationId,
      runs: props.ensembleRuns,
      max_rounds: props.maxRounds || undefined,
      platform: selected.platform || 'parallel',
      memory_mode: memoryMode,
      economy: normalizeEconomySettings(effectiveEconomyInput()),
      enable_graph_memory_update: realistic && memoryMode !== 'off'
    })
    if (isUnmounted) return

    if (res.success && res.data?.task_id) {
      ensemble.value.taskId = res.data.task_id
      addLog(`✓ Ensemble started (task ${res.data.task_id})`)
      startEnsemblePolling()
    } else {
      throw new Error(res.error || 'Failed to start ensemble')
    }
  } catch (err) {
    if (isUnmounted) return
    ensemble.value.active = false
    const reason = err.response?.data?.error || err.message
    ensemble.value.message = reason === 'runtime_limit'
      ? 'Ensemble did not start: the workflow time allowance expired. Renew the allowance above, then retry manually.'
      : `Ensemble did not start: ${reason}`
    phase.value = priorPhase
    addLog(`✗ Ensemble failed to start: ${err.message}`)
    emit('update-status', priorStatus)
  }
}

const startEnsemblePolling = () => {
  stopEnsemblePolling()
  if (isUnmounted) return
  ensembleTimer = setInterval(noOverlap(fetchEnsembleStatus), 4000)
}

const fetchEnsembleStatus = async () => {
  if (isUnmounted || !ensemble.value.taskId) return

  try {
    const res = await getEnsembleStatus({ task_id: ensemble.value.taskId })
    if (isUnmounted || !res?.success || !res.data) return

    const task = res.data
    ensemble.value.progress = task.progress || 0
    if (task.message) ensemble.value.message = task.message

    if (task.status === 'completed') {
      stopEnsemblePolling()
      ensemble.value.active = false
      ensemble.value.done = true
      ensemble.value.result = task.result?.ensemble || task.ensemble || null
      phase.value = 2

      const agg = ensemble.value.result
      if (agg) {
        addLog(
          `✓ Ensemble complete: ${agg.completed_runs}/${agg.runs} runs, ` +
          `net sentiment ${formatSigned(agg.mean_net)} ± ${(agg.std_net ?? 0)}, ` +
          `${agg.total_actions || 0} total actions`
        )
      } else {
        addLog('✓ Ensemble complete')
      }
      addLog('Forecast will now be grounded on the aggregated ensemble signal.')
      emit('update-status', 'completed')
      loadDiagnostics()
    } else if (task.status === 'failed') {
      stopEnsemblePolling()
      ensemble.value.active = false
      ensemble.value.message = `Ensemble failed: ${task.error || 'Unknown error'}. Partial activity is retained.`
      await fetchRunStatus()
      if (isUnmounted) return
      phase.value = 2
      addLog(`✗ Ensemble failed: ${task.error || 'Unknown error'}`)
      emit('update-status', 'error')
    }
  } catch (err) {
    console.warn('Failed to fetch ensemble status:', err)
  }
}

const formatSigned = (value) => {
  const n = Number(value || 0)
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}`
}

// Polling & SSE stream status
let statusTimer = null
let statusStreamUnsub = null
let detailTimer = null
let economyTimer = null

const startStatusFallbackPoll = () => {
  if (isUnmounted || statusTimer) return () => {}
  statusTimer = setInterval(noOverlap(fetchRunStatus), 2000)
  return () => {
    if (statusTimer) {
      clearInterval(statusTimer)
      statusTimer = null
    }
  }
}

const startStatusPolling = () => {
  if (statusStreamUnsub) {
    const unsub = statusStreamUnsub
    statusStreamUnsub = null
    unsub()
  }
  if (statusTimer) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  if (isUnmounted) return
  if (isDemoMode() || !props.simulationId) {
    startStatusFallbackPoll()
    return
  }
  statusStreamUnsub = subscribeProgressStream(`/api/stream/simulation/${encodeURIComponent(props.simulationId)}`, {
    onProgress: (data) => applyRunStatusData(data),
    onDone: (info) => {
      statusStreamUnsub = null
      if (isUnmounted) return
      if (info?.reason === 'timeout') {
        startStatusFallbackPoll()
      } else if (info?.data) {
        applyRunStatusData(info.data)
      }
    },
    fallbackPoll: () => startStatusFallbackPoll()
  })
}

const startDetailPolling = () => {
  if (detailTimer) {
    clearInterval(detailTimer)
    detailTimer = null
  }
  if (isUnmounted) return
  detailTimer = setInterval(noOverlap(fetchRunStatusDetail), 3000)
}

const startEconomyPolling = () => {
  if (economyTimer) {
    clearInterval(economyTimer)
    economyTimer = null
  }
  if (isUnmounted) return
  const poll = noOverlap(loadEconomy)
  poll()
  economyTimer = setInterval(poll, 5000)
}

const stopPolling = () => {
  if (statusStreamUnsub) {
    const unsub = statusStreamUnsub
    statusStreamUnsub = null
    unsub()
  }
  if (statusTimer) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  if (detailTimer) {
    clearInterval(detailTimer)
    detailTimer = null
  }
  if (economyTimer) {
    clearInterval(economyTimer)
    economyTimer = null
  }
}

// Track previous rounds for each platform to detect changes and output logs
const prevTwitterRound = ref(0)
const prevRedditRound = ref(0)

const applyRunStatusData = (data) => {
  if (isUnmounted || !data) return

  runStatus.value = { ...runStatus.value, ...data }
  if (data.runner_status) emit('update-status', data.runner_status)

  // Detect round changes for each platform and output logs
  if (data.twitter_current_round > prevTwitterRound.value) {
    addLog(`[Info Plaza] R${data.twitter_current_round}/${data.total_rounds} | T:${data.twitter_simulated_hours || 0}h | A:${data.twitter_actions_count}`)
    prevTwitterRound.value = data.twitter_current_round
  }

  if (data.reddit_current_round > prevRedditRound.value) {
    addLog(`[Topic Community] R${data.reddit_current_round}/${data.total_rounds} | T:${data.reddit_simulated_hours || 0}h | A:${data.reddit_actions_count}`)
    prevRedditRound.value = data.reddit_current_round
  }

  // Check if simulation is complete (via runner_status or platform completion status)
  const isStopped = data.runner_status === 'stopped'
  const isFailed = data.runner_status === 'failed'
  const isCompleted = data.runner_status === 'completed'

  // Additional check: if backend hasn't updated runner_status yet, but platforms have reported completion
  // Check via twitter_completed and reddit_completed status
  const platformsCompleted = checkPlatformsCompleted(data)

  if (isStopped || isFailed || isCompleted) {
    addLog(isStopped || isFailed ? `Simulation ${data.runner_status}: ${data.error || 'operator stop'}; partial output retained` : `Simulation rounds ended; activity result: ${data.activity_summary?.activity_outcome || 'unverified'}`)
    phase.value = 2
    stopPolling()
    fetchRunStatusDetail()
    loadEconomy()
    loadDiagnostics()
  }
}

const fetchRunStatus = async () => {
  if (isUnmounted || !props.simulationId) return

  try {
    const res = await getRunStatus(props.simulationId)
    if (isUnmounted) return

    if (res?.success && res.data) {
      applyRunStatusData(res.data)
    }
  } catch (err) {
    console.warn('Failed to fetch run status:', err)
  }
}

const loadEconomy = async () => {
  if (isUnmounted || !props.simulationId || !isEconomyEnabled.value) return
  try {
    const [summaryRes, eventsRes] = await Promise.all([
      getEconomySummary(props.simulationId),
      getEconomyEvents(props.simulationId, { limit: 8 })
    ])
    if (isUnmounted) return
    if (summaryRes?.success && summaryRes.data) economySummary.value = summaryRes.data
    if (eventsRes?.success && eventsRes.data) economyEvents.value = eventsRes.data.events || []
  } catch (err) {
    if (err?.response?.status !== 404) console.warn('Failed to fetch economic twin:', err)
  }
}

const loadDiagnostics = async () => {
  if (isUnmounted || !props.simulationId) return
  try {
    const res = await getRunDiagnostics(props.simulationId)
    if (isUnmounted) return
    if (res?.success && res.data) {
      diagnostics.value = res.data
      const quality = res.data.quality_report || {}
      addLog(`Run diagnostics: ${res.data.summary?.actions_count || 0} actions, ${res.data.off_track_agents?.length || 0} off-track agents`)
      if (quality.recommended_next_run && quality.recommended_next_run !== 'none') {
        addLog(`Run quality recommendation: ${quality.recommended_next_run}`)
      }
    }
  } catch (err) {
    console.warn('Failed to fetch diagnostics:', err)
  }
}

// Check if all enabled platforms have completed
const checkPlatformsCompleted = (data) => {
  // If no platform data, return false
  if (!data) return false

  // Check completion status for each platform
  const twitterCompleted = data.twitter_completed === true
  const redditCompleted = data.reddit_completed === true

  // If at least one platform completed, check if all enabled platforms are complete
  // Determine if platform is enabled via actions_count (count > 0 or running was true)
  const twitterEnabled = (data.twitter_actions_count > 0) || data.twitter_running || twitterCompleted
  const redditEnabled = (data.reddit_actions_count > 0) || data.reddit_running || redditCompleted

  // If no platform is enabled, return false
  if (!twitterEnabled && !redditEnabled) return false

  // Check if all enabled platforms are complete
  if (twitterEnabled && !twitterCompleted) return false
  if (redditEnabled && !redditCompleted) return false

  return true
}

const fetchRunStatusDetail = async () => {
  if (isUnmounted || !props.simulationId) return

  try {
    const res = await getRunStatusDetail(props.simulationId)
    if (isUnmounted) return

    if (res?.success && res.data) {
      // Use all_actions to get complete action list
      const serverActions = res.data.all_actions || []
      if (res.data.activity_summary) {
        runStatus.value = { ...runStatus.value, activity_summary: res.data.activity_summary, platform_activity: res.data.platform_activity }
      }

      // Incrementally add new actions (with deduplication)
      let newActionsAdded = 0
      serverActions.forEach(action => {
        // Generate unique ID
        const actionId = action.id || (action.trace_id != null ? `${action.platform}:trace:${action.trace_id}` : `${action.timestamp}-${action.platform}-${action.agent_id}-${action.action_type}`)

        if (!actionIds.value.has(actionId)) {
          actionIds.value.add(actionId)
          allActions.value.push({
            ...action,
            _uniqueId: actionId
          })
          newActionsAdded++
        }
      })

      // Don't auto-scroll, let user freely view timeline
      // New actions will be appended at the bottom
    }
  } catch (err) {
    console.warn('Failed to fetch detailed status:', err)
  }
}

// Helpers
const getActionTypeLabel = (type) => {
  const labels = {
    'CREATE_POST': 'POST',
    'REPOST': 'REPOST',
    'LIKE_POST': 'LIKE',
    'CREATE_COMMENT': 'COMMENT',
    'LIKE_COMMENT': 'LIKE',
    'DO_NOTHING': 'IDLE',
    'FOLLOW': 'FOLLOW',
    'SEARCH_POSTS': 'SEARCH',
    'QUOTE_POST': 'QUOTE',
    'UPVOTE_POST': 'UPVOTE',
    'DOWNVOTE_POST': 'DOWNVOTE'
  }
  return labels[type] || type || 'UNKNOWN'
}

const getActionTypeClass = (type) => {
  const classes = {
    'CREATE_POST': 'badge-post',
    'REPOST': 'badge-action',
    'LIKE_POST': 'badge-action',
    'CREATE_COMMENT': 'badge-comment',
    'LIKE_COMMENT': 'badge-action',
    'QUOTE_POST': 'badge-post',
    'FOLLOW': 'badge-meta',
    'SEARCH_POSTS': 'badge-meta',
    'UPVOTE_POST': 'badge-action',
    'DOWNVOTE_POST': 'badge-action',
    'DO_NOTHING': 'badge-idle'
  }
  return classes[type] || 'badge-default'
}

const truncateContent = (content, maxLength = 100) => {
  if (!content) return ''
  if (content.length > maxLength) return content.substring(0, maxLength) + '...'
  return content
}

const formatActionTime = (timestamp) => {
  if (!timestamp) return ''
  try {
    return new Date(timestamp).toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' })
  } catch {
    return ''
  }
}

const handleNextStep = async () => {
  if (!props.simulationId) {
    addLog('Error: Missing simulationId')
    return
  }

  if (isGeneratingReport.value) {
    addLog('Report generation request sent, please wait...')
    return
  }

  isGeneratingReport.value = true
  startError.value = null
  addLog('Starting report generation...')

  try {
    const res = await generateReport({
      simulation_id: props.simulationId,
      force_regenerate: true,
      strict_antirepetition: true,
      evidence_only: evidenceOnly.value
    })
    if (isUnmounted) return

    if (res?.success && res.data) {
      const reportId = res.data.report_id
      addLog(`✓ Report generation task started: ${reportId}`)

      // Navigate to report page
      router.push({ name: 'Report', params: { reportId } })
    } else {
      const errMsg = res?.error || 'Failed to start report generation'
      startError.value = errMsg
      addLog(`✗ Failed to start report generation: ${errMsg}`)
      isGeneratingReport.value = false
    }
  } catch (err) {
    if (isUnmounted) return
    const errMsg = err?.response?.data?.error || err?.message || 'Failed to start report generation'
    startError.value = errMsg
    addLog(`✗ Report generation exception: ${errMsg}`)
    isGeneratingReport.value = false
  }
}

const recoverEnsembleState = async () => {
  if (isUnmounted || !props.simulationId || typeof getEnsembleStatus !== 'function') return
  try {
    const ensRes = await getEnsembleStatus({ simulation_id: props.simulationId })
    if (isUnmounted || !ensRes?.success || !ensRes.data) return
    const ensData = ensRes.data
    if (ensData.status === 'completed') {
      const agg = ensData.ensemble || ensData.result?.ensemble || null
      if (agg) {
        ensemble.value = {
          active: false,
          done: true,
          taskId: ensData.task_id || null,
          progress: 100,
          message: ensData.message || `Loaded ${agg.completed_runs ?? agg.runs}/${agg.runs} ensemble runs.`,
          result: agg
        }
      }
    } else if (['pending', 'processing', 'running'].includes(ensData.status) && ensData.task_id) {
      ensemble.value = {
        active: true,
        done: false,
        taskId: ensData.task_id,
        progress: ensData.progress || 0,
        message: ensData.message || 'Resumed ensemble monitoring…',
        result: null
      }
      phase.value = 1
      emit('update-status', 'processing')
      startEnsemblePolling()
    }
  } catch {
    // Non-fatal: ensemble recovery is best-effort
  }
}

watch(() => props.economySettings?.enabled, (enabled) => {
  if (!enabled || isUnmounted) return
  if (phase.value === 1 && !economyTimer) {
    startEconomyPolling()
  } else if (phase.value === 2 && !economySummary.value) {
    loadEconomy()
  }
})

// Scroll log to bottom
const logContent = ref(null)
watch(() => props.systemLogs?.length, () => {
  nextTick(() => {
    if (logContent.value) {
      logContent.value.scrollTop = logContent.value.scrollHeight
    }
  })
})

onMounted(async () => {
  addLog('Step3 Simulation initialization')
  if (props.simulationId) {
    try {
      const cfgRes = await getSimulationConfig(props.simulationId)
      if (isUnmounted) return
      effectiveConfig.value = cfgRes?.data || null
      const response = await getRunStatus(props.simulationId)
      if (isUnmounted) return
      if (response?.success && response.data) {
        runStatus.value = response.data
        emit('update-status', response.data.runner_status || 'idle')
        await fetchRunStatusDetail()
        if (isUnmounted) return
        if (['running', 'starting', 'stopping'].includes(response.data.runner_status)) {
          phase.value = 1
          startStatusPolling()
          startDetailPolling()
          if (isEconomyEnabled.value) startEconomyPolling()
        } else if (['completed', 'stopped', 'failed'].includes(response.data.runner_status)) {
          phase.value = 2
          loadDiagnostics()
          if (isEconomyEnabled.value) loadEconomy()
          emit('update-status', response.data.runner_status)
        }
      }
      await recoverEnsembleState()
    } catch (err) {
      if (!isUnmounted) startError.value = err.message
    }
  }
})

onUnmounted(() => {
  isUnmounted = true
  stopPolling()
  stopEnsemblePolling()
})
</script>

<style scoped>
.simulation-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  font-family: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif;
  overflow-y: auto;
  overflow-x: hidden;
}
.report-option { margin: 0; padding: 8px 16px; font-size: 12px; color: #374151; }
.origin-label { font-size: 11px; color: #4b5563; }
.effective-settings { padding: 8px 12px; font: 12px/1.5 system-ui, sans-serif; overflow-wrap: anywhere; flex-shrink: 0; background: #f6f8fb; color: #1f2a36; }

/* --- Control Bar --- */
.control-bar {
  background: #FFF;
  padding: 12px 24px;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px 14px;
  border-bottom: 1px solid #EAEAEA;
  z-index: 10;
  min-height: 64px;
}

.status-group {
  display: flex;
  gap: 12px;
}

/* Platform Status Cards */
.platform-status {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 12px;
  border-radius: 4px;
  background: #FAFAFA;
  border: 1px solid #EAEAEA;
  opacity: 1;
  transition: background-color 0.3s, border-color 0.3s;
  min-width: 140px;
  position: relative;
  cursor: pointer;
}

.platform-status.active {
  opacity: 1;
  border-color: #333;
  background: #FFF;
}

.platform-status.completed {
  opacity: 1;
  border-color: #1A936F;
  background: #F2FAF6;
}

/* Actions Tooltip */
.actions-tooltip {
  position: absolute;
  top: 100%;
  left: 50%;
  transform: translateX(-50%);
  margin-top: 8px;
  padding: 10px 14px;
  background: #000;
  color: #FFF;
  border-radius: 4px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
  opacity: 0;
  visibility: hidden;
  transition: all 0.2s ease;
  z-index: 100;
  min-width: 180px;
  pointer-events: none;
}

.actions-tooltip::before {
  content: '';
  position: absolute;
  top: -6px;
  left: 50%;
  transform: translateX(-50%);
  border-left: 6px solid transparent;
  border-right: 6px solid transparent;
  border-bottom: 6px solid #000;
}

.platform-status:hover .actions-tooltip {
  opacity: 1;
  visibility: visible;
}

.tooltip-title {
  font-size: 10px;
  font-weight: 600;
  color: #999;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  margin-bottom: 8px;
}

.tooltip-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.tooltip-action {
  font-size: 10px;
  font-weight: 600;
  padding: 3px 8px;
  background: rgba(255, 255, 255, 0.15);
  border-radius: 2px;
  color: #FFF;
  letter-spacing: 0.03em;
}

.platform-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 2px;
}

.platform-name {
  font-size: 11px;
  font-weight: 700;
  color: #000;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.platform-status.twitter .platform-icon { color: #000; }
.platform-status.reddit .platform-icon { color: #000; }

.platform-stats {
  display: flex;
  gap: 10px;
}

.stat {
  display: flex;
  align-items: baseline;
  gap: 3px;
}

.stat-label {
  font-size: 8px;
  color: #626B78;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.stat-value {
  font-size: 11px;
  font-weight: 600;
  color: #333;
}

.stat-total, .stat-unit {
  font-size: 9px;
  color: #626B78;
  font-weight: 400;
}

.status-badge {
  margin-left: auto;
  color: #1A936F;
  display: flex;
  align-items: center;
}

/* Action Button */
.action-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 20px;
  font-size: 13px;
  font-weight: 600;
  border: none;
  border-radius: 4px;
  cursor: pointer;
  transition: all 0.2s ease;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.action-btn.primary {
  background: #000;
  color: #FFF;
}

.action-btn.primary:hover:not(:disabled) {
  background: #333;
}

.action-btn.secondary {
  background: #FFF;
  color: #111827;
  border: 1px solid #D1D5DB;
}

.action-btn.secondary:hover:not(:disabled) {
  background: #F3F4F6;
}

.action-btn:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}

.action-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.action-btn.ensemble {
  background: #FFF;
  color: #1A936F;
  border: 1px solid #1A936F;
}

.action-btn.ensemble:hover:not(:disabled) {
  background: #F2FAF6;
}

.action-btn.fork-nav {
  background: #FFF5EF;
  color: #C2410C;
  border: 1px solid #FDBA74;
}

.action-btn.fork-nav:hover:not(:disabled) {
  background: #FFEDD5;
  border-color: #FF4500;
}

/* Ensemble progress card */
.ensemble-card.active {
  opacity: 1;
  border-color: #1A936F;
  background: #F2FAF6;
}

.ensemble-progress-track {
  margin-top: 6px;
  width: 100%;
  height: 4px;
  border-radius: 2px;
  background: #E4EFE9;
  overflow: hidden;
}

.ensemble-progress-fill {
  height: 100%;
  background: #1A936F;
  border-radius: 2px;
  transition: width 0.4s ease;
}

/* --- Main Content Area --- */
.main-content-area {
  flex: 1 0 360px;
  min-height: 360px;
  overflow-y: auto;
  position: relative;
  background: #FFF;
}

.diagnostics-panel {
  border-top: 1px solid #EAEAEA;
  background: #FFFFFF;
  padding: 12px 24px;
  flex-shrink: 0;
}

.economy-panel {
  border-top: 1px solid #DDE7E3;
  background: #F7FBF9;
  padding: 12px 24px;
  flex-shrink: 0;
}

.economy-grid .diagnostic-metric {
  background: #FFFFFF;
  border-color: #D7E7DF;
}

.economy-events {
  margin-top: 8px;
  border: 1px solid #D7E7DF;
  border-radius: 4px;
  padding: 8px;
  background: #FFFFFF;
}

.economy-error {
  margin-top: 8px;
  border: 1px solid #FECACA;
  border-radius: 4px;
  padding: 8px 10px;
  color: #991B1B;
  background: #FEF2F2;
  font-size: 11px;
}

.economy-event-row strong {
  text-transform: uppercase;
  font-size: 10px;
  color: #047857;
}

.diagnostics-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.diagnostics-title {
  font-size: 12px;
  font-weight: 700;
  text-transform: uppercase;
  color: #111827;
}

.diagnostics-badge {
  font-size: 10px;
  font-weight: 700;
  color: #047857;
  background: #ECFDF5;
  border: 1px solid #A7F3D0;
  border-radius: 4px;
  padding: 3px 8px;
  text-transform: uppercase;
}

.diagnostics-header-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.diagnostics-export-btn {
  font-size: 10px;
  font-weight: 700;
  color: #374151;
  background: #FFF;
  border: 1px solid #D1D5DB;
  border-radius: 4px;
  padding: 3px 8px;
  text-transform: uppercase;
  cursor: pointer;
  transition: background 0.15s ease;
}
.diagnostics-export-btn:hover { background: #F3F4F6; }

.diagnostics-topics {
  margin-top: 8px;
  border: 1px solid #E5E7EB;
  border-radius: 4px;
  padding: 8px;
}
.topic-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.topic-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  font-weight: 600;
  color: #374151;
  background: #F9FAFB;
  border: 1px solid #E5E7EB;
  border-radius: 999px;
  padding: 2px 8px;
  text-transform: capitalize;
}
.topic-chip-count {
  font-size: 10px;
  font-weight: 800;
  color: #047857;
}

.diagnostics-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.diagnostic-metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  border: 1px solid #E5E7EB;
  border-radius: 4px;
  padding: 8px;
  background: #FBFBFB;
}

.metric-value {
  font-size: 16px;
  font-weight: 700;
  color: #111827;
}

.metric-label {
  font-size: 10px;
  text-transform: uppercase;
  color: #6B7280;
}

.diagnostics-lists {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 8px;
}

.diagnostics-list {
  border: 1px solid #E5E7EB;
  border-radius: 4px;
  padding: 8px;
}

.list-title {
  display: block;
  font-size: 10px;
  font-weight: 700;
  color: #6B7280;
  text-transform: uppercase;
  margin-bottom: 6px;
}

.list-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: #111827;
  padding: 3px 0;
}

.list-empty {
  font-size: 12px;
  color: #9CA3AF;
}

/* Timeline Header */
.timeline-header {
  position: sticky;
  top: 0;
  background: rgba(255, 255, 255, 0.9);
  backdrop-filter: blur(8px);
  padding: 12px 24px;
  border-bottom: 1px solid #EAEAEA;
  z-index: 5;
  display: flex;
  justify-content: center;
}

.timeline-stats {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 11px;
  color: #666;
  background: #F5F5F5;
  padding: 4px 12px;
  border-radius: 20px;
}

.total-count {
  font-weight: 600;
  color: #333;
}

.platform-breakdown {
  display: flex;
  align-items: center;
  gap: 8px;
}

.breakdown-item {
  display: flex;
  align-items: center;
  gap: 4px;
}

.breakdown-divider { color: #DDD; }
.breakdown-item.twitter { color: #000; }
.breakdown-item.reddit { color: #000; }

/* --- Timeline Feed --- */
.timeline-feed {
  padding: 24px 0;
  position: relative;
  min-height: 100%;
  max-width: 900px;
  margin: 0 auto;
}

.timeline-axis {
  position: absolute;
  left: 50%;
  top: 0;
  bottom: 0;
  width: 1px;
  background: #EAEAEA; /* Cleaner line */
  transform: translateX(-50%);
}

.timeline-item {
  display: flex;
  justify-content: center;
  margin-bottom: 32px;
  position: relative;
  width: 100%;
}

.timeline-marker {
  position: absolute;
  left: 50%;
  top: 24px;
  width: 10px;
  height: 10px;
  background: #FFF;
  border: 1px solid #CCC;
  border-radius: 50%;
  transform: translateX(-50%);
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
}

.marker-dot {
  width: 4px;
  height: 4px;
  background: #CCC;
  border-radius: 50%;
}

.timeline-item.twitter .marker-dot { background: #000; }
.timeline-item.reddit .marker-dot { background: #000; }
.timeline-item.twitter .timeline-marker { border-color: #000; }
.timeline-item.reddit .timeline-marker { border-color: #000; }

/* Card Layout */
.timeline-card {
  width: calc(100% - 48px);
  background: #FFF;
  border-radius: 2px;
  padding: 16px 20px;
  border: 1px solid #EAEAEA;
  box-shadow: 0 2px 10px rgba(0,0,0,0.02);
  position: relative;
  transition: box-shadow 0.2s, border-color 0.2s;
}

.timeline-card:hover {
  box-shadow: 0 4px 12px rgba(0,0,0,0.05);
  border-color: #DDD;
}

/* Left side (Twitter) */
.timeline-item.twitter {
  justify-content: flex-start;
  padding-right: 50%;
}
.timeline-item.twitter .timeline-card {
  margin-left: auto;
  margin-right: 32px; /* Gap from axis */
}

/* Right side (Reddit) */
.timeline-item.reddit {
  justify-content: flex-end;
  padding-left: 50%;
}
.timeline-item.reddit .timeline-card {
  margin-right: auto;
  margin-left: 32px; /* Gap from axis */
}

/* Single-platform mode: collapse 2-column split into full-width left-anchored feed */
.timeline-feed.single-platform .timeline-axis {
  left: 16px;
}
.timeline-feed.single-platform .timeline-marker {
  left: 16px;
}
.timeline-feed.single-platform .timeline-item.twitter,
.timeline-feed.single-platform .timeline-item.reddit {
  justify-content: flex-start;
  padding-left: 40px;
  padding-right: 0;
}
.timeline-feed.single-platform .timeline-item.twitter .timeline-card,
.timeline-feed.single-platform .timeline-item.reddit .timeline-card {
  width: 100%;
  margin-left: 0;
  margin-right: 0;
}

/* Card Content Styles */
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid #F5F5F5;
}

.agent-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.avatar-placeholder {
  width: 24px;
  height: 24px;
  background: #000;
  color: #FFF;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  text-transform: uppercase;
}

.agent-name {
  font-size: 13px;
  font-weight: 600;
  color: #000;
}

.header-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.platform-indicator {
  color: #999;
  display: flex;
  align-items: center;
}

.action-badge {
  font-size: 9px;
  padding: 2px 6px;
  border-radius: 2px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  border: 1px solid transparent;
}

/* Monochromatic Badges */
.badge-post { background: #F0F0F0; color: #333; border-color: #E0E0E0; }
.badge-comment { background: #F0F0F0; color: #666; border-color: #E0E0E0; }
.badge-action { background: #FFF; color: #666; border: 1px solid #E0E0E0; }
.badge-meta { background: #FAFAFA; color: #999; border: 1px dashed #DDD; }
.badge-idle { opacity: 0.5; }

.content-text {
  font-size: 13px;
  line-height: 1.6;
  color: #333;
  margin-bottom: 10px;
}

.content-text.main-text {
  font-size: 14px;
  color: #000;
}

/* Info Blocks (Quote, Repost, etc) */
.quoted-block, .repost-content {
  background: #F9F9F9;
  border: 1px solid #EEE;
  padding: 10px 12px;
  border-radius: 2px;
  margin-top: 8px;
  font-size: 12px;
  color: #555;
}

.quote-header, .repost-info, .like-info, .search-info, .follow-info, .vote-info, .idle-info, .comment-context {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  font-size: 11px;
  color: #666;
}

.icon-small {
  color: #999;
}
.icon-small.filled {
  color: #999; /* Keep icons neutral unless highlighted */
}

.search-query {
  font-family: 'JetBrains Mono', monospace;
  background: #F0F0F0;
  padding: 0 4px;
  border-radius: 2px;
}

.card-footer {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
  font-size: 10px;
  color: #BBB;
  font-family: 'JetBrains Mono', monospace;
}

/* Waiting State */
.waiting-state {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
  color: #CCC;
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.1em;
}

.pulse-ring {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  border: 1px solid #EAEAEA;
  animation: ripple 2s infinite;
}

@keyframes ripple {
  0% { transform: scale(0.8); opacity: 1; border-color: #CCC; }
  100% { transform: scale(2.5); opacity: 0; border-color: #EAEAEA; }
}

/* Animation */
.timeline-item-enter-active,
.timeline-item-leave-active {
  transition: all 0.4s cubic-bezier(0.165, 0.84, 0.44, 1);
}

.timeline-item-enter-from {
  opacity: 0;
  transform: translateY(20px);
}

.timeline-item-leave-to {
  opacity: 0;
}

/* Logs */
.system-logs {
  background: #000;
  color: #DDD;
  padding: 16px;
  font-family: 'JetBrains Mono', monospace;
  border-top: 1px solid #222;
  flex-shrink: 0;
}

.log-header {
  display: flex;
  justify-content: space-between;
  border-bottom: 1px solid #333;
  padding-bottom: 8px;
  margin-bottom: 8px;
  font-size: 10px;
  color: #666;
}

.log-content {
  display: flex;
  flex-direction: column;
  gap: 4px;
  height: 100px;
  overflow-y: auto;
  padding-right: 4px;
}

.log-content::-webkit-scrollbar { width: 4px; }
.log-content::-webkit-scrollbar-thumb { background: #333; border-radius: 2px; }

.log-line {
  font-size: 11px;
  display: flex;
  gap: 12px;
  line-height: 1.5;
}

.log-time { color: #555; min-width: 75px; }
.log-msg { color: #BBB; word-break: break-all; }
.mono { font-family: 'JetBrains Mono', monospace; }

/* Loading spinner for button */
.loading-spinner-small {
  display: inline-block;
  width: 14px;
  height: 14px;
  border: 2px solid rgba(255, 255, 255, 0.3);
  border-top-color: #FFF;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
  margin-right: 6px;
}
/* Guided simulation progress */
.simulation-guide { padding: 16px 24px; border-bottom: 1px solid #e5e7eb; background: #f8fafc; flex-shrink: 0; }
.simulation-guide h1 { font-size: 22px; margin: 0 0 8px; text-wrap: balance; }
.simulation-guide p { font: 14px/1.5 system-ui, sans-serif; margin: 6px 0; color: #475569; }
.run-summary strong { color: #172b42; }
.control-bar { height: auto; flex-wrap: wrap; gap: 16px; flex-shrink: 0; }
.status-group, .action-controls { flex-wrap: wrap; min-width: 0; }
.next-help, .start-error { padding: 10px 24px; margin: 0; font: 14px/1.5 system-ui, sans-serif; color: #475569; flex-shrink: 0; }
.start-error { background: #fff4ed; color: #873e1c; }
.run-settings { padding: 8px 24px; border-bottom: 1px solid #e5e7eb; flex-shrink: 0; }
.run-settings summary { cursor: pointer; min-height: 40px; line-height: 40px; font-weight: 600; }
.run-settings .effective-settings { margin: 0; }
.action-btn, .diagnostics-export-btn { min-height: 44px; }
.simulation-panel :is(button, summary):focus-visible { outline: 2px solid #c73500; outline-offset: 3px; }
.stat-value { font-variant-numeric: tabular-nums; }
@media (max-width: 700px) {
  .simulation-panel { overflow-y: auto; }
  .simulation-guide, .control-bar, .next-help, .start-error, .run-settings { padding-left: 16px; padding-right: 16px; flex-shrink: 0; }
  .status-group { width: 100%; }
  .platform-status { flex: 1 1 100%; min-width: 0; }
  .action-controls { width: 100%; }
  .action-controls .action-btn { flex: 1 1 100%; }
  .main-content-area { min-height: 300px; flex: 0 0 auto; overflow: visible; }
  .timeline-feed { min-height: 0; padding: 16px; }
  .timeline-axis, .timeline-marker { display: none; }
  .timeline-item.twitter, .timeline-item.reddit { padding: 0; }
  .timeline-item.twitter .timeline-card, .timeline-item.reddit .timeline-card { width: 100%; margin: 0; box-sizing: border-box; }
  .timeline-card { min-width: 0; overflow-wrap: anywhere; padding: 16px; }
  .card-header, .header-meta { flex-wrap: wrap; gap: 8px; }
  .timeline-header, .timeline-stats { flex-wrap: wrap; }
  .diagnostics-grid, .diagnostics-lists { display: grid; grid-template-columns: 1fr 1fr; }
}
</style>
