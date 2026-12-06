import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { matchClaimToGraph, matchGraphSelectionToClaims } from './forensicGraphMatch.js'

const sampleGraph = {
  nodes: [
    { uuid: 'n1', name: 'Downtown Merchants', labels: ['Organization'] },
    { uuid: 'n2', name: 'Congestion Pricing', labels: ['Policy'] },
    { uuid: 'n3', name: 'Maya Lin', labels: ['Person'] },
    { uuid: 'n4', name: 'Express Buses', labels: ['Infrastructure'] }
  ],
  edges: [
    {
      uuid: 'e1',
      name: 'OPPOSES',
      source_node_uuid: 'n1',
      target_node_uuid: 'n2',
      source_node_name: 'Downtown Merchants',
      target_node_name: 'Congestion Pricing',
      fact: 'Downtown Merchants oppose Congestion Pricing unless morning delivery fees are waived.',
      episode_ids: ['ep_merchants_1'],
      provenance: { filename: 'merchant-brief.md' }
    },
    {
      uuid: 'e2',
      name: 'SUPPORTS',
      source_node_uuid: 'n3',
      target_node_uuid: 'n4',
      source_node_name: 'Maya Lin',
      target_node_name: 'Express Buses',
      fact: 'Maya Lin supports dedicated revenue for Express Buses.',
      episode_ids: ['ep_commuter_2'],
      provenance: { filename: 'commuter-notes.md' }
    }
  ]
}

describe('forensicGraphMatch', () => {
  it('matches a report claim to graph nodes and edges via entity names and episode provenance', () => {
    const result = matchClaimToGraph(
      {
        claimId: 'c_1',
        claimText: 'Downtown Merchants oppose delivery tolls unless waived.',
        outcome: 'supported',
        sources: [{ episode_id: 'ep_merchants_1', filename: 'merchant-brief.md', excerpt: 'Morning delivery fees hurt shops.' }]
      },
      sampleGraph
    )
    assert.deepEqual(result.edgeIds, ['e1'])
    assert.ok(result.nodeIds.includes('n1'))
    assert.ok(result.nodeIds.includes('n2'))
    assert.ok(!result.nodeIds.includes('n3'))
  })

  it('matches a clicked graph node or edge back to referencing report claims and sections', () => {
    const reportState = {
      summaryChecks: [
        {
          claim_id: 'sum_1',
          claim_text: 'Downtown Merchants pushed back against morning tolls.',
          sources: [{ episode_id: 'ep_merchants_1', excerpt: 'Retailers asked for a waiver.' }]
        }
      ],
      sections: [
        {
          content: 'Maya Lin welcomed faster buses.',
          claim_checks: [
            { claim_id: 'sec0_0', claim_text: 'Maya Lin supports Express Buses.', sources: [{ episode_id: 'ep_commuter_2', excerpt: 'Buses improve commutes.' }] }
          ],
          claim_ledger: [
            { claim_id: 'led_1', text: 'Downtown Merchants cited delivery cost burdens.' }
          ]
        }
      ]
    }

    const nodeMatches = matchGraphSelectionToClaims({ type: 'node', uuid: 'n1', name: 'Downtown Merchants' }, reportState)
    assert.equal(nodeMatches.totalMatches, 2)
    assert.ok(nodeMatches.matchingClaimIds.includes('sum_1'))
    assert.ok(nodeMatches.matchingClaimIds.includes('led_1'))
    assert.deepEqual(nodeMatches.matchingSectionIndices, [0])

    const edgeMatches = matchGraphSelectionToClaims(
      { type: 'edge', uuid: 'e2', name: 'SUPPORTS', sourceName: 'Maya Lin', targetName: 'Express Buses', episodeIds: ['ep_commuter_2'] },
      reportState
    )
    assert.equal(edgeMatches.totalMatches, 1)
    assert.deepEqual(edgeMatches.matchingClaimIds, ['sec0_0'])
  })
})
