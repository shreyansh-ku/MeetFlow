export function filterLegacyDecisionComparisons(items, hasDecisionConflictFindings) {
  if (!hasDecisionConflictFindings) return items
  return items.filter((item) => (
    item.current?.item_type !== 'decision'
    && item.earlier?.item_type !== 'decision'
  ))
}

export function getTrelloCardUrl(task) {
  if (typeof task.external_task_url === 'string') {
    try {
      const url = new URL(task.external_task_url)
      if (url.protocol === 'https:' && ['trello.com', 'www.trello.com'].includes(url.hostname)) {
        return url.href
      }
    } catch {
      // Fall back to the stored Trello card identifier below.
    }
  }
  return task.external_task_id
    ? `https://trello.com/c/${encodeURIComponent(task.external_task_id)}`
    : null
}
