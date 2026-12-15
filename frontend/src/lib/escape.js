/**
 * Escape a value for safe interpolation into an HTML string.
 * Use wherever user-supplied data is injected via document.write / template literals.
 */
export const escapeHtml = (v) =>
  String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");

/**
 * Sanitize an external URL for use as an <a href>.
 *
 * Returns the URL unchanged when it starts with http:// or https://.
 * Returns "" for anything else (javascript:, data:, vbscript:, bare paths, …)
 * so the link is suppressed rather than executing script.
 *
 * Server-side: Django URLField already rejects non-http(s) schemes, but this
 * provides a client-side defence-in-depth layer for any value that reaches
 * the frontend (e.g. direct DB edits, legacy data).
 *
 * @param {string} url
 * @returns {string}
 */
export const safeExternalUrl = (url) => {
  const s = String(url ?? "").trim();
  return s.startsWith("http://") || s.startsWith("https://") ? s : "";
};

/**
 * Quote a value as a CSV cell, neutralising spreadsheet formula
 * injection (mirrors backend _csv_safe): a staff/customer-set value
 * starting with = + - @ tab or CR executes as a formula when the
 * export is opened in Excel/Sheets, so prefix it with a single quote.
 */
export const csvSafeCell = (v) => {
  const s = String(v ?? "");
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return `"${safe.replace(/"/g, '""')}"`;
};
