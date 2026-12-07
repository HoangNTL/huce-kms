"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { ExternalLink, Search, Copy, Check, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Card } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { toast } from "@/components/ui/sonner"
import { formatBytes } from "@/lib/utils"
import { categoryService, type CategoryItem } from "@/features/categories"
import { crawlerService, type SessionDetailData, type SessionDetailItem } from "@/features/crawler"

interface SessionDetailPageProps {
  params: Promise<{ id: string }>
}

function formatCompactDate(dateStr?: string | null): string {
  if (!dateStr || dateStr === "—") return "—"
  try {
    const d = new Date(dateStr)
    if (isNaN(d.getTime())) return dateStr
    const time = d.toLocaleTimeString("vi-VN", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    })
    const date = d.toLocaleDateString("vi-VN", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    })
    return `${date} ${time}`
  } catch {
    return dateStr
  }
}

function getDomain(urlStr?: string): string {
  if (!urlStr) return ""
  try {
    const u = new URL(urlStr)
    return u.hostname
  } catch {
    return urlStr
  }
}

function truncateFilename(name: string, maxLen = 34): string {
  if (!name || name.length <= maxLen) return name
  const dotIdx = name.lastIndexOf(".")
  const ext = dotIdx > 0 ? name.slice(dotIdx) : ""
  const base = dotIdx > 0 ? name.slice(0, dotIdx) : name
  const keepFront = Math.floor((maxLen - ext.length - 3) * 0.6)
  const keepBack = Math.max(0, maxLen - ext.length - 3 - keepFront)
  return `${base.slice(0, keepFront)}...${base.slice(base.length - keepBack)}${ext}`
}

function cleanMarkdownBody(content?: string): string {
  if (!content) return ""
  // Strip duplicate crawler top metadata header block:
  // # Title \n - **Nguồn:** ... \n - **Ngày crawl:** ... \n ---
  const cleaned = content.replace(/^#\s+[^\n]+\n+(?:- \*\*[^\n]+\n+)*---\s*/, "").trim()
  return cleaned || content
}

function getSessionCategoryId(session: Record<string, unknown> | undefined): string {
  return typeof session?.category_id === "string" ? session.category_id : ""
}

function hasRobotsBlock(errors: string[] = []): boolean {
  return errors.some((error) => /robots\.txt policy/i.test(error))
}

function getRobotsBlockedUrl(error: string): string | null {
  const match = error.match(
    /Failed to download (?:pdf|image) '([^']+)': URL is disallowed by the site's robots\.txt policy\./i
  )
  if (!match) return null

  try {
    const url = new URL(match[1])
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : null
  } catch {
    return null
  }
}

function formatCrawlError(error: string): string {
  const blockedUrl = getRobotsBlockedUrl(error)
  if (blockedUrl) {
    return `Máy chủ ${getDomain(blockedUrl)} không cho phép crawler tải tệp theo robots.txt.`
  }
  return error
}

function getCrawlIssueLabel(status: string, errors: string[] = []): string {
  if (hasRobotsBlock(errors)) return "Tệp đính kèm bị chặn"
  if (status === "partial") return "Không tải được một số tệp"
  if (status === "failed") return "Thu thập thất bại"
  return "Cần kiểm tra"
}

function getMediaKey(kind: "document" | "image", name: string) {
  return `${kind}:${name}`
}

function getDefaultSelectedMedia(item: SessionDetailItem): string[] {
  return [
    ...item.pdfs.map((pdf) => getMediaKey("document", pdf.name)),
    ...item.images
      .filter((image) => image.is_scan !== false)
      .map((image) => getMediaKey("image", image.name)),
  ]
}

export default function SessionDetailPage({ params }: SessionDetailPageProps) {
  const router = useRouter()
  const resolvedParams = React.use(params)
  const sessionId = decodeURIComponent(resolvedParams.id)

  const [data, setData] = React.useState<SessionDetailData | null>(null)
  const [categories, setCategories] = React.useState<CategoryItem[]>([])
  const [selectedCategoryId, setSelectedCategoryId] = React.useState<string>("")
  const [isLoading, setIsLoading] = React.useState(true)
  const [isIngestingItem, setIsIngestingItem] = React.useState(false)
  const [isCancelling, setIsCancelling] = React.useState(false)
  const [isResuming, setIsResuming] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [selectedMediaByPageHash, setSelectedMediaByPageHash] = React.useState<
    Record<string, string[]>
  >({})

  const [searchQuery, setSearchQuery] = React.useState("")
  const [filterMode, setFilterMode] = React.useState<
    "ALL" | "INGESTED" | "PDF" | "IMAGE" | "FAILED"
  >("ALL")
  const [selectedIdx, setSelectedIdx] = React.useState(0)
  const [detailTab, setDetailTab] = React.useState<string>("markdown")

  // Load session data
  React.useEffect(() => {
    let ignore = false

    crawlerService
      .getSessionDetails(sessionId)
      .then((res) => {
        if (!ignore) {
          setData(res)
          setSelectedCategoryId(getSessionCategoryId(res.session))
          setIsLoading(false)
        }
      })
      .catch((err) => {
        if (!ignore) {
          toast.error("Không thể tải chi tiết phiên thu thập", {
            description: err instanceof Error ? err.message : "Vui lòng thử lại sau.",
          })
          setIsLoading(false)
        }
      })

    return () => {
      ignore = true
    }
  }, [sessionId])

  // Periodic polling if session is in progress
  React.useEffect(() => {
    const sessionStatus = String(data?.session?.status || "").toLowerCase()
    const ingestionStatus = String(data?.session?.ingestion_status || "").toLowerCase()
    const isCrawling = sessionStatus === "in_progress" || sessionStatus === "pending"
    if (!isCrawling && ingestionStatus !== "in_progress") return

    let isFinished = false
    let intervalId: NodeJS.Timeout | null = null

    const stopPolling = () => {
      isFinished = true
      if (intervalId) {
        clearInterval(intervalId)
        intervalId = null
      }
    }

    const poll = async () => {
      if (isFinished) return
      try {
        const res = await crawlerService.getSessionDetails(sessionId)
        if (isFinished) return
        setData(res)
        const updatedStatus = String(res.session?.status || "").toLowerCase()
        const updatedIngestionStatus = String(res.session?.ingestion_status || "").toLowerCase()
        if (
          updatedStatus !== "in_progress" &&
          updatedStatus !== "pending" &&
          updatedIngestionStatus !== "in_progress"
        ) {
          stopPolling()
        }
      } catch {
        // tolerate network blip
      }
    }

    intervalId = setInterval(poll, 2500)

    return () => {
      stopPolling()
    }
  }, [sessionId, data?.session?.status, data?.session?.ingestion_status])

  // Cancel running session handler
  const handleCancelSession = async () => {
    if (isCancelling) return
    setIsCancelling(true)
    try {
      await crawlerService.cancelSession(sessionId)
      toast.info("Đã gửi tín hiệu hủy phiên thu thập.")
      const res = await crawlerService.getSessionDetails(sessionId)
      setData(res)
    } catch (err) {
      toast.error("Hủy phiên thu thập thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setIsCancelling(false)
    }
  }

  // Load categories
  React.useEffect(() => {
    categoryService
      .getCategories()
      .then((cats) => setCategories(cats || []))
      .catch(() => {
        // Fallback silently if category service is unavailable
      })
  }, [])

  const handleResumeSession = async () => {
    if (isResuming) return
    setIsResuming(true)
    try {
      const response = await crawlerService.resumeSession(sessionId)
      toast.success("Đã tiếp tục các liên kết chưa hoàn tất.", {
        description: `Mã phiên mới: ${response.session_id}`,
      })
      router.push(`/admin/crawler/sessions/${encodeURIComponent(response.session_id)}`)
    } catch (err) {
      toast.error("Không thể tiếp tục phiên thu thập", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setIsResuming(false)
    }
  }

  // Ingest single selected item
  const handleIngestSingleItem = async (item: SessionDetailItem) => {
    const pageHash = item.page_hash
    if (!pageHash || isIngestingItem) return
    setIsIngestingItem(true)
    try {
      const selectedKeys = new Set(
        selectedMediaByPageHash[pageHash] ?? getDefaultSelectedMedia(item)
      )
      const response = await crawlerService.ingest({
        page_hash: pageHash,
        category_id: selectedCategoryId || undefined,
        auto_publish: true,
        selected_media: [
          ...item.pdfs
            .filter((pdf) => selectedKeys.has(getMediaKey("document", pdf.name)))
            .map((pdf) => ({ kind: "document" as const, file_name: pdf.name })),
          ...item.images
            .filter((image) => selectedKeys.has(getMediaKey("image", image.name)))
            .map((image) => ({ kind: "image" as const, file_name: image.name })),
        ],
      })
      if (response.ingested === true) {
        toast.success("Đã lưu bài viết thành tài liệu và bật tìm kiếm AI")
      } else {
        const reason = response.results?.find((result) => result.error)?.error
        toast.warning("Không có tài liệu nào được lưu", {
          description: reason ?? "Nội dung thu thập chưa đủ điều kiện để tạo tài liệu.",
        })
      }
      const res = await crawlerService.getSessionDetails(sessionId)
      setData(res)
    } catch (err) {
      toast.error("Lưu bài viết thất bại", {
        description: err instanceof Error ? err.message : "Đã có lỗi xảy ra.",
      })
    } finally {
      setIsIngestingItem(false)
    }
  }

  // Filtered items
  const filteredItems = React.useMemo(() => {
    if (!data?.items) return []
    return data.items.filter((item: SessionDetailItem) => {
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase()
        const matchesTitle = item.title.toLowerCase().includes(q)
        const matchesUrl = item.url.toLowerCase().includes(q)
        if (!matchesTitle && !matchesUrl) return false
      }

      if (filterMode === "INGESTED") return Boolean(item.is_ingested)
      if (filterMode === "PDF") return item.pdf_count > 0
      if (filterMode === "IMAGE") return item.image_count > 0
      if (filterMode === "FAILED") return item.status !== "success"
      return true
    })
  }, [data, searchQuery, filterMode])

  // Current selected item
  const selectedItem = filteredItems[selectedIdx] ?? filteredItems[0] ?? null
  const effectiveDetailTab =
    (detailTab === "pdfs" && (!selectedItem || selectedItem.pdf_count === 0)) ||
    (detailTab === "images" && (!selectedItem || selectedItem.image_count === 0))
      ? "markdown"
      : detailTab
  const selectedMediaKeys = selectedItem?.page_hash
    ? (selectedMediaByPageHash[selectedItem.page_hash] ?? getDefaultSelectedMedia(selectedItem))
    : []
  const selectedMediaSet = new Set(selectedMediaKeys)

  const toggleSelectedMedia = (
    item: SessionDetailItem,
    kind: "document" | "image",
    fileName: string,
    checked: boolean
  ) => {
    const pageHash = item.page_hash
    if (!pageHash) return
    setSelectedMediaByPageHash((current) => {
      const next = new Set(current[pageHash] ?? getDefaultSelectedMedia(item))
      const key = getMediaKey(kind, fileName)
      if (checked) next.add(key)
      else next.delete(key)
      return { ...current, [pageHash]: [...next] }
    })
  }

  // Copy markdown handler
  const handleCopyMarkdown = () => {
    if (!selectedItem?.markdown_content) return
    navigator.clipboard.writeText(cleanMarkdownBody(selectedItem.markdown_content))
    setCopied(true)
    toast.success("Đã sao chép nội dung văn bản")
    setTimeout(() => setCopied(false), 2000)
  }

  // Aggregate stats
  const totalItems = data?.items?.length || 0
  const ingestedCount = data?.items?.filter((i) => i.is_ingested).length || 0
  const pdfItemsCount = data?.items?.filter((i) => i.pdf_count > 0).length || 0
  const imageItemsCount = data?.items?.filter((i) => i.image_count > 0).length || 0
  const failedItemsCount = data?.items?.filter((i) => i.status !== "success").length || 0
  const sessionStartTime = String(data?.session?.started_at || data?.session?.created_at || "")
  const sessionStatus = String(data?.session?.status || "completed").toLowerCase()
  const ingestionStatus = String(data?.session?.ingestion_status || "not_requested").toLowerCase()
  const ingestionError = String(data?.session?.ingestion_error || "")
  const isResumable = data?.session?.resumable === true
  const totalUrls = Number(data?.session?.total_urls || totalItems)
  const completedUrls = Number(data?.session?.completed_urls || totalItems)
  const isRunning = sessionStatus === "in_progress" || sessionStatus === "pending"

  if (isLoading) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div className="space-y-1">
            <Skeleton className="h-6 w-56" />
            <Skeleton className="h-4 w-40" />
          </div>
          <Skeleton className="h-8 w-24 rounded-lg" />
        </div>
        <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-5">
            <Skeleton className="h-9 w-full rounded-lg" />
            <div className="flex gap-2">
              <Skeleton className="h-7 w-16 rounded-md" />
              <Skeleton className="h-7 w-16 rounded-md" />
            </div>
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-16 w-full rounded-xl" />
            ))}
          </div>
          <div className="space-y-4 lg:col-span-7">
            <Skeleton className="h-64 w-full rounded-2xl" />
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-4">
      {/* 1. Header Bar: Clean, Unified & Professional */}
      <div className="flex flex-col gap-2 border-b border-border/60 pb-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
                Phiên <span className="font-mono text-brand-primary">{sessionId}</span>
              </h1>
              {isRunning ? (
                <Badge
                  variant="outline"
                  className="inline-flex items-center gap-1.5 border-blue-200 bg-blue-50 font-medium text-blue-700"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-blue-600" />
                  <span>
                    Đang chạy ({completedUrls}/{totalUrls})
                  </span>
                </Badge>
              ) : sessionStatus === "completed" ? (
                <Badge
                  variant="outline"
                  className="border-emerald-200 bg-emerald-50 font-medium text-emerald-700"
                >
                  Hoàn thành
                </Badge>
              ) : sessionStatus === "cancelled" ? (
                <Badge
                  variant="outline"
                  className="border-slate-200 bg-slate-100 font-medium text-slate-600"
                >
                  Đã hủy
                </Badge>
              ) : sessionStatus === "interrupted" ? (
                <Badge
                  variant="outline"
                  className="border-amber-200 bg-amber-50 font-medium text-amber-700"
                >
                  Bị gián đoạn
                </Badge>
              ) : (
                <Badge
                  variant="outline"
                  className="border-rose-200 bg-rose-50 font-medium text-rose-700"
                >
                  Thất bại
                </Badge>
              )}
            </div>
            <p className="mt-0.5 text-xs text-muted">
              {formatCompactDate(sessionStartTime)} · {totalItems} kết quả ·{" "}
              {ingestedCount > 0 ? `Đã lưu ${ingestedCount}/${totalItems}` : "Chưa lưu vào kho"}
            </p>
            {ingestionError &&
              (ingestionStatus === "failed" || ingestionStatus === "interrupted") && (
                <p className="mt-1 text-xs text-rose-600" role="status">
                  Lưu kho chưa hoàn tất: {ingestionError}
                </p>
              )}
          </div>

          <div className="flex items-center gap-2">
            {!isRunning && isResumable && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleResumeSession}
                disabled={isResuming}
                loading={isResuming}
                className="gap-1.5 border-amber-200 text-xs text-amber-800 hover:bg-amber-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>Tiếp tục phiên</span>
              </Button>
            )}
            {isRunning && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleCancelSession}
                disabled={isCancelling}
                loading={isCancelling}
                className="border-rose-200 px-3 text-xs text-rose-600 shadow-xs hover:bg-rose-50 hover:text-rose-700"
              >
                <span>Hủy phiên</span>
              </Button>
            )}
          </div>
        </div>

        {isRunning && totalUrls > 0 && (
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
            <div
              className="h-1.5 rounded-full bg-brand-primary transition-all duration-300"
              style={{
                width: `${Math.min(100, Math.round((completedUrls / totalUrls) * 100))}%`,
              }}
            />
          </div>
        )}
      </div>

      {/* 2. Main Master - Detail Layout */}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
        {/* Left Column (Master: List of Articles) */}
        <div className="space-y-3 lg:col-span-5">
          {/* Search bar */}
          <div className="relative">
            <Search className="absolute top-2.5 left-3 h-4 w-4 text-muted" />
            <Input
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value)
                setSelectedIdx(0)
              }}
              placeholder="Tìm kiếm theo tiêu đề, liên kết..."
              className="h-9 bg-surface pl-9 text-xs"
            />
          </div>

          {/* Clean Segmented Filter Tabs */}
          <div className="flex w-fit items-center gap-1 rounded-lg bg-slate-100 p-1 text-xs dark:bg-slate-800">
            <button
              type="button"
              onClick={() => {
                setFilterMode("ALL")
                setSelectedIdx(0)
              }}
              className={`cursor-pointer rounded-md px-3 py-1 font-medium transition-all ${
                filterMode === "ALL"
                  ? "bg-white font-semibold text-heading shadow-2xs dark:bg-slate-900"
                  : "text-muted hover:text-heading"
              }`}
            >
              Tất cả ({totalItems})
            </button>

            {ingestedCount > 0 && ingestedCount < totalItems && (
              <button
                type="button"
                onClick={() => {
                  setFilterMode("INGESTED")
                  setSelectedIdx(0)
                }}
                className={`cursor-pointer rounded-md px-3 py-1 font-medium transition-all ${
                  filterMode === "INGESTED"
                    ? "bg-white font-semibold text-heading shadow-2xs dark:bg-slate-900"
                    : "text-muted hover:text-heading"
                }`}
              >
                Đã lưu ({ingestedCount})
              </button>
            )}

            {pdfItemsCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  setFilterMode("PDF")
                  setSelectedIdx(0)
                }}
                className={`cursor-pointer rounded-md px-3 py-1 font-medium transition-all ${
                  filterMode === "PDF"
                    ? "bg-white font-semibold text-heading shadow-2xs dark:bg-slate-900"
                    : "text-muted hover:text-heading"
                }`}
              >
                Có PDF ({pdfItemsCount})
              </button>
            )}

            {imageItemsCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  setFilterMode("IMAGE")
                  setSelectedIdx(0)
                }}
                className={`cursor-pointer rounded-md px-3 py-1 font-medium transition-all ${
                  filterMode === "IMAGE"
                    ? "bg-white font-semibold text-heading shadow-2xs dark:bg-slate-900"
                    : "text-muted hover:text-heading"
                }`}
              >
                Có ảnh ({imageItemsCount})
              </button>
            )}

            {failedItemsCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  setFilterMode("FAILED")
                  setSelectedIdx(0)
                }}
                className={`cursor-pointer rounded-md px-3 py-1 font-medium transition-all ${
                  filterMode === "FAILED"
                    ? "bg-white font-semibold text-rose-600 shadow-2xs dark:bg-slate-900"
                    : "text-rose-600/80 hover:text-rose-700"
                }`}
              >
                Có lỗi ({failedItemsCount})
              </button>
            )}
          </div>

          {/* Cards List: Clean & Compact Specification */}
          <div className="max-h-[calc(100vh-210px)] space-y-2 overflow-y-auto pr-1">
            {filteredItems.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border p-8 text-center text-xs text-muted">
                Không tìm thấy bài viết nào phù hợp.
              </div>
            ) : (
              filteredItems.map((item, idx) => {
                const isSelected = selectedItem === item
                const isSuccess = item.status === "success"
                const isRobotsBlocked = hasRobotsBlock(item.errors)

                return (
                  <div
                    key={idx}
                    onClick={() => setSelectedIdx(idx)}
                    className={`cursor-pointer rounded-xl border p-3 transition-all ${
                      isSelected
                        ? "border-brand-primary bg-brand-primary/5 shadow-xs ring-1 ring-brand-primary/30"
                        : "border-border/70 bg-surface hover:border-border hover:bg-muted/40"
                    }`}
                  >
                    <div className="space-y-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="line-clamp-2 flex-1 text-xs leading-snug font-semibold text-heading">
                          {item.title || item.url}
                        </h3>
                        {!isSuccess && (
                          <span
                            className={`shrink-0 rounded border px-1.5 py-0.5 text-3xs font-semibold ${
                              item.status === "failed"
                                ? "border-rose-200 bg-rose-50 text-rose-600"
                                : "border-amber-200 bg-amber-50 text-amber-700"
                            }`}
                            title={getCrawlIssueLabel(item.status, item.errors)}
                          >
                            {isRobotsBlocked
                              ? "Bị chặn"
                              : item.status === "partial"
                                ? "Thiếu tệp"
                                : "Thất bại"}
                          </span>
                        )}
                      </div>

                      {/* Bottom row: domain + clean meta tags */}
                      <div className="flex items-center justify-between pt-0.5 text-2xs text-muted">
                        <span
                          className="max-w-[140px] truncate font-mono text-slate-500"
                          title={item.url}
                        >
                          {getDomain(item.url)}
                        </span>

                        <div className="flex shrink-0 items-center gap-1.5">
                          {item.pdf_count > 0 && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-2xs font-medium text-slate-600 dark:bg-slate-800">
                              {item.pdf_count} PDF
                            </span>
                          )}
                          {item.image_count > 0 && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-2xs font-medium text-slate-600 dark:bg-slate-800">
                              {item.image_count} ảnh
                            </span>
                          )}
                          {item.is_ingested && (
                            <span className="rounded border border-emerald-200/80 bg-emerald-50 px-1.5 py-0.5 text-2xs font-medium text-emerald-700">
                              Có tài liệu
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </div>

        {/* Right Column (Detail: Inspector Panel & Ingestion Action) */}
        <div className="lg:col-span-7">
          {selectedItem ? (
            <Card className="overflow-hidden rounded-2xl border border-border bg-surface shadow-xs">
              {/* Header: Title, clean domain link, and action row */}
              <div className="space-y-3 border-b border-border/70 p-4">
                <div>
                  <h2 className="text-base leading-snug font-bold text-heading">
                    {selectedItem.title || selectedItem.url}
                  </h2>
                  <div className="mt-1 flex items-center gap-2 text-xs text-muted">
                    <a
                      href={selectedItem.url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-mono text-xs text-slate-500 hover:text-brand-primary"
                      title={selectedItem.url}
                    >
                      <span>{getDomain(selectedItem.url)}</span>
                      <ExternalLink className="h-3 w-3" />
                    </a>
                    {selectedItem.status !== "success" && (
                      <span
                        className={
                          selectedItem.status === "failed"
                            ? "font-medium text-rose-600"
                            : "font-medium text-amber-700"
                        }
                      >
                        • {getCrawlIssueLabel(selectedItem.status, selectedItem.errors)}
                      </span>
                    )}
                  </div>
                </div>
                {selectedItem.errors?.length > 0 && (
                  <details
                    className={`rounded-lg border px-3 py-2 text-xs ${
                      selectedItem.status === "failed"
                        ? "border-rose-200 bg-rose-50/70 text-rose-800"
                        : "border-amber-200 bg-amber-50/70 text-amber-900"
                    }`}
                  >
                    <summary className="cursor-pointer font-semibold">
                      {hasRobotsBlock(selectedItem.errors)
                        ? "Tệp bị chặn theo robots.txt"
                        : `Chi tiết lỗi (${selectedItem.errors.length})`}
                    </summary>
                    <ul className="mt-2 list-disc space-y-2 pl-4">
                      {selectedItem.errors.map((error, index) => {
                        const blockedUrl = getRobotsBlockedUrl(error)
                        return (
                          <li key={`${index}-${error}`} className="break-words">
                            <p>{formatCrawlError(error)}</p>
                            {blockedUrl && (
                              <a
                                href={blockedUrl}
                                target="_blank"
                                rel="noreferrer"
                                className="mt-1 inline-flex items-center gap-1 font-medium text-brand-primary hover:underline"
                              >
                                Mở liên kết tệp nếu bạn có quyền truy cập
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            )}
                          </li>
                        )
                      })}
                    </ul>
                  </details>
                )}

                {/* Action row: Category + "Lưu bài này" */}
                <div className="flex flex-col justify-between gap-3 border-t border-border/50 pt-2.5 sm:flex-row sm:items-center">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="shrink-0 text-xs text-muted">Danh mục:</span>
                    <select
                      value={selectedCategoryId}
                      onChange={(e) => setSelectedCategoryId(e.target.value)}
                      disabled={selectedItem.is_ingested}
                      className="h-8 rounded-lg border border-border bg-white px-2.5 text-xs text-heading focus:border-brand-primary focus:outline-none dark:bg-slate-900"
                    >
                      <option value="">Chưa phân loại</option>
                      {categories.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    {selectedItem.is_ingested ? (
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-600">
                        <Check className="h-4 w-4" />
                        <span>Có tài liệu trong kho</span>
                      </span>
                    ) : (
                      <Button
                        variant="default"
                        size="sm"
                        onClick={() => handleIngestSingleItem(selectedItem)}
                        loading={isIngestingItem}
                        disabled={!selectedItem.page_hash}
                        className="bg-brand-primary text-xs font-semibold text-white shadow-xs hover:bg-brand-primary/90"
                      >
                        <span>Lưu bài này</span>
                      </Button>
                    )}
                  </div>
                </div>
              </div>

              {/* Inspection Tabs: Dynamic (hide tabs with 0 count) */}
              <div className="w-full p-4 pt-3">
                <p className="mb-2 text-2xs text-muted">
                  Đầu ra: Markdown · {selectedItem.pdf_count} PDF · {selectedItem.image_count} ảnh.
                  Tệp tải được chọn sẵn; bỏ chọn tệp không cần trước khi lưu.
                </p>
                <Tabs
                  value={effectiveDetailTab}
                  onValueChange={setDetailTab}
                  className="flex w-full flex-col gap-3"
                >
                  <div className="flex items-center justify-between border-b border-border pb-2.5">
                    <TabsList className="bg-slate-100 p-1 dark:bg-slate-800">
                      <TabsTrigger value="markdown" className="px-3 py-1 text-xs font-medium">
                        Markdown
                      </TabsTrigger>
                      {selectedItem.pdf_count > 0 && (
                        <TabsTrigger value="pdfs" className="px-3 py-1 text-xs font-medium">
                          PDF ({selectedItem.pdf_count})
                        </TabsTrigger>
                      )}
                      {selectedItem.image_count > 0 && (
                        <TabsTrigger value="images" className="px-3 py-1 text-xs font-medium">
                          Ảnh ({selectedItem.image_count})
                        </TabsTrigger>
                      )}
                    </TabsList>

                    {effectiveDetailTab === "markdown" && selectedItem.markdown_content && (
                      <Button
                        variant="outline"
                        size="xs"
                        onClick={handleCopyMarkdown}
                        className="gap-1 text-xs"
                      >
                        {copied ? (
                          <Check className="h-3 w-3 text-emerald-600" />
                        ) : (
                          <Copy className="h-3 w-3" />
                        )}
                        <span>{copied ? "Đã chép" : "Sao chép"}</span>
                      </Button>
                    )}
                  </div>

                  {/* Tab 1: Markdown Content */}
                  <TabsContent value="markdown" className="w-full">
                    {selectedItem.markdown_content ? (
                      <>
                        {!selectedItem.is_meaningful_markdown &&
                          selectedItem.pdf_count === 0 &&
                          selectedItem.image_count === 0 && (
                            <p className="mb-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                              Nội dung này chủ yếu là thông tin ngắn hoặc liên kết, chưa có tài liệu
                              hay ảnh tải về.
                            </p>
                          )}
                        <div className="max-h-[550px] overflow-y-auto rounded-xl border border-border bg-muted/40 p-4">
                          <pre className="font-mono text-xs leading-relaxed break-words whitespace-pre-wrap text-slate-800 dark:text-slate-200">
                            {cleanMarkdownBody(selectedItem.markdown_content)}
                          </pre>
                        </div>
                      </>
                    ) : (
                      <div className="rounded-xl border border-dashed border-border p-12 text-center text-xs text-muted">
                        Không có nội dung văn bản.
                      </div>
                    )}
                  </TabsContent>

                  {/* Tab 2: Attached PDFs */}
                  {selectedItem.pdf_count > 0 && (
                    <TabsContent value="pdfs" className="w-full space-y-2">
                      <div className="grid grid-cols-1 gap-2">
                        {selectedItem.pdfs.map((pdf, pIdx) => {
                          const fullUrl = pdf.url ? crawlerService.getMediaUrl(pdf.url) : null

                          return (
                            <div
                              key={pIdx}
                              className="flex items-center justify-between gap-3 rounded-xl border border-border bg-white p-3 transition-colors hover:border-slate-300 dark:bg-slate-900"
                            >
                              <label className="flex min-w-0 cursor-pointer items-center gap-2.5">
                                <input
                                  type="checkbox"
                                  checked={selectedMediaSet.has(getMediaKey("document", pdf.name))}
                                  disabled={isIngestingItem || selectedItem.is_ingested}
                                  onChange={(event) =>
                                    toggleSelectedMedia(
                                      selectedItem,
                                      "document",
                                      pdf.name,
                                      event.target.checked
                                    )
                                  }
                                  className="rounded border-border text-brand-primary"
                                />
                                <span className="shrink-0 rounded border border-rose-200/70 bg-rose-50 px-1.5 py-0.5 text-2xs font-bold text-rose-600">
                                  {pdf.name.split(".").pop()?.toUpperCase() || "TỆP"}
                                </span>
                                <div className="min-w-0">
                                  <p
                                    className="truncate text-xs font-medium text-heading"
                                    title={pdf.name}
                                  >
                                    {truncateFilename(pdf.name, 36)}
                                  </p>
                                  <span className="text-2xs text-muted">
                                    {formatBytes(pdf.size)}
                                  </span>
                                </div>
                              </label>

                              <div className="flex shrink-0 items-center gap-2">
                                {fullUrl && (
                                  <a href={fullUrl} target="_blank" rel="noreferrer">
                                    <Button variant="outline" size="xs" className="gap-1.5 text-xs">
                                      <span>Xem tệp PDF</span>
                                      <ExternalLink className="h-3 w-3 text-muted" />
                                    </Button>
                                  </a>
                                )}
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    </TabsContent>
                  )}

                  {/* Tab 3: Crawled Images (Document Scans) */}
                  {selectedItem.image_count > 0 && (
                    <TabsContent value="images" className="w-full space-y-3">
                      <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
                        {selectedItem.images.map((img, iIdx) => {
                          const fullUrl = img.url ? crawlerService.getMediaUrl(img.url) : null
                          const pageLabel =
                            selectedItem.image_count > 1 ? `Trang ${iIdx + 1}` : "Tài liệu scan"

                          return (
                            <div
                              key={iIdx}
                              className="space-y-2.5 rounded-xl border border-border bg-white p-3 transition-colors hover:border-slate-300 dark:bg-slate-900"
                            >
                              <div className="flex items-start justify-between gap-2 text-xs">
                                <label className="flex min-w-0 cursor-pointer items-start gap-2">
                                  <input
                                    type="checkbox"
                                    checked={selectedMediaSet.has(getMediaKey("image", img.name))}
                                    disabled={isIngestingItem || selectedItem.is_ingested}
                                    onChange={(event) =>
                                      toggleSelectedMedia(
                                        selectedItem,
                                        "image",
                                        img.name,
                                        event.target.checked
                                      )
                                    }
                                    className="mt-0.5 rounded border-border text-brand-primary"
                                  />
                                  <span className="min-w-0">
                                    <span
                                      className="block truncate font-semibold text-heading"
                                      title={img.name}
                                    >
                                      {img.name || pageLabel}
                                    </span>
                                    <span className="text-2xs text-muted">
                                      {img.is_scan
                                        ? "Có thể là bản scan · thử OCR"
                                        : "Ảnh minh họa · bỏ chọn mặc định"}
                                      {" · "}
                                      {formatBytes(img.size)}
                                    </span>
                                  </span>
                                </label>
                                {fullUrl && (
                                  <a
                                    href={fullUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="inline-flex shrink-0 items-center gap-1 text-2xs font-medium text-brand-primary hover:underline"
                                  >
                                    <span>Xem ảnh gốc</span>
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                )}
                              </div>

                              {/* Document Sheet Preview: clean, non-scrollable, fit-height paper look */}
                              {fullUrl ? (
                                <div className="flex items-center justify-center rounded-lg border border-slate-200/90 bg-slate-50/60 p-2 dark:border-slate-800 dark:bg-slate-950/40">
                                  <div className="flex w-full items-center justify-center rounded bg-white p-1 shadow-2xs dark:bg-slate-900">
                                    {/* eslint-disable-next-line @next/next/no-img-element */}
                                    <img
                                      src={fullUrl}
                                      alt={img.name}
                                      className="mx-auto max-h-[500px] w-auto max-w-full object-contain"
                                    />
                                  </div>
                                </div>
                              ) : (
                                <div className="flex h-40 items-center justify-center rounded-lg bg-muted/50 text-xs text-muted">
                                  Không thể tải ảnh
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    </TabsContent>
                  )}
                </Tabs>
              </div>
            </Card>
          ) : (
            <div className="rounded-2xl border border-dashed border-border p-16 text-center text-xs text-muted">
              Chọn một bài viết ở danh sách bên trái để kiểm tra chi tiết.
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
