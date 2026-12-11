#!/usr/bin/env node
/**
 * Zero-extra-dependency frontend static linter & SFC/ESM type-compiler check.
 * Uses @vue/compiler-sfc and esbuild already installed via Vue + Vite.
 *
 * Modes:
 *   node scripts/check-frontend.mjs --lint
 *   node scripts/check-frontend.mjs --typecheck
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { transformSync } from 'esbuild'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(__dirname, '..')
const SRC_ROOT = path.join(FRONTEND_ROOT, 'src')

const mode = process.argv.includes('--typecheck') ? 'typecheck' : 'lint'

function walk(dir, acc = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name.startsWith('.') || entry.name === 'node_modules' || entry.name === 'dist' || entry.name === 'dist-demo') {
      continue
    }
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      walk(full, acc)
    } else if (entry.name.endsWith('.vue') || entry.name.endsWith('.js') || entry.name.endsWith('.mjs')) {
      acc.push(full)
    }
  }
  return acc
}

function resolveRelativeImport(fromFile, specifier) {
  if (!specifier.startsWith('.')) return true
  const base = path.resolve(path.dirname(fromFile), specifier)
  const candidates = [
    base,
    `${base}.js`,
    `${base}.mjs`,
    `${base}.vue`,
    `${base}.json`,
    `${base}.css`,
    path.join(base, 'index.js'),
    path.join(base, 'index.vue'),
  ]
  return candidates.some((c) => fs.existsSync(c) && fs.statSync(c).isFile())
}

const RELATIVE_IMPORT_RE = /(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"](\.\.?\/[^'"]+)['"]|import\(\s*['"](\.\.?\/[^'"]+)['"]\s*\)/g
const CONFLICT_MARKER_RE = /^(<{7}|={7}|>{7})(\s|$)/m
const DEBUGGER_RE = /(^|[^\w$])debugger(\s*;|\s*$)/m

const files = walk(SRC_ROOT)
const errors = []

for (const file of files) {
  const rel = path.relative(FRONTEND_ROOT, file)
  const source = fs.readFileSync(file, 'utf8')

  if (CONFLICT_MARKER_RE.test(source)) {
    errors.push(`${rel}: unresolved merge conflict marker`)
  }

  let jsContent = source
  let scriptLang = 'js'

  if (file.endsWith('.vue')) {
    const parsed = parse(source, { filename: file })
    for (const err of parsed.errors) {
      errors.push(`${rel}: SFC parse error: ${err.message || err}`)
    }
    if (parsed.errors.length > 0) continue

    const { descriptor } = parsed
    const id = Buffer.from(rel).toString('hex').slice(0, 8)
    let compiledScript = null

    if (descriptor.script || descriptor.scriptSetup) {
      scriptLang = descriptor.scriptSetup?.lang || descriptor.script?.lang || 'js'
      try {
        compiledScript = compileScript(descriptor, { id, inlineTemplate: false })
        jsContent = compiledScript.content
      } catch (err) {
        errors.push(`${rel}: <script> compile error: ${err.message || err}`)
        continue
      }
    } else {
      jsContent = ''
    }

    if (descriptor.template) {
      const tpl = compileTemplate({
        source: descriptor.template.content,
        filename: file,
        id,
        compilerOptions: compiledScript?.bindings ? { bindingMetadata: compiledScript.bindings } : undefined,
      })
      for (const err of tpl.errors) {
        errors.push(`${rel}: <template> compile error: ${typeof err === 'string' ? err : err.message}`)
      }
    }
  }

  if (jsContent.trim()) {
    if (mode === 'lint' && !file.endsWith('.test.js') && DEBUGGER_RE.test(jsContent)) {
      errors.push(`${rel}: unexpected \`debugger\` statement`)
    }

    try {
      const result = transformSync(jsContent, {
        loader: scriptLang === 'ts' ? 'ts' : 'js',
        sourcefile: file,
        format: 'esm',
      })
      if (mode === 'lint') {
        for (const w of result.warnings || []) {
          if (w.id === 'duplicate-object-key' || w.id === 'duplicate-case' || w.id === 'impossible-typeof') {
            errors.push(`${rel}:${w.location?.line || 1}: ${w.text} (${w.id})`)
          }
        }
      }
    } catch (err) {
      errors.push(`${rel}: JS syntax/transform error: ${err.message || err}`)
    }

    if (mode === 'lint') {
      for (const match of jsContent.matchAll(RELATIVE_IMPORT_RE)) {
        const spec = match[1] || match[2]
        if (spec && !resolveRelativeImport(file, spec)) {
          errors.push(`${rel}: unresolved relative import '${spec}'`)
        }
      }
    }
  }
}

if (errors.length > 0) {
  for (const err of errors) console.error(err)
  console.error(`Frontend ${mode} failed with ${errors.length} error(s) across ${files.length} files.`)
  process.exit(1)
}

console.log(`Frontend ${mode} passed (${files.length} files checked).`)
