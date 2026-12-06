import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'

const srcRoot = resolve(import.meta.dirname, '..', 'src')

function extractStyle(relativePath) {
  const source = readFileSync(resolve(srcRoot, relativePath), 'utf8')
  const matches = [...source.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)]
  return matches.map(match => match[1]).join('\n')
}

test('ReportView and InteractionView un-position .header-center on narrow viewports', () => {
  for (const viewPath of ['views/ReportView.vue', 'views/InteractionView.vue']) {
    const css = extractStyle(viewPath)
    const mediaBlock = css.match(/@media\s*\(max-width:\s*820px\)\s*\{([\s\S]*?)\n\}/)
    assert.ok(mediaBlock, `${viewPath} should define an @media (max-width: 820px) block`)
    const body = mediaBlock[1]
    assert.match(body, /\.header-center\s*\{[^}]*position:\s*static/i, `${viewPath} must reset .header-center position to static`)
    assert.match(body, /\.header-center\s*\{[^}]*transform:\s*none/i, `${viewPath} must clear .header-center transform`)
    assert.match(body, /\.header-center\s*\{[^}]*width:\s*100%/i, `${viewPath} must place .header-center on its own full-width row`)
  }
})

test('Step5Interaction allows action bar wrapping and prevents horizontal flex overflow', () => {
  const css = extractStyle('components/Step5Interaction.vue')
  assert.match(css, /\.right-panel\s*\{[^}]*min-width:\s*0/i)
  assert.match(css, /\.action-bar\s*\{[^}]*flex-wrap:\s*wrap/i)
  assert.match(css, /\.action-bar-tabs\s*\{[^}]*flex-wrap:\s*wrap/i)
  assert.match(css, /\.action-bar-tabs\s*\{[^}]*min-width:\s*0/i)
  assert.doesNotMatch(css, /\.agent-pill\s*\{[^}]*\bwidth:\s*200px/i)
  assert.match(css, /@media\s*\(max-width:\s*1100px\)\s*\{[\s\S]*?\.main-split-layout\s*\{[^}]*flex-direction:\s*column/i)
})

test('Step4Report stacks split layout via container query and keeps flex height bounded', () => {
  const css = extractStyle('components/Step4Report.vue')
  assert.match(css, /\.report-panel\s*\{[^}]*container-type:\s*inline-size/i)
  assert.match(css, /\.main-split-layout\s*\{[^}]*min-height:\s*0/i)
  assert.match(css, /@container\s*\(max-width:\s*960px\)\s*\{[\s\S]*?\.main-split-layout\s*\{[^}]*flex-direction:\s*column/i)
})

test('Step3Simulation keeps the activity feed visible when diagnostics mount after Rounds ended', () => {
  const css = extractStyle('components/Step3Simulation.vue')
  assert.match(css, /\.simulation-panel\s*\{[^}]*overflow-y:\s*auto/i)
  assert.match(css, /\.main-content-area\s*\{[^}]*min-height:\s*360px/i)
})
