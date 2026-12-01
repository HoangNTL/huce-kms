const DEFAULT_RETRY_AFTER_SECONDS = 5
const MIN_RETRY_AFTER_SECONDS = 1
const MAX_RETRY_AFTER_SECONDS = 120

function clampSeconds(seconds: number): number {
  return Math.min(MAX_RETRY_AFTER_SECONDS, Math.max(MIN_RETRY_AFTER_SECONDS, Math.ceil(seconds)))
}

/**
 * Parse an HTTP `Retry-After` header (delta-seconds or HTTP-date) into a safe
 * countdown value clamped to 1..120 seconds, defaulting to 5s when missing or invalid.
 */
export function parseRetryAfter(
  headerValue: string | null | undefined,
  nowMs: number = Date.now()
): number {
  if (!headerValue) return DEFAULT_RETRY_AFTER_SECONDS
  const trimmed = headerValue.trim()
  if (!trimmed) return DEFAULT_RETRY_AFTER_SECONDS

  // Numeric delta-seconds (including negative or zero)
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) {
    const parsed = Number(trimmed)
    if (!Number.isFinite(parsed)) return DEFAULT_RETRY_AFTER_SECONDS
    return clampSeconds(parsed)
  }

  // HTTP-date format (e.g., "Wed, 21 Oct 2026 07:28:00 GMT")
  const dateMs = Date.parse(trimmed)
  if (!Number.isNaN(dateMs)) {
    const diffSec = (dateMs - nowMs) / 1000
    return clampSeconds(diffSec)
  }

  return DEFAULT_RETRY_AFTER_SECONDS
}
