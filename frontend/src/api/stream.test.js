import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { subscribeProgressStream } from './stream.js'

class FakeEventSource {
  constructor(url) {
    this.url = url
    this.listeners = new Map()
    this.closed = false
  }
  addEventListener(type, fn) {
    const list = this.listeners.get(type) || []
    list.push(fn)
    this.listeners.set(type, list)
  }
  emit(type, payload) {
    for (const fn of this.listeners.get(type) || []) {
      fn(payload)
    }
  }
  close() {
    this.closed = true
  }
}

describe('subscribeProgressStream', () => {
  it('delivers progress events and closes cleanly on done', () => {
    let source = null
    const progressEvents = []
    let donePayload = null

    const unsubscribe = subscribeProgressStream('/api/stream/report/r_123', {
      eventSourceFactory: (url) => {
        source = new FakeEventSource(url)
        return source
      },
      onProgress: (data) => progressEvents.push(data),
      onDone: (info) => {
        donePayload = info
      },
    })

    assert.ok(source.url.endsWith('/api/stream/report/r_123'))
    source.emit('progress', { data: JSON.stringify({ status: 'generating', progress: 45 }) })
    source.emit('done', { data: JSON.stringify({ reason: 'terminal', data: { status: 'completed', progress: 100 } }) })

    assert.equal(progressEvents.length, 1)
    assert.equal(progressEvents[0].progress, 45)
    assert.equal(donePayload.reason, 'terminal')
    assert.equal(source.closed, true)
    unsubscribe()
  })

  it('falls back to polling when EventSource errors out or is unavailable', () => {
    let source = null
    let fallbackStarted = false
    let fallbackCleaned = false

    const unsubscribe = subscribeProgressStream('/api/stream/task/t_1', {
      eventSourceFactory: (url) => {
        source = new FakeEventSource(url)
        return source
      },
      fallbackPoll: () => {
        fallbackStarted = true
        return () => {
          fallbackCleaned = true
        }
      },
    })

    source.emit('error', new Error('network drop'))
    assert.equal(source.closed, true)
    assert.equal(fallbackStarted, true)
    unsubscribe()
    assert.equal(fallbackCleaned, true)
  })

  it('notifies onError even when fallbackPoll is omitted', () => {
    const errors = []
    let source = null

    const unsubscribe = subscribeProgressStream('/api/stream/report/r_err', {
      eventSourceFactory: (url) => {
        source = new FakeEventSource(url)
        return source
      },
      onError: (err) => errors.push(err),
    })

    const drop = new Error('stream disconnected')
    source.emit('error', drop)
    assert.equal(source.closed, true)
    assert.deepEqual(errors, [drop])
    unsubscribe()

    // Constructor error also notifies onError without fallbackPoll
    const ctorErrors = []
    subscribeProgressStream('/api/stream/report/r_ctor', {
      eventSourceFactory: () => {
        throw new Error('unsupported EventSource')
      },
      onError: (err) => ctorErrors.push(err.message),
    })
    assert.deepEqual(ctorErrors, ['unsupported EventSource'])
  })
})
