export function Breadcrumb({ section, page }) {
  return (
    <p className="breadcrumb">
      <span>{section}</span>
      <span aria-hidden="true"> / </span>
      <span>{page}</span>
    </p>
  )
}
