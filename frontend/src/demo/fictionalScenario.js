import { DEMO_IDS } from './demoConfig.js'

const CREATED_AT = '2026-05-14T14:00:00.000Z'
const UPDATED_AT = '2026-05-14T15:12:00.000Z'

const SOURCE_FILES = [
  { filename: 'atlas-pricing-memo-v2.md', size: 14280 },
  { filename: 'customer-advisory-notes.txt', size: 9640 },
  { filename: 'community-forum-digest.md', size: 11120 },
]

const SIMULATION_REQUIREMENT =
  'Evaluate stakeholder reactions to Northwind DevTools raising Atlas Pro from $29/mo to $49/mo on June 1 with a 6-month legacy price lock and offline audit export. Focus on indie renewal risk, agency seat economics, and enterprise adoption; evidence-grounded qualitative review.'

const ONTOLOGY = {
  entity_types: [
    {
      name: 'Stakeholder',
      description: 'Customer, internal owner, or community moderator with a documented role in the pricing launch.',
      attributes: [
        { name: 'role', type: 'string', description: 'Documented organizational or community role' },
        { name: 'seat_tier', type: 'string', description: 'Current subscription segment' },
      ],
      examples: ['Maya Lin (Indie Maintainer)', 'Devon Brooks (Agency CTO)', 'Priya Nair (Enterprise Security Lead)'],
    },
    {
      name: 'ProductTier',
      description: 'Packaged subscription tier and bundled capabilities affected by the rollout.',
      attributes: [
        { name: 'monthly_price_usd', type: 'number', description: 'Proposed monthly list price per seat' },
      ],
      examples: ['Atlas Pro $49 Tier'],
    },
    {
      name: 'PolicyProposal',
      description: 'Rollout transition rule or concession intended to soften renewal impact.',
      attributes: [
        { name: 'duration_months', type: 'number', description: 'Grace window length in months' },
      ],
      examples: ['6-Month Legacy Price Lock'],
    },
    {
      name: 'Competitor',
      description: 'Alternative tool cited in customer advisory or forum threads.',
      attributes: [
        { name: 'licensing', type: 'string', description: 'Open-source or commercial model' },
      ],
      examples: ['HarborCLI (Open-Source Alternative)'],
    },
    {
      name: 'RiskFactor',
      description: 'Operational or retention risk explicitly raised across the source documents.',
      attributes: [
        { name: 'segment', type: 'string', description: 'Primary affected customer group' },
      ],
      examples: ['Small-Team Renewal Churn'],
    },
  ],
  edge_types: [
    {
      name: 'SUPPORTS',
      description: 'Explicitly backs a tier capability or rollout rule in source text.',
      source_targets: [{ source: 'Stakeholder', target: 'ProductTier' }],
    },
    {
      name: 'OPPOSES',
      description: 'Explicitly objects to the proposed price increase or packaging.',
      source_targets: [{ source: 'Stakeholder', target: 'ProductTier' }],
    },
    {
      name: 'QUESTIONS',
      description: 'Raises unresolved operational or communication questions without taking a directional stance.',
      source_targets: [{ source: 'Stakeholder', target: 'PolicyProposal' }],
    },
    {
      name: 'MITIGATES',
      description: 'Partially offsets a documented churn or adoption risk.',
      source_targets: [{ source: 'PolicyProposal', target: 'RiskFactor' }],
    },
    {
      name: 'COMPETES_WITH',
      description: 'Cited as a migration target during renewal evaluations.',
      source_targets: [{ source: 'Competitor', target: 'ProductTier' }],
    },
  ],
}

const GRAPH_NODES = [
  {
    uuid: 'node_atlas_pro',
    name: 'Atlas Pro $49 Tier',
    labels: ['Entity', 'ProductTier'],
    summary: 'Proposed June 1 tier moving list price from $29/mo to $49/mo while bundling 500 local-sync seats and offline audit exports.',
    attributes: { monthly_price_usd: '$49', previous_price_usd: '$29', effective_date: 'June 1' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_grace_lock',
    name: '6-Month Legacy Price Lock',
    labels: ['Entity', 'PolicyProposal'],
    summary: 'Transition rule preserving the $29/mo rate through November 30 for existing annual accounts; monthly plans are currently excluded.',
    attributes: { duration_months: 6, eligibility: 'Existing annual subscribers' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_maya_indie',
    name: 'Maya Lin (Indie Maintainer)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Solo maintainer running 3 open-source plugins on monthly Pro billing; objects to a 69% jump with no solo bridge tier.',
    attributes: { segment: 'Solo / Indie', billing: 'Monthly' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_devon_agency',
    name: 'Devon Brooks (Agency CTO)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Runs a 14-seat digital agency on annual billing; evaluates whether local-sync bundling offsets higher renewal rates after November.',
    attributes: { segment: 'SMB Agency', seats: 14 },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_priya_sec',
    name: 'Priya Nair (Enterprise Security Lead)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Leads security procurement for a 90-seat enterprise deployment; endorses the offline audit export as replacing a separate compliance add-on.',
    attributes: { segment: 'Enterprise', seats: 90 },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_tom_pm',
    name: 'Tom Alvarez (Northwind Product VP)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Author of atlas-pricing-memo-v2.md; argues bundled sync infrastructure requires higher ARPU to fund local-first storage engineering.',
    attributes: { team: 'Product Strategy', role: 'Sponsor' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_hana_oss',
    name: 'Hana Sato (OSS Community Moderator)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Volunteer forum moderator cataloging 94 threads after the leaked FAQ; stays neutral while pressing for clear monthly-vs-annual eligibility docs.',
    attributes: { role: 'Community Moderator', stance_source: 'Neutral observer' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_omar_finops',
    name: 'Omar Haddad (SaaS FinOps Analyst)',
    labels: ['Entity', 'Stakeholder'],
    summary: 'Advises mid-market engineering leaders on tool budgets; flags HarborCLI migration scripts gaining traction in renewal reviews.',
    attributes: { role: 'FinOps Advisory', focus: 'Renewal TCO' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_harbor_cli',
    name: 'HarborCLI (Open-Source Alternative)',
    labels: ['Entity', 'Competitor'],
    summary: 'Community-maintained CLI lacking visual graph inspection and audit exports, cited in 27 forum threads as a fallback for solo developers.',
    attributes: { licensing: 'MIT', gap: 'No offline audit export' },
    created_at: CREATED_AT,
  },
  {
    uuid: 'node_churn_risk',
    name: 'Small-Team Renewal Churn',
    labels: ['Entity', 'RiskFactor'],
    summary: 'Projected drop in monthly solo and 2–5 seat renewals if no sub-$40 solo tier or monthly grace window is offered.',
    attributes: { affected_segment: 'Monthly solo & micro-teams' },
    created_at: CREATED_AT,
  },
]

const GRAPH_EDGES = [
  {
    uuid: 'edge_01',
    source_node_uuid: 'node_tom_pm',
    target_node_uuid: 'node_atlas_pro',
    name: 'SUPPORTS',
    fact_type: 'SUPPORTS',
    fact: 'Tom Alvarez proposes raising Atlas Pro to $49/mo on June 1 to fund local-sync engineering and bundle offline audit exports.',
    episodes: ['atlas-pricing-memo-v2.md#chunk-1'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_02',
    source_node_uuid: 'node_priya_sec',
    target_node_uuid: 'node_atlas_pro',
    name: 'SUPPORTS',
    fact_type: 'SUPPORTS',
    fact: 'Priya Nair states bundling offline audit export inside the $49 tier removes a $18/seat compliance add-on her team previously budgeted.',
    episodes: ['customer-advisory-notes.txt#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_03',
    source_node_uuid: 'node_maya_indie',
    target_node_uuid: 'node_atlas_pro',
    name: 'OPPOSES',
    fact_type: 'OPPOSES',
    fact: 'Maya Lin objects to the 69% monthly increase from $29 to $49 because solo maintainers do not use multi-seat compliance exports.',
    episodes: ['customer-advisory-notes.txt#chunk-1'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_04',
    source_node_uuid: 'node_omar_finops',
    target_node_uuid: 'node_atlas_pro',
    name: 'OPPOSES',
    fact_type: 'OPPOSES',
    fact: 'Omar Haddad warns that bundling enterprise audit tooling into the default Pro list price triggers procurement scrutiny across 5–20 seat accounts.',
    episodes: ['community-forum-digest.md#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_05',
    source_node_uuid: 'node_devon_agency',
    target_node_uuid: 'node_grace_lock',
    name: 'QUESTIONS',
    fact_type: 'QUESTIONS',
    fact: 'Devon Brooks asks whether the 6-month legacy lock can extend to a 12-month $39 bridge rate for agencies committing to annual seat minimums.',
    episodes: ['customer-advisory-notes.txt#chunk-1'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_06',
    source_node_uuid: 'node_hana_oss',
    target_node_uuid: 'node_grace_lock',
    name: 'QUESTIONS',
    fact_type: 'QUESTIONS',
    fact: 'Hana Sato flags that the leaked FAQ draft did not clarify whether monthly accounts converting to annual before June 1 qualify for the legacy lock.',
    episodes: ['community-forum-digest.md#chunk-1'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_07',
    source_node_uuid: 'node_grace_lock',
    target_node_uuid: 'node_churn_risk',
    name: 'MITIGATES',
    fact_type: 'MITIGATES',
    fact: 'The 6-month legacy price lock cushions annual agencies through Q4 budget cycles, though monthly solo seats remain exposed.',
    episodes: ['atlas-pricing-memo-v2.md#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_08',
    source_node_uuid: 'node_harbor_cli',
    target_node_uuid: 'node_atlas_pro',
    name: 'COMPETES_WITH',
    fact_type: 'COMPETES_WITH',
    fact: 'HarborCLI is cited in 27 forum threads as a free local fallback for solo users willing to give up visual graphs and compliance exports.',
    episodes: ['community-forum-digest.md#chunk-3'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_09',
    source_node_uuid: 'node_maya_indie',
    target_node_uuid: 'node_harbor_cli',
    name: 'QUESTIONS',
    fact_type: 'QUESTIONS',
    fact: 'Maya Lin notes she is testing HarborCLI migration scripts in case Northwind declines to add a solo or OSS maintainer discount.',
    episodes: ['community-forum-digest.md#chunk-3'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_10',
    source_node_uuid: 'node_atlas_pro',
    target_node_uuid: 'node_churn_risk',
    name: 'AFFECTS',
    fact_type: 'AFFECTS',
    fact: 'Raising list pricing by $20/mo without an entry tier concentrates churn risk among monthly solo subscribers.',
    episodes: ['atlas-pricing-memo-v2.md#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_11',
    source_node_uuid: 'node_devon_agency',
    target_node_uuid: 'node_atlas_pro',
    name: 'QUESTIONS',
    fact_type: 'QUESTIONS',
    fact: 'Devon Brooks values local-sync seats for client workshops but needs predictable per-seat renewal math across 14 developers.',
    episodes: ['customer-advisory-notes.txt#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
  {
    uuid: 'edge_12',
    source_node_uuid: 'node_priya_sec',
    target_node_uuid: 'node_harbor_cli',
    name: 'OPPOSES',
    fact_type: 'OPPOSES',
    fact: 'Priya Nair ruled out HarborCLI during vendor review because it lacks immutable audit exports and role-based retention controls.',
    episodes: ['customer-advisory-notes.txt#chunk-2'],
    created_at: CREATED_AT,
    valid_at: CREATED_AT,
  },
]

const PROFILES = [
  {
    agent_id: 0,
    username: 'Maya Lin',
    name: 'maya_indie',
    entity_type: 'Stakeholder',
    profession: 'Independent Open-Source Maintainer',
    age: 31,
    gender: 'female',
    country: 'Canada',
    mbti: 'INTP',
    bio: 'Maintains three open-source CLI plugins on a monthly Pro plan; tracks solo-developer pricing transparency.',
    persona: 'Grounded in customer-advisory-notes.txt and community-forum-digest.md. Uses Atlas Pro for local documentation workflows, not enterprise compliance exports. Explicitly opposes a 69% monthly jump unless Northwind adds a solo tier or opens the legacy lock to monthly renewals.',
    interested_topics: ['Solo Pricing', 'Monthly Eligibility', 'HarborCLI Migration', 'Local Sync'],
  },
  {
    agent_id: 1,
    username: 'Devon Brooks',
    name: 'devon_agency',
    entity_type: 'Stakeholder',
    profession: 'Agency CTO (14 Seats)',
    age: 39,
    gender: 'male',
    country: 'United Kingdom',
    mbti: 'ENTJ',
    bio: 'Leads a 14-developer consultancy using annual Atlas Pro seats for client discovery and workshops.',
    persona: 'Grounded in customer-advisory-notes.txt. Neither supports nor opposes outright: welcomes bundled local-sync seats, wants clarity on post-November renewal pricing, and proposed a $39/seat annual bridge commitment.',
    interested_topics: ['Annual Bridge Tier', 'Seat Bundling', 'Q4 Renewal Budget'],
  },
  {
    agent_id: 2,
    username: 'Priya Nair',
    name: 'priya_sec',
    entity_type: 'Stakeholder',
    profession: 'Enterprise Security Lead',
    age: 42,
    gender: 'female',
    country: 'United States',
    mbti: 'ISTJ',
    bio: 'Oversees developer tool governance across 90 engineering seats with strict offline audit requirements.',
    persona: 'Grounded in customer-advisory-notes.txt. Supports the $49 bundle because rolling offline audit export into Pro simplifies procurement and eliminates an $18/seat compliance add-on.',
    interested_topics: ['Offline Audit Export', 'Procurement Consolidation', 'Local-First Compliance'],
  },
  {
    agent_id: 3,
    username: 'Tom Alvarez',
    name: 'tom_pm',
    entity_type: 'Stakeholder',
    profession: 'VP of Product, Northwind DevTools',
    age: 44,
    gender: 'male',
    country: 'United States',
    mbti: 'ENFJ',
    bio: 'Authored atlas-pricing-memo-v2.md; balances sustainable local-first R&D funding against community trust.',
    persona: 'Grounded in atlas-pricing-memo-v2.md. Defends the $49 Pro list price as necessary to fund local-sync infrastructure and audit tooling, while noting leadership has room to clarify monthly-to-annual conversion before June 1.',
    interested_topics: ['Packaging Strategy', 'Legacy Price Lock', 'Local-First Roadmap'],
  },
  {
    agent_id: 4,
    username: 'Hana Sato',
    name: 'hana_oss',
    entity_type: 'Stakeholder',
    profession: 'Community Forum Moderator',
    age: 29,
    gender: 'female',
    country: 'Japan',
    mbti: 'INFJ',
    bio: 'Moderates Northwind community forums and compiled the 94-thread digest after the leaked pricing FAQ.',
    persona: 'Grounded in community-forum-digest.md. Holds a neutral stance: avoids endorsing either the price hike or boycotts, focusing on factual FAQ gaps, eligibility dates, and keeping technical comparisons accurate.',
    interested_topics: ['FAQ Clarity', 'Community Trust', 'Migration Questions'],
  },
  {
    agent_id: 5,
    username: 'Omar Haddad',
    name: 'omar_finops',
    entity_type: 'Stakeholder',
    profession: 'SaaS FinOps Analyst',
    age: 36,
    gender: 'male',
    country: 'Germany',
    mbti: 'INTJ',
    bio: 'Advises 10–100 seat engineering orgs on software renewal benchmarks and packaging arbitrage.',
    persona: 'Grounded in community-forum-digest.md. Opposes forced bundling of compliance features into the default Pro SKU, noting finance teams treat sudden 69% list jumps as an automatic vendor re-bid trigger.',
    interested_topics: ['Renewal Benchmarks', 'Packaging Unbundling', 'Vendor Re-Bid Risk'],
  },
]

const SIMULATION_CONFIG = {
  simulation_id: DEMO_IDS.simulationId,
  project_id: DEMO_IDS.projectId,
  graph_id: DEMO_IDS.graphId,
  forecast_mode: 'general',
  forecast_horizon: '90 days post-June 1 rollout',
  ensemble_runs: 5,
  report_mode: 'product_risk',
  report_depth: 'standard',
  seed: 42,
  active_scenario_id: 'baseline',
  forecast_settings: {
    forecast_mode: 'general',
    forecast_horizon: '90 days post-June 1 rollout',
    ensemble_runs: 5,
    prediction_settings: {
      preset: 'standard_litigation_prediction',
    },
  },
  prediction_settings: {
    preset: 'standard_litigation_prediction',
    agent_count: 6,
    entity_types_include: ['Stakeholder'],
    participant_ids: [],
    profile_parallelism: 3,
    simulation_duration: 4,
    minutes_per_round: 60,
    active_agents_per_round: 6,
    ensemble_runs: 5,
    scenario_pack: 'baseline',
    memory_mode: 'practical',
    report_depth: 'standard',
    report_mode: 'product_risk',
    platform: 'parallel',
    seed: 42,
    activation_mode: 'stochastic',
  },
  participant_selection: {
    selected_entities: [
      { uuid: 'node_maya_indie', name: 'Maya Lin (Indie Maintainer)', entity_type: 'Stakeholder' },
      { uuid: 'node_devon_agency', name: 'Devon Brooks (Agency CTO)', entity_type: 'Stakeholder' },
      { uuid: 'node_priya_sec', name: 'Priya Nair (Enterprise Security Lead)', entity_type: 'Stakeholder' },
      { uuid: 'node_tom_pm', name: 'Tom Alvarez (Northwind Product VP)', entity_type: 'Stakeholder' },
      { uuid: 'node_hana_oss', name: 'Hana Sato (OSS Community Moderator)', entity_type: 'Stakeholder' },
      { uuid: 'node_omar_finops', name: 'Omar Haddad (SaaS FinOps Analyst)', entity_type: 'Stakeholder' },
    ],
    selected_by_type: { Stakeholder: 6 },
    warnings: [],
  },
  time_config: {
    total_simulation_hours: 4,
    minutes_per_round: 60,
    agents_per_hour_min: 3,
    agents_per_hour_max: 6,
    peak_hours: [10, 14, 16],
    peak_activity_multiplier: 1.4,
    work_hours: [9, 10, 11, 12, 13, 14, 15, 16, 17],
    work_activity_multiplier: 1.0,
    morning_hours: [7, 8],
    morning_activity_multiplier: 0.7,
    off_peak_hours: [22, 23, 0, 1, 2, 3, 4, 5],
    off_peak_activity_multiplier: 0.25,
  },
  agent_configs: [
    {
      agent_id: 0,
      entity_name: 'Maya Lin (Indie Maintainer)',
      entity_type: 'Stakeholder',
      stance: 'opposing',
      sentiment_bias: -0.65,
      activity_level: 0.85,
      posts_per_hour: 1.2,
      comments_per_hour: 2.0,
      active_hours: [9, 10, 11, 13, 14, 15, 16, 20, 21],
      response_delay_min: 10,
      response_delay_max: 40,
      influence_weight: 0.78,
    },
    {
      agent_id: 1,
      entity_name: 'Devon Brooks (Agency CTO)',
      entity_type: 'Stakeholder',
      stance: 'neutral',
      sentiment_bias: 0.0,
      activity_level: 0.72,
      posts_per_hour: 0.9,
      comments_per_hour: 1.5,
      active_hours: [8, 9, 10, 11, 14, 15, 16, 17],
      response_delay_min: 15,
      response_delay_max: 55,
      influence_weight: 0.74,
    },
    {
      agent_id: 2,
      entity_name: 'Priya Nair (Enterprise Security Lead)',
      entity_type: 'Stakeholder',
      stance: 'supportive',
      sentiment_bias: 0.55,
      activity_level: 0.68,
      posts_per_hour: 0.8,
      comments_per_hour: 1.3,
      active_hours: [9, 10, 11, 12, 13, 14, 15, 16],
      response_delay_min: 20,
      response_delay_max: 60,
      influence_weight: 0.82,
    },
    {
      agent_id: 3,
      entity_name: 'Tom Alvarez (Northwind Product VP)',
      entity_type: 'Stakeholder',
      stance: 'supportive',
      sentiment_bias: 0.7,
      activity_level: 0.8,
      posts_per_hour: 1.1,
      comments_per_hour: 1.8,
      active_hours: [8, 9, 10, 11, 13, 14, 15, 16, 17],
      response_delay_min: 10,
      response_delay_max: 35,
      influence_weight: 0.88,
    },
    {
      agent_id: 4,
      entity_name: 'Hana Sato (OSS Community Moderator)',
      entity_type: 'Stakeholder',
      stance: 'neutral',
      sentiment_bias: 0.0,
      activity_level: 0.76,
      posts_per_hour: 1.0,
      comments_per_hour: 2.2,
      active_hours: [7, 8, 9, 12, 13, 14, 18, 19, 20],
      response_delay_min: 8,
      response_delay_max: 30,
      influence_weight: 0.8,
    },
    {
      agent_id: 5,
      entity_name: 'Omar Haddad (SaaS FinOps Analyst)',
      entity_type: 'Stakeholder',
      stance: 'opposing',
      sentiment_bias: -0.5,
      activity_level: 0.74,
      posts_per_hour: 1.0,
      comments_per_hour: 1.6,
      active_hours: [9, 10, 11, 12, 14, 15, 16, 17],
      response_delay_min: 15,
      response_delay_max: 45,
      influence_weight: 0.76,
    },
  ],
  event_config: {
    narrative_direction:
      'Explore how solo maintainers, SMB agencies, enterprise security teams, and FinOps analysts react to the June 1 Atlas Pro $49/mo rollout and 6-month legacy lock.',
    hot_topics: [
      'Atlas Pro $49 List Price',
      '6-Month Legacy Price Lock',
      'Monthly vs. Annual Eligibility',
      'Offline Audit Export Bundle',
      'HarborCLI Migration Friction',
    ],
    initial_posts: [
      {
        poster_agent_id: 3,
        poster_type: 'Stakeholder',
        content:
          'Starting June 1, Atlas Pro moves to $49/mo and includes 500 local-sync seats plus offline audit exports. Existing annual subscribers keep $29/mo for 6 months under our legacy price lock.',
      },
      {
        poster_agent_id: 4,
        poster_type: 'Stakeholder',
        content:
          'Pinned FAQ megathread: we have logged 94 community threads on the leaked Atlas Pro draft. Share specific billing-eligibility questions here so Northwind can clarify before June 1.',
      },
    ],
  },
  twitter_config: { platform: 'twitter', recsys_type: 'twhin-bert', max_actions_per_round: 6 },
  reddit_config: { platform: 'reddit', recsys_type: 'reddit', max_actions_per_round: 6 },
}

const ACTIVITY_SUMMARY = {
  activation_mode: 'stochastic',
  activity_outcome: 'responses_recorded',
  autonomous_written_responses: 12,
  model_actions: 18,
  model_written_actions: 12,
  model_reactions: 6,
  model_noops: 2,
  model_failed_actions: 0,
  unique_posts: 14,
  initial_posts: 2,
  scheduled_posts: 0,
  scheduled_events: 0,
  logged_entries: 20,
  unknown_origin_actions: 0,
}

const SIMULATION_ACTIONS = [
  {
    id: 'act_01',
    trace_id: 1,
    round_num: 1,
    platform: 'twitter',
    origin: 'initial_post',
    agent_id: 3,
    agent_name: 'Tom Alvarez',
    action_type: 'CREATE_POST',
    timestamp: '2026-05-14T14:02:00.000Z',
    action_args: {
      content:
        'Starting June 1, Atlas Pro moves to $49/mo with 500 local-sync seats and offline audit exports built in. Existing annual accounts keep $29/mo for 6 months.',
    },
  },
  {
    id: 'act_02',
    trace_id: 2,
    round_num: 1,
    platform: 'reddit',
    origin: 'initial_post',
    agent_id: 4,
    agent_name: 'Hana Sato',
    action_type: 'CREATE_POST',
    timestamp: '2026-05-14T14:03:00.000Z',
    action_args: {
      content:
        'Megathread: June 1 Atlas Pro pricing change ($29 -> $49/mo). Please cite specific contract terms or eligibility edge cases rather than rumors.',
    },
  },
  {
    id: 'act_03',
    trace_id: 3,
    round_num: 1,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 0,
    agent_name: 'Maya Lin',
    action_type: 'QUOTE_POST',
    timestamp: '2026-05-14T14:09:00.000Z',
    action_args: {
      quote_content:
        'A 69% jump on monthly solo accounts with zero grace lock misses how indie maintainers actually budget. I do not need 500 sync seats or enterprise audit exports.',
      original_author_name: 'tom_pm',
      original_content:
        'Starting June 1, Atlas Pro moves to $49/mo with 500 local-sync seats and offline audit exports built in.',
    },
  },
  {
    id: 'act_04',
    trace_id: 4,
    round_num: 1,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 1,
    agent_name: 'Devon Brooks',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T14:14:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Our 14-seat agency is annual, so the 6-month lock buys time through Q4. What decides our renewal is whether Northwind offers a $39/seat 12-month bridge if we commit seat count upfront.',
    },
  },
  {
    id: 'act_05',
    trace_id: 5,
    round_num: 1,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 2,
    agent_name: 'Priya Nair',
    action_type: 'CREATE_POST',
    timestamp: '2026-05-14T14:21:00.000Z',
    action_args: {
      content:
        'From an enterprise security lens, rolling offline audit exports into Atlas Pro actually reduces our net seat spend compared to buying a separate $18/seat compliance SKU.',
    },
  },
  {
    id: 'act_06',
    trace_id: 6,
    round_num: 1,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 5,
    agent_name: 'Omar Haddad',
    action_type: 'UPVOTE_POST',
    timestamp: '2026-05-14T14:25:00.000Z',
    action_args: {
      post_content: 'Megathread: June 1 Atlas Pro pricing change ($29 -> $49/mo).',
    },
  },
  {
    id: 'act_07',
    trace_id: 7,
    round_num: 2,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 5,
    agent_name: 'Omar Haddad',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T14:32:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Unbundling matters here: when a vendor bundles enterprise compliance into the default Pro list price, every 10–25 seat finance review automatically flags a 69% headline hike for re-bid.',
    },
  },
  {
    id: 'act_08',
    trace_id: 8,
    round_num: 2,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 5,
    agent_name: 'Omar Haddad',
    action_type: 'REPOST',
    timestamp: '2026-05-14T14:35:00.000Z',
    action_args: {
      original_author_name: 'maya_indie',
      original_content:
        'A 69% jump on monthly solo accounts with zero grace lock misses how indie maintainers actually budget.',
    },
  },
  {
    id: 'act_09',
    trace_id: 9,
    round_num: 2,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 4,
    agent_name: 'Hana Sato',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T14:40:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Summary of the top two unanswered questions from 94 threads so far: (1) Can monthly subscribers convert to annual before June 1 to qualify for the 6-month lock? (2) Is an OSS maintainer license planned?',
    },
  },
  {
    id: 'act_10',
    trace_id: 10,
    round_num: 2,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 1,
    agent_name: 'Devon Brooks',
    action_type: 'LIKE_POST',
    timestamp: '2026-05-14T14:44:00.000Z',
    action_args: {
      post_author_name: 'priya_sec',
      post_content: 'From an enterprise security lens, rolling offline audit exports into Atlas Pro actually reduces our net seat spend...',
    },
  },
  {
    id: 'act_11',
    trace_id: 11,
    round_num: 2,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 3,
    agent_name: 'Tom Alvarez',
    action_type: 'CREATE_POST',
    timestamp: '2026-05-14T14:49:00.000Z',
    action_args: {
      content:
        'Good feedback from advisory calls and the forum megathread: we are reviewing whether monthly accounts that switch to annual before May 31 should receive the same 6-month legacy rate.',
    },
  },
  {
    id: 'act_12',
    trace_id: 12,
    round_num: 3,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 0,
    agent_name: 'Maya Lin',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T14:53:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Allowing pre-June 1 annual conversion helps, but I already tested HarborCLI migration scripts over the weekend. HarborCLI lacks visual graph diffs, yet free beats $588/year for solo side projects.',
    },
  },
  {
    id: 'act_13',
    trace_id: 13,
    round_num: 3,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 2,
    agent_name: 'Priya Nair',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T14:57:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'HarborCLI did not pass our internal vendor audit because it has no immutable audit bundle or retention sign-off. That said, keeping a leaner solo SKU makes sense so the community ecosystem stays healthy.',
    },
  },
  {
    id: 'act_14',
    trace_id: 14,
    round_num: 3,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 1,
    agent_name: 'Devon Brooks',
    action_type: 'QUOTE_POST',
    timestamp: '2026-05-14T15:00:00.000Z',
    action_args: {
      quote_content:
        'Clarity on pre-May 31 conversion plus a written $39/seat multi-seat bridge for 10+ annual seats would remove 90% of our renewal friction.',
      original_author_name: 'tom_pm',
      original_content:
        'Good feedback from advisory calls and the forum megathread: we are reviewing whether monthly accounts that switch to annual before May 31 should receive the same 6-month legacy rate.',
    },
  },
  {
    id: 'act_15',
    trace_id: 15,
    round_num: 3,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 4,
    agent_name: 'Hana Sato',
    action_type: 'UPVOTE_POST',
    timestamp: '2026-05-14T15:02:00.000Z',
    action_args: {
      post_content: 'HarborCLI did not pass our internal vendor audit because it has no immutable audit bundle...',
    },
  },
  {
    id: 'act_16',
    trace_id: 16,
    round_num: 3,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 0,
    agent_name: 'Maya Lin',
    action_type: 'LIKE_POST',
    timestamp: '2026-05-14T15:04:00.000Z',
    action_args: {
      post_author_name: 'devon_agency',
      post_content: 'Clarity on pre-May 31 conversion plus a written $39/seat multi-seat bridge...',
    },
  },
  {
    id: 'act_17',
    trace_id: 17,
    round_num: 4,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 5,
    agent_name: 'Omar Haddad',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T15:06:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Net FinOps takeaway: enterprise security teams will absorb $49 easily, agencies will negotiate around $39, and monthly solo accounts are the primary churn cliff unless Northwind decouples compliance add-ons.',
    },
  },
  {
    id: 'act_18',
    trace_id: 18,
    round_num: 4,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 3,
    agent_name: 'Tom Alvarez',
    action_type: 'CREATE_POST',
    timestamp: '2026-05-14T15:08:00.000Z',
    action_args: {
      content:
        'Publishing an updated FAQ tomorrow covering pre-June 1 monthly-to-annual conversion rules and documenting our solo/OSS maintainer evaluation timeline.',
    },
  },
  {
    id: 'act_19',
    trace_id: 19,
    round_num: 4,
    platform: 'reddit',
    origin: 'model_action',
    agent_id: 4,
    agent_name: 'Hana Sato',
    action_type: 'CREATE_COMMENT',
    timestamp: '2026-05-14T15:10:00.000Z',
    action_args: {
      post_id: 101,
      content:
        'Added Tom’s FAQ commitment to the megathread summary. Still pending: written confirmation of solo-tier pricing and post-November renewal caps.',
    },
  },
  {
    id: 'act_20',
    trace_id: 20,
    round_num: 4,
    platform: 'twitter',
    origin: 'model_action',
    agent_id: 2,
    agent_name: 'Priya Nair',
    action_type: 'LIKE_POST',
    timestamp: '2026-05-14T15:11:00.000Z',
    action_args: {
      post_author_name: 'tom_pm',
      post_content: 'Publishing an updated FAQ tomorrow covering pre-June 1 monthly-to-annual conversion rules...',
    },
  },
]

const EVIDENCE_SOURCES = [
  {
    evidence_id: 'ev_demo_memo_1',
    document_id: 'doc_atlas_memo_v2',
    case_version_id: 'ver_demo_atlas_v2',
    filename: 'atlas-pricing-memo-v2.md',
    episode_id: 'ep_memo_02',
    locator: { page: 2, page_end: 2, chunk_index: 2, offset_basis: 'stored_chunk' },
    window:
      'Effective June 1, Atlas Pro list pricing increases from $29/mo to $49/mo per seat, bundling 500 local-sync seats and offline audit exports. Existing annual subscribers receive an automatic 6-month legacy price lock at $29/mo through November 30; monthly plans are not included in the draft lock.',
    excerpt:
      'Effective June 1, Atlas Pro list pricing increases from $29/mo to $49/mo per seat... Existing annual subscribers receive an automatic 6-month legacy price lock at $29/mo through November 30; monthly plans are not included in the draft lock.',
    source_hash: '7e4c19a28d5b01f34c9120e7ab64f392c81054d1a90f2b318e4471c6b2d801fa',
    window_hash: '3a11f40b91c280e74591c6ab120f8a19c7e4210b3a8d9f012c6b4e8f7a19d204',
    window_start: 142,
    window_end: 429,
  },
  {
    evidence_id: 'ev_demo_cab_2',
    document_id: 'doc_customer_advisory',
    case_version_id: 'ver_demo_atlas_v2',
    filename: 'customer-advisory-notes.txt',
    episode_id: 'ep_cab_01',
    locator: { page: 1, page_end: 1, chunk_index: 1, offset_basis: 'stored_chunk' },
    window:
      'Advisory Call Summary (18 accounts): Solo maintainer Maya Lin stated a 69% monthly jump ($29 to $49) without a solo tier or monthly grace window would trigger immediate cancellation. Agency CTO Devon Brooks (14 annual seats) requested a $39/seat 12-month bridge tier. Enterprise security lead Priya Nair (90 seats) endorsed bundling offline audit export because it replaces an $18/seat compliance add-on.',
    excerpt:
      'Solo maintainer Maya Lin stated a 69% monthly jump ($29 to $49) without a solo tier or monthly grace window would trigger immediate cancellation. Agency CTO Devon Brooks (14 annual seats) requested a $39/seat 12-month bridge tier.',
    source_hash: 'a91f30c47e6b82d150c4e89a73b1d2049f86c31e2b4a79d018f5c2a6b3e19044',
    window_hash: '5b90e72a41d80c3194e7a2f108b6c39d4e21a8f0c7b5931d6e4a20f8b9c13d77',
    window_start: 0,
    window_end: 405,
  },
  {
    evidence_id: 'ev_demo_forum_3',
    document_id: 'doc_community_digest',
    case_version_id: 'ver_demo_atlas_v2',
    filename: 'community-forum-digest.md',
    episode_id: 'ep_forum_03',
    locator: { page: 3, page_end: 3, chunk_index: 3, offset_basis: 'stored_chunk' },
    window:
      'Forum Digest (94 threads curated by moderator Hana Sato): 27 threads referenced HarborCLI as a zero-cost local fallback for solo users, while acknowledging HarborCLI lacks visual graph inspection and offline audit exports. 31 threads asked whether monthly users converting to annual before June 1 qualify for the legacy lock.',
    excerpt:
      '27 threads referenced HarborCLI as a zero-cost local fallback for solo users, while acknowledging HarborCLI lacks visual graph inspection and offline audit exports. 31 threads asked whether monthly users converting to annual before June 1 qualify for the legacy lock.',
    source_hash: 'c48b21f09a3e76d518b4a90c2e71f845d03a6b9e12c8f470a5b2d9e1c3f60812',
    window_hash: '8d20c41e97b3a6501f8c4e29a70b5d13e9f2c6a4b8017d3e5f9a2c4b6e801234',
    window_start: 64,
    window_end: 382,
  },
]

const EVIDENCE_SECTION_1_ORIGINAL =
  'Across the source documents and simulated rounds, monthly solo subscribers express the sharpest resistance to the June 1 move from $29/mo to $49/mo. Because the draft 6-month legacy price lock applies only to existing annual accounts, monthly solo maintainers absorb a 69% list increase immediately while deriving minimal utility from 500 local-sync seats or offline audit exports.\n\nCommunity threads show 27 mentions of HarborCLI as a fallback for solo workflows despite its lack of visual graphs and compliance exports, and 31 threads asking whether pre-June 1 monthly-to-annual conversions qualify for the legacy rate.'

const EVIDENCE_SECTION_1_PROPOSED =
  'Source documents indicate that monthly solo subscribers face the sharpest immediate exposure under the June 1 pricing proposal. Per `atlas-pricing-memo-v2.md` (p. 2), Atlas Pro rises from $29/mo to $49/mo with a 6-month legacy price lock limited in the draft to existing annual subscribers, leaving monthly accounts unshielded.\n\nIn `customer-advisory-notes.txt` (p. 1), solo maintainer Maya Lin stated that a 69% monthly increase without a solo tier or grace window would trigger immediate cancellation. In `community-forum-digest.md` (p. 3), moderator Hana Sato cataloged 94 threads in which 27 referenced HarborCLI as a zero-cost fallback (noting it lacks visual graph inspection and offline audit exports) and 31 asked whether converting from monthly to annual before June 1 grants legacy-lock eligibility.'

const EVIDENCE_SUMMARY_ORIGINAL =
  'Source-grounded review of Project Atlas ($29/mo -> $49/mo on June 1) with zero invented forecast percentages. Monthly solo subscribers face the steepest churn friction due to the annual-only legacy lock, while enterprise security buyers view bundled offline audit exports favorably.'

const EVIDENCE_SUMMARY_SELECTION =
  'Monthly solo subscribers face the steepest churn friction due to the annual-only legacy lock'

const EVIDENCE_SUMMARY_PROPOSED =
  'Source-grounded review of Project Atlas ($29/mo -> $49/mo on June 1) with zero invented forecast percentages. Per the pricing memo and advisory notes, monthly solo subscribers face the sharpest immediate cancellation risk because the draft 6-month lock excludes monthly plans, while enterprise security buyers view bundled offline audit exports favorably.'

const EVIDENCE_SECTION_2 =
  'Reactions diverge sharply between SMB agencies and enterprise security teams:\n\n- **Enterprise security endorsement:** In `customer-advisory-notes.txt` (p. 1), Priya Nair (90 seats) supported the $49 tier because bundling offline audit exports eliminates an existing $18/seat compliance add-on, making the package net neutral or favorable for regulated deployments.\n- **Agency seat negotiation:** Devon Brooks (14 annual seats) stayed neutral on the headline price, noting the 6-month lock protects Q4 budgets while requesting a $39/seat 12-month bridge tier for agencies committing seat minimums.\n- **FinOps bundling warning:** In simulated rounds, Omar Haddad echoed forum concerns that folding compliance tooling into the default Pro SKU triggers automatic procurement re-bids for 10–25 seat teams.'

const EVIDENCE_SECTION_3 =
  'The simulation and source corpus surface three concrete mitigation levers and two open evidence gaps:\n\n1. **Clarify pre-June 1 conversion rules:** Publishing written eligibility for monthly accounts upgrading to annual before May 31 directly addresses the 31 forum threads logged in `community-forum-digest.md`.\n2. **Evaluate a lean solo / OSS tier:** Separating compliance exports from a single-seat tier reduces HarborCLI migration pressure among maintainers who do not use team sync.\n3. **Structured agency bridge:** Testing a $39/seat annual commitment bracket directly addresses 10–25 seat renewal pushback.\n\n**Evidence gaps (not in uploaded sources):** Exact monthly-vs-annual revenue split, historical price elasticity from prior Northwind updates, and actual HarborCLI migration completion rates remain absent from the corpus.'

export function buildEvidenceReportLogs(reportId, outline, sectionsContent) {
  const base = Date.parse('2026-05-14T15:11:00.000Z')
  const iso = offsetSec => new Date(base + offsetSec * 1000).toISOString()
  return [
    {
      action: 'report_start',
      timestamp: iso(0),
      elapsed_seconds: 0.2,
      details: {
        simulation_id: DEMO_IDS.simulationId,
        simulation_requirement: SIMULATION_REQUIREMENT,
      },
    },
    {
      action: 'planning_start',
      timestamp: iso(2),
      elapsed_seconds: 2.1,
      details: { message: 'Structuring source-grounded analysis sections from graph entities and simulation logs...' },
    },
    {
      action: 'planning_complete',
      timestamp: iso(5),
      elapsed_seconds: 5.0,
      details: {
        message: 'Planned 3 source-grounded sections (evidence-only mode: probability forecasts disabled).',
        outline,
      },
    },
    {
      action: 'section_start',
      section_index: 1,
      section_title: outline.sections[0].title,
      timestamp: iso(6),
      elapsed_seconds: 6.0,
      details: {},
    },
    {
      action: 'tool_call',
      section_index: 1,
      timestamp: iso(8),
      elapsed_seconds: 8.2,
      details: {
        tool_name: 'quick_search',
        parameters: { query: 'Atlas Pro $49 monthly legacy price lock HarborCLI', limit: 6 },
      },
    },
    {
      action: 'tool_result',
      section_index: 1,
      timestamp: iso(10),
      elapsed_seconds: 10.4,
      details: {
        tool_name: 'quick_search',
        result_length: 612,
        result:
          'Search Query: Atlas Pro $49 monthly legacy price lock HarborCLI\nFound 3 related facts.\n### Related Facts:\n1. Atlas Pro moves from $29/mo to $49/mo on June 1; 6-month legacy lock applies to existing annual subscribers (atlas-pricing-memo-v2.md p.2).\n2. Maya Lin stated a 69% monthly jump without a solo tier would trigger cancellation (customer-advisory-notes.txt p.1).\n3. 27 forum threads cited HarborCLI as a zero-cost fallback lacking audit exports (community-forum-digest.md p.3).\n### Related Edges:\n- Maya Lin (Indie Maintainer) --[OPPOSES]--> Atlas Pro $49 Tier\n- HarborCLI (Open-Source Alternative) --[COMPETES_WITH]--> Atlas Pro $49 Tier',
      },
    },
    {
      action: 'section_complete',
      section_index: 1,
      section_title: outline.sections[0].title,
      timestamp: iso(14),
      elapsed_seconds: 14.1,
      details: { content: `## ${outline.sections[0].title}\n\n${sectionsContent[0]}` },
    },
    {
      action: 'section_start',
      section_index: 2,
      section_title: outline.sections[1].title,
      timestamp: iso(15),
      elapsed_seconds: 15.0,
      details: {},
    },
    {
      action: 'tool_call',
      section_index: 2,
      timestamp: iso(17),
      elapsed_seconds: 17.3,
      details: {
        tool_name: 'insight_forge',
        parameters: { query: 'enterprise offline audit export vs agency bridge tier' },
      },
    },
    {
      action: 'tool_result',
      section_index: 2,
      timestamp: iso(20),
      elapsed_seconds: 20.1,
      details: {
        tool_name: 'insight_forge',
        result_length: 720,
        result:
          'Analysis Query: enterprise offline audit export vs agency bridge tier\nPrediction Scenario: Project Atlas June 1 pricing launch\nRelated Prediction Facts: 3\nInvolved Entities: 3\nRelationship Chains: 2\n### Analysis Sub-Questions\n1. Why does enterprise security back the $49 bundle?\n2. What concession shifts 10–25 seat agencies toward renewal?\n### Key Facts\n1. Priya Nair (90 seats) replaces an $18/seat compliance add-on with bundled offline audit export.\n2. Devon Brooks (14 annual seats) requested a $39/seat 12-month bridge tier.\n3. Omar Haddad flagged automatic procurement re-bids on 69% list jumps.\n### Core Entities\n- **Priya Nair (Enterprise Security Lead)** (Stakeholder)\n  Summary: Supports $49 bundle for offline audit exports.\n  Related Facts: 2\n- **Devon Brooks (Agency CTO)** (Stakeholder)\n  Summary: Neutral; seeks $39 annual bridge rate.\n  Related Facts: 2\n### Relationship Chains\n- Priya Nair (Enterprise Security Lead) --[SUPPORTS]--> Atlas Pro $49 Tier\n- Devon Brooks (Agency CTO) --[QUESTIONS]--> 6-Month Legacy Price Lock',
      },
    },
    {
      action: 'section_complete',
      section_index: 2,
      section_title: outline.sections[1].title,
      timestamp: iso(24),
      elapsed_seconds: 24.4,
      details: { content: `## ${outline.sections[1].title}\n\n${sectionsContent[1]}` },
    },
    {
      action: 'section_start',
      section_index: 3,
      section_title: outline.sections[2].title,
      timestamp: iso(25),
      elapsed_seconds: 25.0,
      details: {},
    },
    {
      action: 'section_complete',
      section_index: 3,
      section_title: outline.sections[2].title,
      timestamp: iso(31),
      elapsed_seconds: 31.2,
      details: { content: `## ${outline.sections[2].title}\n\n${sectionsContent[2]}` },
    },
    {
      action: 'report_complete',
      timestamp: iso(33),
      elapsed_seconds: 33.0,
      details: { report_id: reportId },
    },
  ]
}

export function createInitialDemoState() {
  const evidenceOutline = {
    title: 'Project Atlas Pro Pricing Change: Source-Grounded Reaction Analysis',
    summary: EVIDENCE_SUMMARY_ORIGINAL,
    summary_claim_checks: [
      {
        claim_id: 'sum_c1',
        claim_text: 'Atlas Pro list price increases from $29/mo to $49/mo on June 1 with a 6-month legacy lock for existing annual subscribers.',
        outcome: 'supported',
        sources: [
          {
            ...EVIDENCE_SOURCES[0],
            judgment: { choice: 'supported' },
            precheck: 'exact_numeric_match',
          },
        ],
      },
      {
        claim_id: 'sum_c2',
        claim_text: 'Monthly solo maintainers face immediate cancellation risk because monthly plans are excluded from the draft legacy lock.',
        outcome: 'supported',
        sources: [
          {
            ...EVIDENCE_SOURCES[1],
            judgment: { choice: 'supported' },
            precheck: 'attributed_stakeholder_quote',
          },
        ],
      },
    ],
    sections: [
      {
        title: 'Pricing Sensitivity and Solo-Developer Pushback',
        content: EVIDENCE_SECTION_1_ORIGINAL,
        evidence_cards: [EVIDENCE_SOURCES[0], EVIDENCE_SOURCES[1], EVIDENCE_SOURCES[2]],
        claim_ledger: [
          {
            claim_id: 'claim_s1_01',
            kind: 'source_fact',
            text: 'Atlas Pro list pricing rises from $29/mo to $49/mo on June 1, with a 6-month legacy lock limited in the draft to existing annual accounts.',
            citation_ids: ['ev_demo_memo_1'],
            checks: [
              {
                claim_id: 'claim_s1_01',
                claim_text: 'Atlas Pro rises from $29/mo to $49/mo on June 1; draft 6-month lock covers annual accounts only.',
                outcome: 'supported',
                sources: [{ ...EVIDENCE_SOURCES[0], judgment: { choice: 'supported' } }],
              },
            ],
          },
          {
            claim_id: 'claim_s1_02',
            kind: 'attributed_allegation',
            attribution: 'Maya Lin (customer-advisory-notes.txt)',
            text: 'Solo maintainer Maya Lin stated a 69% monthly increase without a solo tier or grace lock would trigger immediate cancellation.',
            citation_ids: ['ev_demo_cab_2'],
            checks: [
              {
                claim_id: 'claim_s1_02',
                claim_text: 'Maya Lin stated a 69% monthly jump would trigger immediate cancellation.',
                outcome: 'supported',
                sources: [{ ...EVIDENCE_SOURCES[1], judgment: { choice: 'supported' } }],
              },
            ],
          },
          {
            claim_id: 'claim_s1_03',
            kind: 'source_fact',
            text: '27 of 94 forum threads cited HarborCLI as a zero-cost fallback while 31 threads asked about pre-June 1 monthly-to-annual eligibility.',
            citation_ids: ['ev_demo_forum_3'],
            checks: [
              {
                claim_id: 'claim_s1_03',
                claim_text: '27 threads referenced HarborCLI; 31 asked about pre-June 1 annual conversion.',
                outcome: 'supported',
                sources: [{ ...EVIDENCE_SOURCES[2], judgment: { choice: 'supported' } }],
              },
            ],
          },
        ],
        claim_checks: [
          {
            claim_id: 'chk_s1_1',
            claim_text: 'Draft 6-month legacy lock applies only to existing annual accounts, leaving monthly solo plans exposed to a 69% list jump.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[0], judgment: { choice: 'supported' } }],
          },
          {
            claim_id: 'chk_s1_2',
            claim_text: '27 forum threads cited HarborCLI as a zero-cost fallback despite missing visual graphs and offline audit exports.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[2], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        title: 'Enterprise Security Value vs. Agency Seat Economics',
        content: EVIDENCE_SECTION_2,
        evidence_cards: [EVIDENCE_SOURCES[1]],
        claim_checks: [
          {
            claim_id: 'chk_s2_1',
            claim_text: 'Enterprise security lead Priya Nair (90 seats) endorsed bundled offline audit exports as replacing an $18/seat compliance add-on.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[1], judgment: { choice: 'supported' } }],
          },
          {
            claim_id: 'chk_s2_2',
            claim_text: 'Agency CTO Devon Brooks (14 seats) asked for a $39/seat 12-month bridge tier.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[1], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        title: 'Mitigation Options, Unanswered Questions, and Evidence Gaps',
        content: EVIDENCE_SECTION_3,
        evidence_cards: [EVIDENCE_SOURCES[0], EVIDENCE_SOURCES[2]],
        claim_checks: [
          {
            claim_id: 'chk_s3_1',
            claim_text: 'Exact monthly-vs-annual revenue split and historical churn elasticity are absent from the uploaded corpus.',
            outcome: 'insufficient',
            reason: 'Confirmed evidence gap: financial breakdown was not uploaded.',
            sources: [],
          },
        ],
      },
    ],
  }

  const forecastOutline = {
    title: 'Project Atlas Pro Pricing Change: 5-Seed Scenario Forecast',
    summary:
      'Calibrated 5-seed scenario forecast for the June 1 Atlas Pro $49/mo rollout. Adding the 6-month legacy lock shifts the modal outcome from high indie churn toward a controlled rollout paired with a solo/annual bridge concession (52.0% ± 6%), though monthly revenue split data remains missing.',
    sections: [
      {
        title: 'Modal Outcome: Controlled Rollout with Bridge Concession (52%)',
        content:
          'Across 5 seeded simulation runs (92 non-noop actions), leadership messaging consistently converged on clarifying pre-May 31 monthly-to-annual conversion and scoping a narrower bridge tier rather than rolling back the $49 enterprise-ready Pro SKU entirely.\n\nEnterprise security adoption holds steady in all 5 seeds because bundled offline audit exports offset a legacy $18/seat add-on, while agency seats negotiate around a $39/seat annual commitment.',
        evidence_cards: [EVIDENCE_SOURCES[0], EVIDENCE_SOURCES[1]],
        claim_checks: [
          {
            claim_id: 'f_chk_1',
            claim_text: 'Enterprise compliance consolidation offsets the $20/mo list increase for regulated 90-seat deployments.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[1], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        title: 'Downside Branch: Unmodified Launch & Solo Renewal Churn (31%)',
        content:
          'In 2 of 5 runs where monthly-to-annual eligibility remained unresolved past week one, solo maintainer pushback accelerated HarborCLI migration threads and drew FinOps commentary highlighting forced compliance bundling.\n\nThis branch concentrates risk in monthly solo and 2–5 seat accounts while leaving enterprise retention largely intact.',
        evidence_cards: [EVIDENCE_SOURCES[2]],
        claim_checks: [
          {
            claim_id: 'f_chk_2',
            claim_text: '27 forum threads already discuss HarborCLI as a solo fallback despite lacking visual graphs and audit exports.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[2], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        title: 'Key Uncertainties & What Would Shift This Forecast',
        content:
          '- **Fastest positive lever (+14–18% toward controlled rollout):** Publishing pre-May 31 monthly-to-annual eligibility and a written solo maintainer discount before June 1.\n- **Primary blind spot:** The uploaded sources do not disclose what share of Atlas Pro ARR comes from monthly solo seats versus annual team contracts.',
        evidence_cards: [EVIDENCE_SOURCES[0]],
        claim_checks: [],
      },
    ],
  }

  const evidenceReport = {
    report_id: DEMO_IDS.evidenceReportId,
    simulation_id: DEMO_IDS.simulationId,
    graph_id: DEMO_IDS.graphId,
    status: 'needs_review',
    report_mode: 'product_risk',
    evidence_only: true,
    created_at: UPDATED_AT,
    outline: evidenceOutline,
    quality_score: {
      score: 91,
      deductions: [
        { message: 'Human sign-off required before external distribution (fictional demo scenario).' },
      ],
    },
    timing: { total_seconds: 33, active_phases: [] },
    forecast: {
      status: 'unavailable',
      limitations:
        'Evidence-only mode enabled: quantitative outcome probabilities were intentionally omitted so you can audit source-linked claims without invented percentages. Switch to "4b Forecast Mode" in the demo bar to compare the 5-seed probability view.',
    },
    source_grounding: {
      simulation_activity: { summary: { ...ACTIVITY_SUMMARY } },
    },
    current_review: {
      requires_review: true,
      saved_status: 'needs_review',
      issues: [
        {
          message: 'Saved evidence proposal ready for section 1 review',
          claim_text: 'Open "Saved proposals for this section" below to inspect the before/after diff, clickable source excerpts, and human claim review form.',
          origin: 'demo_guidance',
          evidence: [
            { reference: 'atlas-pricing-memo-v2.md p.2', agent_name: 'Tom Alvarez', round_num: 1, origin: 'source_document' },
            { reference: 'customer-advisory-notes.txt p.1', agent_name: 'Maya Lin', round_num: 1, origin: 'source_document' },
          ],
        },
      ],
      coverage: { matched_assertions: 8 },
      limitations: [
        'Static offline demo with fictional Project Atlas documents; zero live LLM or Neo4j calls.',
        'Model checks highlight source alignment and do not certify factual completeness.',
      ],
    },
    revision: {
      immutable: false,
      summary_sources: [],
    },
  }

  const forecastReport = {
    report_id: DEMO_IDS.forecastReportId,
    simulation_id: DEMO_IDS.simulationId,
    graph_id: DEMO_IDS.graphId,
    status: 'needs_review',
    report_mode: 'product_risk',
    evidence_only: false,
    created_at: UPDATED_AT,
    outline: forecastOutline,
    quality_score: {
      score: 88,
      deductions: [
        { message: 'Simulated ensemble probabilities require empirical ARR split before pricing sign-off.' },
      ],
    },
    timing: { total_seconds: 41, active_phases: [] },
    forecast: {
      status: 'available',
      forecast_mode: 'product_risk',
      confidence: 'moderate',
      ensemble: {
        runs: 5,
        completed_runs: 5,
        mean_net: -0.18,
        std_net: 0.09,
        total_actions: 92,
      },
      probabilities: [
        {
          outcome: 'Controlled rollout with solo/annual bridge concession',
          probability: 0.52,
          probability_std: 0.06,
          rationale:
            'Enterprise security seats endorse the audit bundle while product leadership signals openness to pre-June 1 annual conversion rules.',
        },
        {
          outcome: 'Unmodified $49 launch with 12–18% indie renewal churn',
          probability: 0.31,
          probability_std: 0.05,
          rationale:
            'Monthly solo accounts lack price-lock protection and 27 community threads already evaluate HarborCLI fallback scripts.',
        },
        {
          outcome: 'Launch delayed past Q3 for packaging overhaul',
          probability: 0.17,
          probability_std: 0.04,
          rationale:
            'FinOps re-bid pressure among 10–25 seat agencies could force unbundling if bridge negotiations stall.',
        },
      ],
      simulation_signal: {
        total_actions: 18,
        active_agents: 6,
        agents_supporting: 2,
        agents_opposing: 2,
      },
      assumptions: [
        'Existing annual accounts automatically receive the 6-month $29/mo lock through November 30.',
        'HarborCLI does not ship visual graph inspection or offline audit exports before Q4.',
      ],
      sensitivity: [
        { factor: 'Monthly-to-annual conversion window before May 31', effect: '+14% probability on controlled rollout' },
        { factor: 'Unannounced enterprise seat expansion delays', effect: '+9% probability on unmodified churn branch' },
      ],
      evidence_references: [
        { fact: 'Atlas Pro moves from $29/mo to $49/mo on June 1 with 6-month annual lock', source: 'atlas-pricing-memo-v2.md p.2' },
        { fact: 'Enterprise security lead replaces $18/seat add-on; agency CTO asks for $39 bridge', source: 'customer-advisory-notes.txt p.1' },
        { fact: '27 of 94 forum threads cite HarborCLI; 31 ask about monthly-to-annual eligibility', source: 'community-forum-digest.md p.3' },
      ],
      missing_information: [
        'Share of Pro ARR currently on monthly solo vs. annual multi-seat contracts',
        'Historical churn elasticity from Northwind’s prior tier updates',
      ],
      limitations:
        'Scenario probabilities reflect a 5-seed simulated multi-agent ensemble grounded in fictional demo documents, not an empirical customer survey.',
    },
    source_grounding: {
      simulation_activity: { summary: { ...ACTIVITY_SUMMARY } },
    },
    current_review: {
      requires_review: true,
      saved_status: 'needs_review',
      issues: [],
      coverage: { matched_assertions: 5 },
      limitations: [
        'Static offline demo with fictional Project Atlas documents; zero live LLM calls.',
        'Probabilities summarize simulated stakeholder runs and must not be treated as verified market forecasts.',
      ],
    },
    revision: {
      immutable: false,
      summary_sources: [],
    },
  }

  const initialProposal = {
    proposal_id: DEMO_IDS.proposalId,
    report_id: DEMO_IDS.evidenceReportId,
    section_index: 1,
    created_at: UPDATED_AT,
    state: 'ready',
    phase: 'review',
    proposal_digest: 'sha256:demo-atlas-prop-s1-v1',
    summary_selection: EVIDENCE_SUMMARY_SELECTION,
    summary_unchanged: false,
    before: {
      section: EVIDENCE_SECTION_1_ORIGINAL,
      summary: EVIDENCE_SUMMARY_ORIGINAL,
      summary_scope_contract: { unmapped_summary_requires_review: false },
    },
    after: {
      section: EVIDENCE_SECTION_1_PROPOSED,
      summary: EVIDENCE_SUMMARY_PROPOSED,
    },
    summary_assessment: {
      outcome: 'consistent',
      detail:
        'The revised summary passage aligns with the annual-only scope in atlas-pricing-memo-v2.md (p. 2) and attributes cancellation risk to customer-advisory-notes.txt (p. 1).',
      evidence_ids: ['ev_demo_memo_1', 'ev_demo_cab_2'],
    },
    findings: [],
    limitations: [
      'Static demo proposal: all claims and excerpts come from the preloaded fictional Project Atlas bundle.',
      'Saving a revision creates an immutable in-browser copy for this session; reloading the page resets demo state.',
    ],
    ledger: [
      {
        claim_id: 'prop_c1',
        kind: 'source_fact',
        text: 'Atlas Pro rises from $29/mo to $49/mo on June 1 with a 6-month legacy lock limited in the draft to existing annual subscribers.',
        citation_ids: ['ev_demo_memo_1'],
        checks: [
          {
            claim_id: 'prop_c1',
            claim_text: 'Draft lock is 6 months at $29/mo for existing annual subscribers; monthly plans excluded.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[0], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        claim_id: 'prop_c2',
        kind: 'attributed_allegation',
        attribution: 'Maya Lin (Solo Maintainer)',
        text: 'Maya Lin stated that a 69% monthly increase without a solo tier or grace window would trigger immediate cancellation.',
        citation_ids: ['ev_demo_cab_2'],
        checks: [
          {
            claim_id: 'prop_c2',
            claim_text: 'Maya Lin stated a 69% monthly jump without a solo tier or grace window triggers cancellation.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[1], judgment: { choice: 'supported' } }],
          },
        ],
      },
      {
        claim_id: 'prop_c3',
        kind: 'source_fact',
        text: 'Moderator Hana Sato cataloged 94 threads in which 27 referenced HarborCLI as a fallback and 31 asked about pre-June 1 annual conversion eligibility.',
        citation_ids: ['ev_demo_forum_3'],
        checks: [
          {
            claim_id: 'prop_c3',
            claim_text: '27 of 94 forum threads referenced HarborCLI; 31 asked about pre-June 1 monthly-to-annual conversion.',
            outcome: 'supported',
            sources: [{ ...EVIDENCE_SOURCES[2], judgment: { choice: 'supported' } }],
          },
        ],
      },
    ],
    sources: EVIDENCE_SOURCES.map(src => ({ ...src })),
    source_completeness: {
      complete: true,
      inventory_available: true,
      corpus_limited: false,
      rejected_sources: [],
      documents: [
        {
          document_id: 'doc_atlas_memo_v2',
          filename: 'atlas-pricing-memo-v2.md',
          admitted_chunks: 2,
          expected_chunks: 2,
          complete: true,
          inventory_verified: true,
          chunks: [],
        },
        {
          document_id: 'doc_customer_advisory',
          filename: 'customer-advisory-notes.txt',
          admitted_chunks: 2,
          expected_chunks: 2,
          complete: true,
          inventory_verified: true,
          chunks: [],
        },
        {
          document_id: 'doc_community_digest',
          filename: 'community-forum-digest.md',
          admitted_chunks: 3,
          expected_chunks: 3,
          complete: true,
          inventory_verified: true,
          chunks: [],
        },
      ],
    },
  }

  const blankReviewForm = {
    reviewer_id: '',
    reviewer_kind: 'human',
    review_seconds: null,
    claims: initialProposal.ledger.map(c => ({
      claim_id: c.claim_id,
      support: null,
      attribution_correct: null,
      citation_support_correct: null,
      rationale: '',
    })),
    reference_facts: null,
    omitted_reference_fact_ids: null,
    conflicts_handled: null,
    notes: '',
  }

  const initialHumanReview = {
    version: 1,
    form: {
      reviewer_id: 'Alex Rivera (Sample Reviewer)',
      reviewer_kind: 'expert_human',
      reviewed_at: UPDATED_AT,
      review_seconds: 142.5,
      claims: [
        {
          claim_id: 'prop_c1',
          support: 'supported',
          attribution_correct: true,
          citation_support_correct: true,
          rationale: 'Verified directly against atlas-pricing-memo-v2.md page 2: $29 -> $49 on June 1 and annual-only 6-month lock.',
        },
        {
          claim_id: 'prop_c2',
          support: 'supported',
          attribution_correct: true,
          citation_support_correct: true,
          rationale: 'Properly attributed to Maya Lin in customer-advisory-notes.txt page 1 rather than stated as universal churn.',
        },
        {
          claim_id: 'prop_c3',
          support: 'supported',
          attribution_correct: true,
          citation_support_correct: true,
          rationale: 'Exact counts (27/94 HarborCLI, 31/94 eligibility) match community-forum-digest.md page 3.',
        },
      ],
      reference_facts: [
        { fact_id: 'fact_demo_1', text: 'Monthly-vs-annual ARR share is absent from uploaded documents.' },
      ],
      omitted_reference_fact_ids: [],
      conflicts_handled: true,
      notes: 'Section 1 is tight and source-backed. Recommend adding ARR split before finalizing pricing.',
    },
  }

  const caseVersions = [
    {
      version_id: 'ver_demo_atlas_v1',
      version_number: 1,
      status: 'reported',
      created_at: '2026-05-10T11:30:00.000Z',
      project_id: DEMO_IDS.projectId,
      report_ids: [DEMO_IDS.forecastReportId],
      documents: [{ filename: 'atlas-pricing-memo-v1-no-lock.md' }, { filename: 'community-forum-digest.md' }],
      prediction_snapshots: [
        {
          confidence: 'low',
          'Controlled rollout with bridge concession': 0.28,
          'Unmodified $49 launch with indie churn': 0.54,
          'Launch delayed past Q3': 0.18,
          _meta: {
            probabilities: [
              { outcome: 'Unmodified $49 launch with indie churn', probability: 0.54 },
              { outcome: 'Controlled rollout with bridge concession', probability: 0.28 },
              { outcome: 'Launch delayed past Q3', probability: 0.18 },
            ],
          },
        },
      ],
    },
    {
      version_id: 'ver_demo_atlas_v2',
      version_number: 2,
      status: 'reported',
      created_at: UPDATED_AT,
      project_id: DEMO_IDS.projectId,
      report_ids: [DEMO_IDS.evidenceReportId, DEMO_IDS.forecastReportId],
      documents: SOURCE_FILES.map(f => ({ filename: f.filename })),
      prediction_snapshots: [
        {
          confidence: 'moderate',
          'Controlled rollout with bridge concession': 0.52,
          'Unmodified $49 launch with indie churn': 0.31,
          'Launch delayed past Q3': 0.17,
          _meta: {
            probabilities: [
              { outcome: 'Controlled rollout with bridge concession', probability: 0.52 },
              { outcome: 'Unmodified $49 launch with indie churn', probability: 0.31 },
              { outcome: 'Launch delayed past Q3', probability: 0.17 },
            ],
          },
        },
      ],
    },
  ]

  return {
    project: {
      project_id: DEMO_IDS.projectId,
      name: 'Project Atlas — Pro Tier Pricing Change (Fictional Demo)',
      status: 'graph_completed',
      graph_id: DEMO_IDS.graphId,
      case_id: DEMO_IDS.caseId,
      simulation_requirement: SIMULATION_REQUIREMENT,
      files: SOURCE_FILES,
      ontology: ONTOLOGY,
      graph_build_settings: {
        build_preset: 'deep_evidence',
        chunk_size: 4500,
        chunk_overlap: 100,
        batch_size: 8,
        llm_concurrency: 2,
        incremental: true,
      },
      created_at: CREATED_AT,
      updated_at: UPDATED_AT,
    },
    graph: {
      graph_id: DEMO_IDS.graphId,
      node_count: GRAPH_NODES.length,
      edge_count: GRAPH_EDGES.length,
      nodes: GRAPH_NODES,
      edges: GRAPH_EDGES,
    },
    simulation: {
      simulation_id: DEMO_IDS.simulationId,
      project_id: DEMO_IDS.projectId,
      graph_id: DEMO_IDS.graphId,
      status: 'completed',
      forecast_mode: 'general',
      forecast_horizon: '90 days post-June 1 rollout',
      participant_selection: SIMULATION_CONFIG.participant_selection,
      prediction_settings: SIMULATION_CONFIG.prediction_settings,
      created_at: CREATED_AT,
      updated_at: UPDATED_AT,
    },
    simulationConfig: SIMULATION_CONFIG,
    profiles: PROFILES,
    runStatus: {
      simulation_id: DEMO_IDS.simulationId,
      runner_status: 'completed',
      total_rounds: 4,
      twitter_current_round: 4,
      reddit_current_round: 4,
      twitter_simulated_hours: 4.0,
      reddit_simulated_hours: 4.0,
      twitter_actions_count: 10,
      reddit_actions_count: 10,
      twitter_completed: true,
      reddit_completed: true,
      twitter_running: false,
      reddit_running: false,
      timing: { run: { total_seconds: 148 } },
      activity_summary: { ...ACTIVITY_SUMMARY },
      platform_activity: {
        twitter: { model_actions: 9 },
        reddit: { model_actions: 9 },
      },
    },
    actions: SIMULATION_ACTIONS,
    diagnostics: {
      simulation_id: DEMO_IDS.simulationId,
      summary: {
        actions_count: 20,
        model_actions: 18,
        unique_agents: 6,
        rounds_completed: 4,
      },
      topics: {
        'Monthly Solo Price Jump': { actions_count: 7, agents: ['Maya Lin', 'Omar Haddad', 'Tom Alvarez', 'Hana Sato'] },
        '6-Month Legacy Price Lock': { actions_count: 6, agents: ['Devon Brooks', 'Tom Alvarez', 'Hana Sato', 'Maya Lin'] },
        'Offline Audit Export Bundle': { actions_count: 4, agents: ['Priya Nair', 'Devon Brooks', 'Omar Haddad'] },
        'HarborCLI Fallback': { actions_count: 3, agents: ['Maya Lin', 'Priya Nair'] },
      },
      off_track_agents: [],
      quality_report: {
        recommended_next_run: 'none',
        summary: 'All 6 graph-grounded stakeholders stayed in role with zero stance drift or tool-result leakage.',
      },
    },
    reports: {
      [DEMO_IDS.evidenceReportId]: evidenceReport,
      [DEMO_IDS.forecastReportId]: forecastReport,
    },
    agentLogs: {
      [DEMO_IDS.evidenceReportId]: buildEvidenceReportLogs(
        DEMO_IDS.evidenceReportId,
        evidenceOutline,
        [EVIDENCE_SECTION_1_ORIGINAL, EVIDENCE_SECTION_2, EVIDENCE_SECTION_3]
      ),
      [DEMO_IDS.forecastReportId]: buildEvidenceReportLogs(
        DEMO_IDS.forecastReportId,
        forecastOutline,
        forecastOutline.sections.map(s => s.content)
      ),
    },
    consoleLogs: {
      [DEMO_IDS.evidenceReportId]: [
        '[INFO] Static demo snapshot loaded: Project Atlas (evidence-only mode).',
        '[INFO] Retrieved 3 verified source excerpts across atlas-pricing-memo-v2.md, customer-advisory-notes.txt, and community-forum-digest.md.',
        '[INFO] Probability forecast suppressed by evidence-only mode; saved section 1 evidence proposal ready for human review.',
      ],
      [DEMO_IDS.forecastReportId]: [
        '[INFO] Static demo snapshot loaded: Project Atlas (5-seed scenario forecast).',
        '[INFO] Aggregated 5 seeded runs (92 non-noop actions, mean net -0.18 ± 0.09).',
        '[INFO] Report marked Needs review until empirical ARR split is supplied.',
      ],
    },
    proposals: {
      [DEMO_IDS.evidenceReportId]: [initialProposal],
      [DEMO_IDS.forecastReportId]: [],
    },
    humanReviews: {
      [`${DEMO_IDS.evidenceReportId}:${DEMO_IDS.proposalId}`]: {
        packet: {
          proposal_id: DEMO_IDS.proposalId,
          proposal_digest: initialProposal.proposal_digest,
          claims: initialProposal.ledger,
          sources: initialProposal.sources,
        },
        blank_form: blankReviewForm,
        reviews: [initialHumanReview],
        history: [
          {
            reviewer_id: initialHumanReview.form.reviewer_id,
            version: 1,
            reviewed_at: UPDATED_AT,
          },
        ],
        assessment: {
          disagreements: [],
        },
      },
    },
    cases: [
      {
        case_id: DEMO_IDS.caseId,
        name: 'Project Atlas — Pro Tier Pricing Launch',
        simulation_requirement: SIMULATION_REQUIREMENT,
        created_at: '2026-05-10T11:30:00.000Z',
        updated_at: UPDATED_AT,
        versions: caseVersions,
        latest_version: caseVersions[1],
      },
    ],
    revisionCounter: 1,
  }
}

export function renderReportMarkdown(report) {
  if (!report?.outline) return '# CrowdLens Demo Report\n'
  const lines = [
    `# ${report.outline.title}`,
    '',
    `> Static interactive demo export (${report.report_id}). Fictional scenario — zero live LLM calls.`,
    '',
    report.outline.summary || '',
    '',
  ]
  if (!report.evidence_only && report.forecast?.probabilities?.length) {
    lines.push('## Scenario Forecast Probabilities', '')
    for (const row of report.forecast.probabilities) {
      const pct = `${(Number(row.probability || 0) * 100).toFixed(1)}%`
      const std = row.probability_std ? ` (±${Math.round(row.probability_std * 100)}%)` : ''
      lines.push(`- **${row.outcome}**: ${pct}${std} — ${row.rationale || ''}`)
    }
    lines.push('')
  }
  for (const section of report.outline.sections || []) {
    lines.push(`## ${section.title}`, '', section.content || '', '')
  }
  return lines.join('\n')
}
