// Backend URLs that the report pages link to or frame, rather than fetch.

function versionsUrl(id: number, version: number) {
  return `/api/v1/reports/${id}/versions/${version}`;
}

/** Where the version's report page is served: the same HTML as its export (architecture D6). */
export function previewUrl(id: number, version: number) {
  return `${versionsUrl(id, version)}/preview/`;
}

export function exportUrl(id: number, version: number, format: "pdf" | "html") {
  return `${versionsUrl(id, version)}/export?format=${format}`;
}

/** The version's PDF, shown by the browser instead of downloaded. */
export function viewPdfUrl(id: number, version: number) {
  return `${exportUrl(id, version, "pdf")}&disposition=inline`;
}
