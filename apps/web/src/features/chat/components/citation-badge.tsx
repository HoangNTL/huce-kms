"use client"

import * as React from "react"
import {
  AlertTriangle,
  ExternalLink,
  Loader2,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { toast } from "@/components/ui/sonner"
import { documentService } from "@/features/documents/services/document-service"
import type { Citation } from "../types"
import { extractCitedIndices, normalizeMathText } from "./markdown-content"

function formatPageLabel(citation: Citation): string {
  const start = citation.page_start ?? citation.page_number
  const end = citation.page_end ?? start
  if (!start) return ""
  return end > start ? `Tr. ${start}–${end}` : `Tr. ${start}`
}

function formatFullPageLabel(citation: Citation): string {
  const start = citation.page_start ?? citation.page_number
  const end = citation.page_end ?? start
  if (!start) return ""
  return end > start ? `Trang ${start}–${end}` : `Trang ${start}`
}

/**
 * Extract the most specific leaf heading (e.g. "Điều 4: Tiêu chuẩn xét...") from breadcrumb context.
 * Falls back to full cleaned breadcrumb when only 1 segment exists.
 */
function extractLeafSection(citation: Citation, short = false): string | null {
  const raw = (citation.context || "").trim()
  if (!raw) return null
  const parts = raw
    .split(/\s*[>›]\s*/)
    .map((p) => p.trim())
    .filter(Boolean)
  if (parts.length === 0) return null

  const normTitle = (citation.title || "").trim().toLowerCase()
  const filtered =
    parts.length > 1 && parts[0].toLowerCase() === normTitle ? parts.slice(1) : parts
  if (filtered.length === 0) return null

  const leaf = filtered[filtered.length - 1]
  if (!leaf || leaf.toLowerCase() === normTitle) return null

  if (short) {
    // Extract concise label like "Điều 4", "Phụ lục 5", "Mục 2", or first ~28 chars
    const shortMatch = leaf.match(/^(Điều\s+\d+|Phụ\s+lục\s+[IVXLCDM\d]+|Mục\s+\d+|Chương\s+[IVXLCDM\d]+)/i)
    if (shortMatch) return shortMatch[1]
    return leaf.length > 28 ? `${leaf.slice(0, 28)}…` : leaf
  }
  return leaf
}

interface CitationDetailModalProps {
  citation: Citation | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CitationDetailModal({
  citation,
  open,
  onOpenChange,
}: CitationDetailModalProps) {
  const [openingDoc, setOpeningDoc] = React.useState(false)

  if (!citation) return null

  const docTitle = citation.title || "Tài liệu HUCE"
  const fullPageLabel = formatFullPageLabel(citation)
  const leafSection = extractLeafSection(citation, false)
  const docNumber = citation.metadata?.doc_number
  const issuedDate = citation.metadata?.issued_date
  const isDeprecated = Boolean(citation.metadata?.is_deprecated)
  const fullPassage = normalizeMathText((citation.content || citation.snippet || "").trim())

  // Avoid repeating the article heading if the passage already starts with the same heading
  const firstLine = fullPassage.split("\n")[0]?.trim() || ""
  const normHeading = (s: string) => s.toLowerCase().replace(/[:.\-–—\s]+/g, " ").trim()
  const passageStartsWithSection =
    Boolean(leafSection) &&
    (normHeading(firstLine) === normHeading(leafSection!) ||
      normHeading(firstLine).startsWith(normHeading(leafSection!).slice(0, 20)))

  const metaParts = [
    docNumber ? `Số ${docNumber}` : null,
    issuedDate || null,
    fullPageLabel || null,
  ].filter(Boolean)

  const handleOpenOriginal = async () => {
    if (!citation.document_id || openingDoc) return
    setOpeningDoc(true)
    try {
      const { download_url } = await documentService.getDocumentDownloadUrl(citation.document_id)
      if (!download_url) {
        throw new Error("Không tìm thấy đường dẫn tài liệu gốc")
      }
      const startPage = citation.page_start ?? citation.page_number
      const targetUrl =
        startPage && download_url.toLowerCase().includes(".pdf")
          ? `${download_url}#page=${startPage}`
          : download_url
      window.open(targetUrl, "_blank", "noopener,noreferrer")
    } catch (err) {
      toast.error("Không thể mở tài liệu gốc", {
        description:
          err instanceof Error ? err.message : "Vui lòng thử lại sau.",
      })
    } finally {
      setOpeningDoc(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader className="space-y-1">
          <DialogTitle className="pr-6 text-[15px] leading-snug font-semibold text-heading">
            {docTitle}
          </DialogTitle>
          <DialogDescription className="sr-only">
            Trích dẫn từ {docTitle}
          </DialogDescription>
          {(metaParts.length > 0 || isDeprecated) && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
              <span>{metaParts.join(" · ")}</span>
              {isDeprecated && (
                <span className="inline-flex items-center gap-1 font-medium text-amber-700">
                  <AlertTriangle className="h-3 w-3" />
                  Hết hiệu lực
                </span>
              )}
            </div>
          )}
        </DialogHeader>

        <div className="space-y-3 pt-1">
          <div className="max-h-80 overflow-y-auto rounded-lg bg-slate-50/80 p-4 text-[13px] leading-relaxed text-body dark:bg-slate-900/50">
            {leafSection && !passageStartsWithSection && (
              <p className="mb-2 text-xs font-semibold text-heading">{leafSection}</p>
            )}
            <div className="whitespace-pre-line">{fullPassage}</div>
          </div>

          <div className="flex justify-end">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={handleOpenOriginal}
              disabled={openingDoc}
              className="gap-1.5 border-brand-primary/30 text-xs text-brand-primary hover:bg-brand-primary/5"
            >
              {openingDoc ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ExternalLink className="h-3.5 w-3.5" />
              )}
              <span>Xem file gốc</span>
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

interface CitationListProps {
  citations: Citation[]
  answerContent: string
  onSelectCitation: (index: number) => void
}

export function CitationList({
  citations,
  answerContent,
  onSelectCitation,
}: CitationListProps) {
  const [showExtra, setShowExtra] = React.useState(false)

  const citedIndices = React.useMemo(
    () => extractCitedIndices(answerContent, citations.length),
    [answerContent, citations.length]
  )

  const { primaryIndices, extraIndices } = React.useMemo(() => {
    const all = citations.map((_, i) => i)
    if (citedIndices.size > 0) {
      return {
        primaryIndices: all.filter((i) => citedIndices.has(i)),
        extraIndices: all.filter((i) => !citedIndices.has(i)),
      }
    }
    return {
      primaryIndices: all.slice(0, 2),
      extraIndices: all.slice(2),
    }
  }, [citations, citedIndices])

  if (citations.length === 0) return null

  const displayedIndices = showExtra
    ? [...primaryIndices, ...extraIndices]
    : primaryIndices

  return (
    <div className="flex flex-wrap items-center gap-1.5 border-t border-border/40 pt-2.5">
      <span className="mr-0.5 text-[11px] font-medium text-muted">Nguồn:</span>
      {displayedIndices.map((origIdx) => {
        const cite = citations[origIdx]
        const pageLabel = formatPageLabel(cite)
        const shortSection = extractLeafSection(cite, true)
        const isDeprecated = Boolean(cite.metadata?.is_deprecated)

        return (
          <button
            key={`${cite.document_id}-${cite.chunk_index}-${origIdx}`}
            type="button"
            onClick={() => onSelectCitation(origIdx)}
            title={`${cite.title}${shortSection ? ` — ${shortSection}` : ""}${pageLabel ? ` (${pageLabel})` : ""}`}
            className="group inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-full border border-border/80 bg-background/80 px-2.5 py-1 text-left text-[11px] transition-colors hover:border-brand-primary/40 hover:bg-brand-primary/[0.04]"
          >
            <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-brand-primary/10 text-[10px] font-semibold text-brand-primary group-hover:bg-brand-primary group-hover:text-white dark:bg-sky-950/70 dark:text-sky-300">
              {origIdx + 1}
            </span>
            <span className="max-w-[180px] truncate font-medium text-heading group-hover:text-brand-primary">
              {cite.title || "Tài liệu HUCE"}
            </span>
            {(shortSection || pageLabel) && (
              <span className="shrink-0 text-muted">
                · {[shortSection, pageLabel].filter(Boolean).join(", ")}
              </span>
            )}
            {isDeprecated && (
              <AlertTriangle className="h-3 w-3 shrink-0 text-amber-600" />
            )}
          </button>
        )
      })}

      {extraIndices.length > 0 && (
        <button
          type="button"
          onClick={() => setShowExtra((prev) => !prev)}
          className="cursor-pointer px-1.5 py-1 text-[11px] font-medium text-muted transition-colors hover:text-brand-primary"
        >
          {showExtra ? "Thu gọn" : `+${extraIndices.length} đoạn khác`}
        </button>
      )}
    </div>
  )
}
