import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeRequirementText, workflowInputFingerprint } from './workflowInput.js'

const makeFile = (name, text) => ({
  name,
  arrayBuffer: async () => new TextEncoder().encode(text).buffer,
})

test('normalizeRequirementText converts CRLF and CR line endings to LF', () => {
  assert.equal(normalizeRequirementText('line 1\r\nline 2\rline 3\nline 4'), 'line 1\nline 2\nline 3\nline 4')
  assert.equal(normalizeRequirementText(null), '')
  assert.equal(normalizeRequirementText(undefined), '')
})

test('workflowInputFingerprint matches across LF, CRLF, and CR multi-line requirements', async () => {
  const files = [makeFile('brief.md', 'Fictional policy brief\n')]
  const urls = ['https://example.invalid/source']

  const lf = await workflowInputFingerprint(files, 'First line\nSecond line\nThird line', urls)
  const crlf = await workflowInputFingerprint(files, 'First line\r\nSecond line\r\nThird line', urls)
  const cr = await workflowInputFingerprint(files, 'First line\rSecond line\rThird line', urls)
  const altered = await workflowInputFingerprint(files, 'First line\nChanged line\nThird line', urls)

  assert.equal(lf.length, 64)
  assert.equal(crlf, lf)
  assert.equal(cr, lf)
  assert.notEqual(altered, lf)
})
