"use client"

import * as React from "react"
import type { Citation } from "../types"
import { extractCitedIndices, isSafeUrl, normalizeMathText } from "../lib/markdown-utils"

export { extractCitedIndices, normalizeMathText }

interface MarkdownContentProps {
  content: string
  citations?: Citation[]
  onCitationClick?: (citationIndex: number) => void
}

interface InlineOptions {
  citations?: Citation[]
  onCitationClick?: (citationIndex: number) => void
}

/**
 * Render inline Markdown: bold, italic, inline code, safe links, and clickable [N] / [Excerpt N] pills.
 */
function renderInline(text: string, opts: InlineOptions, keyPrefix: string): React.ReactNode[] {
  const normalized = normalizeMathText(text)
  const nodes: React.ReactNode[] = []
  // Order matters: <br> -> code -> link -> bold -> citation bracket -> italic
  const tokenRe =
    /(<br\s*\/?>)|(`[^`\n]+`)|(\[([^\]]+)\]\(([^)\s]+)\))|(\*\*([^*\n]+)\*\*)|(\[(?:(?:Excerpt|Trích đoạn)\s+(\d+)[^\]]*|(\d{1,2}(?:\s*,\s*\d{1,2})*))\](?!\())|(\*([^*\n]+)\*)/gi

  let lastIndex = 0
  let match: RegExpExecArray | null
  let tokenIdx = 0

  while ((match = tokenRe.exec(normalized)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(normalized.slice(lastIndex, match.index))
    }

    const key = `${keyPrefix}-i-${tokenIdx++}`

    if (match[1]) {
      // Explicit <br> line break (common inside Markdown table cells)
      nodes.push(<br key={key} />)
    } else if (match[2]) {
      // Inline code
      const codeText = match[2].slice(1, -1)
      nodes.push(
        <code
          key={key}
          className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[0.85em] text-brand-primary dark:bg-slate-800"
        >
          {codeText}
        </code>
      )
    } else if (match[3]) {
      // Markdown link
      const label = match[4]
      const href = match[5]
      if (isSafeUrl(href)) {
        nodes.push(
          <a
            key={key}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-brand-primary underline decoration-brand-primary/40 underline-offset-2 hover:decoration-brand-primary"
          >
            {label}
          </a>
        )
      } else {
        nodes.push(label)
      }
    } else if (match[6]) {
      // Bold (**text**) — recursively render inline citations/code inside bold
      nodes.push(
        <strong key={key} className="font-semibold text-heading">
          {renderInline(match[7], opts, `${key}-b`)}
        </strong>
      )
    } else if (match[8]) {
      // Inline citation [1], [1, 2], or [Excerpt 2 - ...]
      const rawNums = match[9] || match[10] || ""
      const nums = rawNums
        .split(",")
        .map((s) => parseInt(s.trim(), 10))
        .filter((n) => !Number.isNaN(n) && n >= 1)

      const total = opts.citations?.length ?? 0
      const validNums = nums.filter((n) => n <= total)

      if (validNums.length > 0 && opts.citations && opts.onCitationClick) {
        nodes.push(
          <span key={key} className="inline-flex items-baseline gap-0.5 align-baseline">
            {validNums.map((n, subIdx) => {
              const cite = opts.citations![n - 1]
              const pageLabel =
                cite.page_end && cite.page_start && cite.page_end > cite.page_start
                  ? `Tr. ${cite.page_start}-${cite.page_end}`
                  : `Tr. ${cite.page_number}`
              return (
                <button
                  key={`${key}-c-${subIdx}`}
                  type="button"
                  onClick={() => opts.onCitationClick!(n - 1)}
                  title={`${cite.title} (${pageLabel}) — Bấm để xem nguồn`}
                  className="mx-0.5 inline-flex h-[18px] min-w-[18px] -translate-y-[1px] cursor-pointer items-center justify-center rounded-full border border-brand-primary/30 bg-brand-primary/10 px-1 text-[10px] font-semibold leading-none text-brand-primary transition-colors hover:bg-brand-primary hover:text-white dark:border-sky-700/60 dark:bg-sky-950/70 dark:text-sky-300 dark:hover:bg-brand-primary dark:hover:text-white"
                >
                  {n}
                </button>
              )
            })}
          </span>
        )
      } else if (total === 0) {
        // While streaming before sources arrive, keep citation brackets intact
        nodes.push(match[0])
      }
      // When sources are known and citation index is out of range (e.g. fabricated [9]), suppress it
    } else if (match[11]) {
      // Italic (*text*)
      nodes.push(
        <em key={key} className="italic">
          {renderInline(match[12], opts, `${key}-em`)}
        </em>
      )
    }

    lastIndex = tokenRe.lastIndex
  }

  if (lastIndex < normalized.length) {
    nodes.push(normalized.slice(lastIndex))
  }

  return nodes
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes("|") || !trimmed.includes("-")) return false
  const cells = trimmed
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim())
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c))
}

function parseTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim())
}

function isHeading(line: string): boolean {
  return /^#{1,4}\s+/.test(line.trim())
}

function isUnorderedListItem(line: string): boolean {
  return /^\s*[-*•]\s+/.test(line)
}

function isOrderedListItem(line: string): boolean {
  return /^\s*\d+[.)]\s+/.test(line)
}

function isBlockquote(line: string): boolean {
  return /^\s*>\s?/.test(line)
}

function isHorizontalRule(line: string): boolean {
  return /^\s*(?:---+|\*\*\*+)\s*$/.test(line)
}

export function MarkdownContent({
  content,
  citations,
  onCitationClick,
}: MarkdownContentProps) {
  const opts = React.useMemo(
    () => ({ citations, onCitationClick }),
    [citations, onCitationClick]
  )

  const blocks = React.useMemo(() => {
    const lines = (content || "").replace(/\r\n/g, "\n").split("\n")
    const elements: React.ReactNode[] = []
    let i = 0
    let blockIdx = 0

    while (i < lines.length) {
      const line = lines[i]
      const trimmed = line.trim()

      if (!trimmed) {
        i++
        continue
      }

      const key = `blk-${blockIdx++}`

      // Horizontal rule
      if (isHorizontalRule(trimmed)) {
        elements.push(<hr key={key} className="my-3 border-border/60" />)
        i++
        continue
      }

      // Headings
      const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
      if (headingMatch) {
        const level = headingMatch[1].length
        const headingText = headingMatch[2]
        const headingClass =
          level <= 2
            ? "mt-3.5 mb-1.5 text-sm font-bold text-heading sm:text-[15px]"
            : "mt-3 mb-1 text-[13px] font-semibold text-heading sm:text-sm"
        elements.push(
          <h4 key={key} className={headingClass}>
            {renderInline(headingText, opts, key)}
          </h4>
        )
        i++
        continue
      }

      // GFM Table
      if (
        trimmed.includes("|") &&
        i + 1 < lines.length &&
        isTableSeparator(lines[i + 1])
      ) {
        const headers = parseTableRow(line)
        i += 2
        const rows: string[][] = []
        while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
          rows.push(parseTableRow(lines[i]))
          i++
        }
        elements.push(
          <div
            key={key}
            className="my-2.5 overflow-x-auto rounded-lg border border-border/80 bg-background/50"
          >
            <table className="w-full border-collapse text-left text-xs sm:text-[13px]">
              <thead>
                <tr className="border-b border-border bg-slate-50/80 dark:bg-slate-900/50">
                  {headers.map((h, hIdx) => (
                    <th
                      key={`${key}-th-${hIdx}`}
                      className="px-3 py-2 font-semibold text-heading"
                    >
                      {renderInline(h, opts, `${key}-th-${hIdx}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-border/50">
                {rows.map((row, rIdx) => (
                  <tr
                    key={`${key}-tr-${rIdx}`}
                    className="transition-colors hover:bg-slate-50/60 dark:hover:bg-slate-900/30"
                  >
                    {headers.map((_, cIdx) => (
                      <td
                        key={`${key}-td-${rIdx}-${cIdx}`}
                        className="px-3 py-2 align-top text-body"
                      >
                        {renderInline(row[cIdx] || "", opts, `${key}-td-${rIdx}-${cIdx}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
        continue
      }

      // Blockquote
      if (isBlockquote(line)) {
        const quoteLines: string[] = []
        while (i < lines.length && isBlockquote(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ""))
          i++
        }
        elements.push(
          <blockquote
            key={key}
            className="my-2 border-l-3 border-brand-primary/50 bg-brand-primary/5 px-3 py-2 text-xs leading-relaxed text-body italic sm:text-[13px]"
          >
            {renderInline(quoteLines.join(" "), opts, key)}
          </blockquote>
        )
        continue
      }

      // Lists (ordered or unordered, supporting nested sub-bullets)
      if (isOrderedListItem(line) || isUnorderedListItem(line)) {
        const ordered = isOrderedListItem(line)
        const items: Array<{ text: string; subItems: string[] }> = []

        while (i < lines.length) {
          const cur = lines[i]
          if (!cur.trim()) break
          const indent = cur.length - cur.trimStart().length

          if (indent >= 2 && items.length > 0 && (isUnorderedListItem(cur) || isOrderedListItem(cur))) {
            items[items.length - 1].subItems.push(
              cur.trim().replace(/^(?:[-*•]|\d+[.)])\s+/, "")
            )
            i++
            continue
          }

          if (ordered && isOrderedListItem(cur)) {
            items.push({ text: cur.trim().replace(/^\d+[.)]\s+/, ""), subItems: [] })
            i++
          } else if (!ordered && isUnorderedListItem(cur)) {
            items.push({ text: cur.trim().replace(/^[-*•]\s+/, ""), subItems: [] })
            i++
          } else if (ordered && isUnorderedListItem(cur) && items.length > 0) {
            // Sub-bullet directly under a numbered item without extra indentation
            items[items.length - 1].subItems.push(cur.trim().replace(/^[-*•]\s+/, ""))
            i++
          } else {
            break
          }
        }

        const ListTag = ordered ? "ol" : "ul"
        elements.push(
          <ListTag
            key={key}
            className={
              ordered
                ? "my-2 list-decimal space-y-1.5 pl-5 text-xs leading-relaxed text-body sm:text-sm"
                : "my-2 list-disc space-y-1.5 pl-5 text-xs leading-relaxed text-body sm:text-sm"
            }
          >
            {items.map((item, liIdx) => (
              <li key={`${key}-li-${liIdx}`} className="pl-0.5">
                <span>{renderInline(item.text, opts, `${key}-li-${liIdx}`)}</span>
                {item.subItems.length > 0 && (
                  <ul className="mt-1 list-disc space-y-1 pl-5 text-xs leading-relaxed text-body/90 sm:text-[13px]">
                    {item.subItems.map((sub, subIdx) => (
                      <li key={`${key}-li-${liIdx}-sub-${subIdx}`}>
                        {renderInline(sub, opts, `${key}-li-${liIdx}-sub-${subIdx}`)}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ListTag>
        )
        continue
      }

      // Paragraph: gather contiguous non-structural lines
      const paraLines: string[] = []
      while (
        i < lines.length &&
        lines[i].trim() !== "" &&
        !isHeading(lines[i]) &&
        !isOrderedListItem(lines[i]) &&
        !isUnorderedListItem(lines[i]) &&
        !isBlockquote(lines[i]) &&
        !isHorizontalRule(lines[i]) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        paraLines.push(lines[i].trim())
        i++
      }

      if (paraLines.length > 0) {
        elements.push(
          <p key={key} className="my-1.5 text-xs leading-relaxed text-body sm:text-sm">
            {renderInline(paraLines.join(" "), opts, key)}
          </p>
        )
      }
    }

    return elements
  }, [content, opts])

  return <div className="space-y-1 [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">{blocks}</div>
}
