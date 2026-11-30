export const CITATION_BRACKET_RE =
  /\[(?:(?:Excerpt|Trích đoạn)\s+(\d+)(?:[^\]]*)|(\d{1,2}(?:\s*,\s*\d{1,2})*))\](?!\()/gi

/**
 * Extract 0-based citation indices explicitly referenced in the assistant answer.
 */
export function extractCitedIndices(content: string, totalSources: number): Set<number> {
  const cited = new Set<number>()
  if (!content || totalSources <= 0) return cited

  const regex = new RegExp(CITATION_BRACKET_RE.source, "gi")
  let match: RegExpExecArray | null
  while ((match = regex.exec(content)) !== null) {
    const rawList = match[1] || match[2] || ""
    for (const part of rawList.split(",")) {
      const num = parseInt(part.trim(), 10)
      if (!Number.isNaN(num) && num >= 1 && num <= totalSources) {
        cited.add(num - 1)
      }
    }
  }
  return cited
}

/**
 * Convert simple LaTeX math symbols produced by Vision OCR (e.g. "$\geq 2,5$") into clean Unicode.
 * Requires a LaTeX backslash command inside `$ ... $` so normal currency amounts stay untouched.
 */
export function normalizeMathText(text: string): string {
  if (!text || !text.includes("$")) return text
  return text.replace(/\$([^$\n]{0,30}\\[a-zA-Z%]+[^$\n]{0,30})\$/g, (_full, inner: string) => {
    return inner
      .replace(/\\geq|\\ge\b/g, "≥")
      .replace(/\\leq|\\le\b/g, "≤")
      .replace(/\\neq|\\ne\b/g, "≠")
      .replace(/\\approx/g, "≈")
      .replace(/\\times/g, "×")
      .replace(/\\pm/g, "±")
      .replace(/\\%/g, "%")
      .replace(/\\cdot/g, "·")
      .replace(/\s+/g, " ")
      .trim()
  })
}

export function isSafeUrl(url: string): boolean {
  const trimmed = url.trim().toLowerCase()
  return (
    trimmed.startsWith("https://") ||
    trimmed.startsWith("http://") ||
    trimmed.startsWith("mailto:")
  )
}
