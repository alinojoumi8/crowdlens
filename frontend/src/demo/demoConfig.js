export const DEMO_IDS = Object.freeze({
  projectId: 'proj_demo_atlas',
  caseId: 'case_demo_atlas',
  graphId: 'graph_demo_atlas',
  simulationId: 'sim_demo_atlas',
  evidenceReportId: 'report_demo_atlas_evidence',
  forecastReportId: 'report_demo_atlas_forecast',
  proposalId: 'prop_demo_atlas_s1',
  bslSimulationId: 'sim_demo_bsl',
  bslVeniceReportId: 'report_demo_bsl_venice',
  bslMinimaxReportId: 'report_demo_bsl_minimax',
})

export function isDemoMode(env = import.meta.env) {
  return env?.VITE_DEMO_MODE === 'true'
}

export function useHashHistory(env = import.meta.env) {
  return env?.VITE_DEMO_HISTORY === 'hash'
}
