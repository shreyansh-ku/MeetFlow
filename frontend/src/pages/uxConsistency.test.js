import assert from 'node:assert/strict'
import test from 'node:test'

import {
  filterLegacyDecisionComparisons,
  getTrelloCardUrl,
} from './uxConsistency.js'

test('legacy action-item comparisons remain when decision conflict checks have results', () => {
  const actionChange = {
    id: 'action-change',
    current: { item_type: 'action_item' },
    earlier: { item_type: 'action_item' },
  }
  const decisionChange = {
    id: 'decision-change',
    current: { item_type: 'decision' },
    earlier: { item_type: 'decision' },
  }

  assert.deepEqual(
    filterLegacyDecisionComparisons([actionChange, decisionChange], true),
    [actionChange],
  )
})

test('legacy decision comparisons remain when conflict checks have no findings', () => {
  const decisionChange = {
    id: 'decision-change',
    current: { item_type: 'decision' },
    earlier: { item_type: 'decision' },
  }

  assert.deepEqual(filterLegacyDecisionComparisons([decisionChange], false), [decisionChange])
})

test('Trello card link prefers the saved URL and falls back for older synced tasks', () => {
  assert.equal(
    getTrelloCardUrl({
      external_task_id: 'card-1',
      external_task_url: 'https://trello.com/c/short-1/card',
    }),
    'https://trello.com/c/short-1/card',
  )
  assert.equal(
    getTrelloCardUrl({ external_task_id: 'legacy/card-id', external_task_url: null }),
    'https://trello.com/c/legacy%2Fcard-id',
  )
})

test('Trello card link rejects non-Trello saved URLs', () => {
  assert.equal(
    getTrelloCardUrl({
      external_task_id: 'card-1',
      external_task_url: 'https://evil.example/card',
    }),
    'https://trello.com/c/card-1',
  )
})
