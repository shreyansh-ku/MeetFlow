export function LoadingSkeleton({ label = 'Loading…', rows = 3 }) {
  return (
    <div className="skeleton-stack" role="status" aria-busy="true" aria-label={label}>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="skeleton-card" aria-hidden="true">
          <div className="skeleton-line skeleton-title" />
          <div className="skeleton-line skeleton-medium" />
          <div className="skeleton-line skeleton-short" />
        </div>
      ))}
      <span className="sr-only">{label}</span>
    </div>
  )
}
