/**
 * Pure deterministic bidirectional matching between report claims/evidence
 * and knowledge-graph nodes/edges for the Fused Forensic Canvas.
 */

const STOPWORDS = new Set([
  'about', 'after', 'again', 'against', 'their', 'there', 'these', 'those',
  'would', 'could', 'should', 'which', 'where', 'while', 'being', 'under',
  'still', 'other', 'really', 'very', 'just', 'with', 'from', 'this', 'that',
  'they', 'them', 'have', 'will', 'into', 'over', 'more', 'most', 'some',
  'such', 'only', 'also', 'because', 'without', 'through', 'between', 'report',
  'source', 'claim', 'section', 'based'
])

function escapeRegex(text) {
  return String(text || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

export function extractKeywords(text) {
  const matches = String(text || '').toLowerCase().match(/[a-z0-9]{4,}/g) || []
  return new Set(matches.filter(tok => !STOPWORDS.has(tok)))
}

function mentionsPhrase(haystack, phrase) {
  const clean = String(phrase || '').trim()
  if (clean.length < 2) return false
  const pattern = new RegExp(`(?:^|[^a-z0-9])${escapeRegex(clean)}(?:$|[^a-z0-9])`, 'i')
  return pattern.test(String(haystack || ''))
}

function overlapCount(setA, setB) {
  let count = 0
  for (const token of setA) {
    if (setB.has(token)) count++
  }
  return count
}

/**
 * Resolve matching graph node UUIDs and edge UUIDs for a clicked report claim.
 *
 * @param {Object} claim - { claimId?, claimText, outcome?, sources?: Array }
 * @param {Object} graphData - { nodes: Array, edges: Array }
 * @returns {{ claimId: string, claimText: string, outcome: string, nodeIds: string[], edgeIds: string[], matchedNodes: Object[], matchedEdges: Object[] }}
 */
export function matchClaimToGraph(claim, graphData) {
  const claimId = String(claim?.claimId || claim?.claim_id || claim?.claimText || claim?.claim_text || '')
  const claimText = String(claim?.claimText || claim?.claim_text || claim?.text || '').trim()
  const outcome = String(claim?.outcome || '')
  const sources = Array.isArray(claim?.sources) ? claim.sources : []

  const nodes = Array.isArray(graphData?.nodes) ? graphData.nodes : []
  const edges = Array.isArray(graphData?.edges) ? graphData.edges : []

  const combinedText = [
    claimText,
    ...sources.map(s => String(s?.excerpt || s?.window || ''))
  ].filter(Boolean).join('\n')
  const claimKeywords = extractKeywords(combinedText)

  const sourceEpisodeIds = new Set(
    sources
      .map(s => String(s?.episode_id || '').trim())
      .filter(Boolean)
  )
  const sourceFilenames = new Set(
    sources
      .map(s => String(s?.filename || '').trim().toLowerCase())
      .filter(Boolean)
  )

  const matchedNodeIds = new Set()
  const matchedEdgeIds = new Set()

  // 1. Direct entity name mentions in claim text or linked excerpts
  for (const node of nodes) {
    const uid = String(node?.uuid || '')
    const name = String(node?.name || '').trim()
    if (uid && name && mentionsPhrase(combinedText, name)) {
      matchedNodeIds.add(uid)
    }
  }

  // 2. Match edges by episode_id provenance, filename + keywords, or fact/endpoint overlap
  for (const edge of edges) {
    const edgeUid = String(edge?.uuid || '')
    const srcUid = String(edge?.source_node_uuid || '')
    const tgtUid = String(edge?.target_node_uuid || '')
    const fact = String(edge?.fact || '')
    const edgeEpisodes = Array.isArray(edge?.episode_ids)
      ? edge.episode_ids
      : Array.isArray(edge?.episodes)
        ? edge.episodes
        : []
    const provFilename = String(edge?.provenance?.filename || edge?.filename || '').trim().toLowerCase()

    let isMatch = false
    if (sourceEpisodeIds.size > 0 && edgeEpisodes.some(ep => sourceEpisodeIds.has(String(ep).trim()))) {
      isMatch = true
    }

    if (!isMatch && fact) {
      const factKw = extractKeywords(fact)
      const shared = overlapCount(claimKeywords, factKw)
      if (shared >= 2 || (shared >= 1 && provFilename && sourceFilenames.has(provFilename))) {
        isMatch = true
      }
    }

    if (!isMatch && srcUid && tgtUid && matchedNodeIds.has(srcUid) && matchedNodeIds.has(tgtUid)) {
      isMatch = true
    }

    if (isMatch) {
      if (edgeUid) matchedEdgeIds.add(edgeUid)
      if (srcUid) matchedNodeIds.add(srcUid)
      if (tgtUid) matchedNodeIds.add(tgtUid)
    }
  }

  return {
    claimId,
    claimText,
    outcome,
    nodeIds: Array.from(matchedNodeIds),
    edgeIds: Array.from(matchedEdgeIds),
    matchedNodes: nodes.filter(n => matchedNodeIds.has(String(n?.uuid || ''))),
    matchedEdges: edges.filter(e => matchedEdgeIds.has(String(e?.uuid || '')))
  }
}

/**
 * Given a clicked graph node or edge, find all report claims & sections referencing it.
 *
 * @param {Object|null} selection - { type: 'node'|'edge', uuid?, name?, fact?, sourceName?, targetName?, episodeIds?: string[] }
 * @param {{ summaryChecks?: Array, sections?: Array }} reportState
 */
export function matchGraphSelectionToClaims(selection, reportState = {}) {
  if (!selection) {
    return {
      label: '',
      kind: '',
      matchingClaimIds: [],
      matchingSectionIndices: [],
      totalMatches: 0
    }
  }

  const summaryChecks = Array.isArray(reportState.summaryChecks) ? reportState.summaryChecks : []
  const sections = Array.isArray(reportState.sections) ? reportState.sections : []

  const phrases = [
    selection.name,
    selection.sourceName,
    selection.targetName
  ].map(v => String(v || '').trim()).filter(v => v.length >= 2)

  const factKw = extractKeywords(selection.fact || '')
  const epSet = new Set((selection.episodeIds || []).map(v => String(v || '').trim()).filter(Boolean))

  const claimMatchesSelection = (claimObj) => {
    const text = String(claimObj?.claim_text || claimObj?.text || '')
    const sources = Array.isArray(claimObj?.sources) ? claimObj.sources : []
    const combined = [text, ...sources.map(s => String(s?.excerpt || s?.window || ''))].join('\n')

    if (epSet.size > 0 && sources.some(s => epSet.has(String(s?.episode_id || '').trim()))) {
      return true
    }
    if (phrases.some(phrase => mentionsPhrase(combined, phrase))) {
      return true
    }
    if (factKw.size >= 2) {
      const combinedKw = extractKeywords(combined)
      if (overlapCount(factKw, combinedKw) >= 2) {
        return true
      }
    }
    return false
  }

  const matchingClaimIds = new Set()
  const matchingSectionIndices = new Set()

  summaryChecks.forEach((check, idx) => {
    if (claimMatchesSelection(check)) {
      matchingClaimIds.add(String(check?.claim_id || `summary:${idx}`))
    }
  })

  sections.forEach((section, sIdx) => {
    let sectionHit = false
    const sectionChecks = Array.isArray(section?.claim_checks) ? section.claim_checks : []
    sectionChecks.forEach((check, cIdx) => {
      if (claimMatchesSelection(check)) {
        matchingClaimIds.add(String(check?.claim_id || `section:${sIdx}:${cIdx}`))
        sectionHit = true
      }
    })
    const ledger = Array.isArray(section?.claim_ledger) ? section.claim_ledger : []
    ledger.forEach((claim, lIdx) => {
      if (claimMatchesSelection(claim)) {
        matchingClaimIds.add(String(claim?.claim_id || `ledger:${sIdx}:${lIdx}`))
        sectionHit = true
      }
    })
    const sectionText = String(section?.content || '')
    if (!sectionHit && phrases.some(phrase => mentionsPhrase(sectionText, phrase))) {
      sectionHit = true
    }
    if (sectionHit) {
      matchingSectionIndices.add(sIdx)
    }
  })

  const label = selection.type === 'edge'
    ? [selection.sourceName, selection.name, selection.targetName].filter(Boolean).join(' → ')
    : String(selection.name || 'Selected entity')

  return {
    label,
    kind: selection.type || 'node',
    matchingClaimIds: Array.from(matchingClaimIds),
    matchingSectionIndices: Array.from(matchingSectionIndices),
    totalMatches: matchingClaimIds.size
  }
}
