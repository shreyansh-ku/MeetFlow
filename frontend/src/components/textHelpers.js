export const DEFAULT_LIST_STEP = 15

export function shouldCollapseText(text, lines = 4, minChars = 220) {
  if (typeof text !== 'string') return false
  const trimmed = text.trim()
  if (!trimmed) return false
  if (trimmed.length > minChars) return true
  const lineCount = trimmed.split(/\r?\n/).length
  return lineCount > lines
}

export function paginateItems(items, visibleCount = DEFAULT_LIST_STEP) {
  if (!Array.isArray(items)) return { visible: [], remaining: 0, total: 0 }
  const count = Math.max(1, visibleCount)
  const visible = items.slice(0, count)
  return {
    visible,
    remaining: Math.max(0, items.length - visible.length),
    total: items.length,
  }
}
