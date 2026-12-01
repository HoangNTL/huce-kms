/**
 * Format a YYYY-MM-DD date string (already computed in Asia/Ho_Chi_Minh) as dd/MM
 * directly from string parts (never via `new Date("YYYY-MM-DD")` which parses as UTC).
 * Falls back to Intl with `timeZone: "Asia/Ho_Chi_Minh"` for full ISO timestamps.
 */
export function formatVnShortDate(dateStr: string): string {
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr.trim())
  if (dateOnlyMatch) {
    return `${dateOnlyMatch[3]}/${dateOnlyMatch[2]}`
  }

  const parsed = Date.parse(dateStr)
  if (Number.isNaN(parsed)) return dateStr

  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Ho_Chi_Minh",
    day: "2-digit",
    month: "2-digit",
  }).formatToParts(new Date(parsed))
  const day = parts.find((p) => p.type === "day")?.value
  const month = parts.find((p) => p.type === "month")?.value
  return day && month ? `${day}/${month}` : dateStr
}
