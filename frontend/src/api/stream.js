import { resolveApiBaseUrl } from './baseUrl.js'

/**
 * Subscribe to a CrowdLens Server-Sent Events (SSE) progress endpoint.
 * Falls back to `fallbackPoll` cleanly when EventSource is unavailable or disconnects.
 *
 * @param {string} path - API path such as `/api/stream/report/<reportId>`
 * @param {Object} handlers
 * @param {(data: any) => void} [handlers.onProgress]
 * @param {(info: any) => void} [handlers.onDone]
 * @param {(err: any) => void} [handlers.onError]
 * @param {() => (() => void) | void} [handlers.fallbackPoll]
 * @param {(url: string) => EventSource} [handlers.eventSourceFactory]
 * @returns {() => void} unsubscribe handle
 */
export function subscribeProgressStream(
  path,
  { onProgress, onDone, onError, fallbackPoll, eventSourceFactory } = {}
) {
  let closed = false
  let fallbackCleanup = null

  const handleError = (err) => {
    if (closed) return
    if (typeof onError === 'function' && err) onError(err)
    if (fallbackCleanup || typeof fallbackPoll !== 'function') return
    const cleanup = fallbackPoll()
    fallbackCleanup = typeof cleanup === 'function' ? cleanup : () => {}
  }

  const factory =
    typeof eventSourceFactory === 'function'
      ? eventSourceFactory
      : typeof globalThis !== 'undefined' && typeof globalThis.EventSource === 'function'
        ? (url) => new globalThis.EventSource(url, { withCredentials: true })
        : null

  if (!factory) {
    handleError(null)
    return () => {
      closed = true
      if (fallbackCleanup) fallbackCleanup()
    }
  }

  const base = resolveApiBaseUrl(import.meta.env)
  const normalizedPath = String(path || '').startsWith('/') ? path : `/${path}`
  const url = `${base}${normalizedPath}`

  let source = null
  try {
    source = factory(url)
  } catch (err) {
    handleError(err)
    return () => {
      closed = true
      if (fallbackCleanup) fallbackCleanup()
    }
  }

  const safeParse = (raw) => {
    try {
      return JSON.parse(raw)
    } catch {
      return null
    }
  }

  source.addEventListener('progress', (event) => {
    if (closed) return
    const payload = safeParse(event?.data)
    if (payload && typeof onProgress === 'function') {
      onProgress(payload)
    }
  })

  source.addEventListener('done', (event) => {
    if (closed) return
    closed = true
    source.close()
    const payload = safeParse(event?.data)
    if (typeof onDone === 'function') {
      onDone(payload || { reason: 'done' })
    }
  })

  source.addEventListener('error', (err) => {
    if (closed) return
    source.close()
    handleError(err)
  })

  return () => {
    closed = true
    if (source) source.close()
    if (fallbackCleanup) fallbackCleanup()
  }
}
