import { useId, useState } from 'react'
import { shouldCollapseText } from './textHelpers.js'

export function CollapsibleText({
  text,
  lines = 4,
  minChars = 220,
  defaultExpanded = false,
  moreLabel = 'Show more',
  lessLabel = 'Show less',
  className = '',
  as: Component = 'p',
  id,
}) {
  const [expanded, setExpanded] = useState(Boolean(defaultExpanded))
  const contentId = useId()
  const needsCollapse = shouldCollapseText(text, lines, minChars)
  const combinedClass = ['collapsible-text', className].filter(Boolean).join(' ')

  if (!needsCollapse) {
    return (
      <Component id={id} className={combinedClass}>
        {text}
      </Component>
    )
  }

  return (
    <div className="collapsible-block">
      <div
        id={contentId}
        className={`collapsible-region ${expanded ? 'expanded' : 'collapsed'}`}
        style={{ '--clamp-lines': String(lines) }}
      >
        <Component id={id} className={combinedClass}>
          {text}
        </Component>
      </div>
      <button
        type="button"
        className="collapsible-toggle"
        aria-expanded={expanded}
        aria-controls={contentId}
        onClick={() => setExpanded((current) => !current)}
      >
        {expanded ? lessLabel : moreLabel}
      </button>
    </div>
  )
}
