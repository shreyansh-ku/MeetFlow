import assert from 'node:assert/strict'
import test from 'node:test'

import { getApiErrorMessage } from './client.js'

test('AI endpoint rate limits use a clear retry-later message', () => {
  assert.equal(
    getApiErrorMessage({
      path: '/api/meetings/meeting-1/analyze',
      status: 429,
      detail: 'Too many requests',
      fallbackError: 'Analysis failed',
    }),
    'AI daily limit reached, try again later',
  )
  assert.equal(
    getApiErrorMessage({
      path: '/api/meetings/meeting-1/compare',
      status: 502,
      detail: { code: 'rate_limited', message: 'Groq could not complete the comparison.' },
      fallbackError: 'Comparison failed',
    }),
    'AI daily limit reached, try again later',
  )
  assert.equal(
    getApiErrorMessage({
      path: '/api/meetings/meeting-1/conflicts/retry',
      status: 502,
      detail: 'Conflict detection failed.',
      code: 'rate_limited',
      fallbackError: 'Conflict check failed',
    }),
    'AI daily limit reached, try again later',
  )
})

test('non-AI rate limits retain their endpoint error', () => {
  assert.equal(
    getApiErrorMessage({
      path: '/api/tasks/task-1/sync-trello',
      status: 429,
      detail: 'Rate limit exceeded',
      fallbackError: 'Task request failed',
    }),
    'Rate limit exceeded',
  )
})
