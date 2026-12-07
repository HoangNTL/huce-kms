"use client"

import * as React from "react"
import Link from "next/link"
import { ArrowRight, ArrowUpRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select"
import { toast } from "@/components/ui/sonner"
import { crawlerService, type CrawlDirectResult } from "@/features/crawler"
import type { CategoryItem } from "@/features/categories"

function getMediaKey(kind: "document" | "image", name: string) {
  return `${kind}:${name}`
}

function summarizeDownloadErrors(errorMessage: string) {
  const errors = errorMessage
    .split(/;\s*(?=Failed to download )/)
    .map((error) => error.trim())
    .filter(Boolean)
  const imageCount = errors.filter((error) => /^Failed to download image\b/i.test(error)).length
  const pdfCount = errors.filter((error) => /^Failed to download pdf\b/i.test(error)).length
  const otherCount = errors.length - imageCount - pdfCount
  const fileLabel =
    [
      imageCount > 0 ? `${imageCount} ảnh` : "",
      pdfCount > 0 ? `${pdfCount} PDF` : "",
      otherCount > 0 ? `${otherCount} tệp` : "",
    ]
      .filter(Boolean)
      .join(", ") || `${errors.length} tệp`
  const blockedHosts = Array.from(
    new Set(
      errors.flatMap((error) => {
        const host = error.match(/Domain '([^']+)' is not in allowed domains/)?.[1]
        return host ? [host] : []
      })
    )
  )
  const allDomainBlocked =
    errors.length > 0 &&
    blockedHosts.length > 0 &&
    errors.every((error) => error.includes("is not in allowed domains"))
  const allRobotsBlocked =
    errors.length > 0 && errors.every((error) => error.includes("robots.txt policy"))

  let message = `${fileLabel} không tải được.`
  if (allDomainBlocked) {
    message = `${fileLabel} bị từ chối vì tên miền ${blockedHosts.join(", ")} chưa được cho phép.`
  } else if (allRobotsBlocked) {
    message = `${fileLabel} bị chặn bởi robots.txt của nguồn.`
  }

  const details = errors.map((error) => {
    const match = error.match(/^Failed to download (image|pdf|file) '([^']+)':\s*(.*)$/i)
    if (!match) return error

    const [, type, url, reason] = match
    const fileType =
      type.toLowerCase() === "image" ? "Ảnh" : type.toLowerCase() === "pdf" ? "PDF" : "Tệp"
    const blockedHost = reason.match(/Domain '([^']+)' is not in allowed domains/)?.[1]
    const shortReason = blockedHost
      ? `tên miền ${blockedHost} chưa được cho phép`
      : reason.includes("robots.txt policy")
        ? "bị chặn bởi robots.txt"
        : reason

    return `${fileType}: ${url} — ${shortReason}`
  })

  return { message, details }
}

interface DirectCrawlTabProps {
  categories: CategoryItem[]
}

export function DirectCrawlTab({ categories }: DirectCrawlTabProps) {
  const [directUrl, setDirectUrl] = React.useState("")
  const [selectedCategoryId, setSelectedCategoryId] = React.useState<string>("NONE")
  const [isCrawlingDirect, setIsCrawlingDirect] = React.useState(false)
  const [isSavingDirect, setIsSavingDirect] = React.useState(false)
  const [directResult, setDirectResult] = React.useState<CrawlDirectResult | null>(null)
  const [selectedMedia, setSelectedMedia] = React.useState<Set<string>>(new Set())

  const handleDirectCrawl = async (e: React.SubmitEvent<HTMLFormElement>) => {
    e.preventDefault()
    const trimmed = directUrl.trim()
    if (!trimmed) {
      toast.error("Vui lòng nhập địa chỉ URL bài viết cần thu thập")
      return
    }

    setIsCrawlingDirect(true)
    setDirectResult(null)
    setSelectedMedia(new Set())
    try {
      const res = await crawlerService.crawlDirect({
        url: trimmed,
        category_id: selectedCategoryId !== "NONE" ? selectedCategoryId : undefined,
      })
      setDirectResult(res)
      setSelectedMedia(
        new Set([
          ...res.pdfs.map((pdf) => getMediaKey("document", pdf.name)),
          ...res.images.map((image) => getMediaKey("image", image.name)),
        ])
      )
      if (res.status === "partial") {
        const summary = res.error_message
          ? summarizeDownloadErrors(res.error_message).message
          : "Một số tệp đính kèm chưa tải được."
        toast.warning("Đã thu thập trang nhưng có tệp đính kèm chưa tải được", {
          description: summary,
        })
      } else {
        toast.success("Thu thập liên kết thành công")
      }
    } catch (err) {
      toast.error("Thu thập thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng kiểm tra lại URL.",
      })
    } finally {
      setIsCrawlingDirect(false)
    }
  }

  const handleSaveReviewedResult = async () => {
    if (!directResult?.page_hash || isSavingDirect) return

    setIsSavingDirect(true)
    try {
      const response = await crawlerService.ingest({
        page_hash: directResult.page_hash,
        category_id: selectedCategoryId !== "NONE" ? selectedCategoryId : undefined,
        auto_publish: true,
        selected_media: [
          ...directResult.pdfs
            .filter((pdf) => selectedMedia.has(getMediaKey("document", pdf.name)))
            .map((pdf) => ({ kind: "document" as const, file_name: pdf.name })),
          ...directResult.images
            .filter((image) => selectedMedia.has(getMediaKey("image", image.name)))
            .map((image) => ({ kind: "image" as const, file_name: image.name })),
        ],
      })
      const ingested = response.ingested === true
      setDirectResult((current) =>
        current
          ? {
              ...current,
              ingested,
              published: response.published === true,
              ingest_results: response.results ?? current.ingest_results,
            }
          : current
      )
      if (!ingested) {
        const reason = response.results?.find((result) => result.error)?.error
        toast.warning("Không có tài liệu nào được lưu", {
          description: reason ?? "Nội dung thu thập chưa đủ điều kiện để tạo tài liệu.",
        })
        return
      }
      toast.success("Đã lưu và lập chỉ mục nội dung đã duyệt")
    } catch (err) {
      toast.error("Lưu vào kho tài liệu thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setIsSavingDirect(false)
    }
  }

  const ingestionIssue = directResult?.ingest_results?.find(
    (result) => result.status === "skipped" || result.status === "failed"
  )?.error
  const robotsBlocked = directResult?.error_message?.includes("robots.txt policy") ?? false
  const domainBlocked = directResult?.error_message?.includes("is not in allowed domains") ?? false
  const downloadErrorSummary = directResult?.error_message
    ? summarizeDownloadErrors(directResult.error_message)
    : null
  const selectedMediaCount = selectedMedia.size
  const totalMediaCount = (directResult?.pdfs.length ?? 0) + (directResult?.images.length ?? 0)
  const hasSelectedContent = Boolean(directResult?.is_meaningful_markdown) || selectedMediaCount > 0

  return (
    <Card className="mx-auto w-full max-w-5xl gap-0 overflow-hidden rounded-2xl border border-border bg-surface py-0 shadow-xs">
      <CardContent className="p-4 sm:p-5">
        <form onSubmit={handleDirectCrawl} className="space-y-4">
          <div className="grid grid-cols-1 items-end gap-3 md:grid-cols-[minmax(0,1fr)_minmax(12rem,15rem)] xl:grid-cols-[minmax(0,40rem)_15rem]">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-heading">URL trang</label>
              <Input
                placeholder="https://huce.edu.vn/bai-viet"
                value={directUrl}
                onChange={(e) => setDirectUrl(e.target.value)}
                className="h-9 font-mono text-xs"
                disabled={isCrawlingDirect}
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-heading">Danh mục</label>
              <Select
                value={selectedCategoryId}
                onValueChange={(val) => setSelectedCategoryId(val ?? "NONE")}
              >
                <SelectTrigger className="h-9 w-full rounded-lg text-xs font-normal">
                  <SelectValue placeholder="Chưa phân loại">
                    {(val) => {
                      if (!val || val === "NONE") return "Chưa phân loại"
                      const found = categories.find((c) => String(c.id) === String(val))
                      return found ? found.name : "Chưa phân loại"
                    }}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent align="start" className="min-w-56">
                  <SelectItem value="NONE">Chưa phân loại</SelectItem>
                  {categories.map((cat) => (
                    <SelectItem key={String(cat.id)} value={String(cat.id)}>
                      {cat.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <div className="flex flex-col gap-3 border-t border-border/50 pt-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-muted">
              Thu thập xong, kiểm tra nội dung và tệp đính kèm trước khi lưu.
            </p>
            <Button
              type="submit"
              loading={isCrawlingDirect}
              loadingText="Đang thu thập..."
              className="h-9 self-start bg-brand-primary px-4 text-xs font-semibold text-white shadow-xs hover:bg-brand-primary-hover sm:self-auto"
            >
              Thu thập
            </Button>
          </div>
        </form>
      </CardContent>

      {/* Seamless integrated result panel - eliminates redundant gap and double borders */}
      {directResult && (
        <div className="animate-in border-t border-border/60 bg-muted/40 p-4 transition-all fade-in-50 sm:p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            {/* Left: Article Info & Clean Metadata */}
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant="outline"
                  className={
                    directResult.ingested
                      ? directResult.published
                        ? "border-purple-200 bg-purple-50 text-purple-700"
                        : "border-emerald-200 bg-emerald-50 text-emerald-700"
                      : "border-border bg-muted text-muted-foreground"
                  }
                >
                  {directResult.ingested
                    ? directResult.published
                      ? "Sẵn sàng cho AI tra cứu"
                      : "Đã lưu"
                    : "Chưa lưu"}
                </Badge>
              </div>

              {/* Title & Original Link */}
              <div>
                <h3 className="line-clamp-2 text-sm leading-snug font-semibold text-heading">
                  {directResult.title || directResult.url}
                </h3>
                <a
                  href={directResult.url}
                  target="_blank"
                  rel="noreferrer"
                  className="group mt-1 inline-flex max-w-full items-center gap-1 truncate font-mono text-2xs text-muted hover:text-brand-primary"
                  title={directResult.url}
                >
                  <span className="truncate">{directResult.url}</span>
                  <ArrowUpRight className="h-3 w-3 shrink-0 text-muted group-hover:text-brand-primary" />
                </a>
              </div>

              {/* Concise, clean metadata without icon bloat */}
              <div className="flex flex-wrap items-center gap-2 text-2xs text-muted">
                <span>{(directResult.content_length / 1024).toFixed(1)} KB</span>
                <span>·</span>
                <span>{directResult.pdf_count} PDF</span>
                <span>·</span>
                <span>{directResult.image_count} ảnh</span>
              </div>
            </div>

            {/* Right: Primary Action Button */}
            {directResult.ingested && (
              <div className="shrink-0 sm:self-center">
                <Link
                  href="/admin/documents"
                  className="hover:bg-surface-hover inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-3 text-xs font-medium text-heading shadow-xs transition-colors"
                >
                  <span>Mở kho tài liệu</span>
                  <ArrowRight className="h-3.5 w-3.5 text-muted" />
                </Link>
              </div>
            )}
          </div>

          {directResult.error_message && (
            <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900">
              <p className="font-semibold">
                {downloadErrorSummary?.message ?? "Một số tệp đính kèm chưa tải được."}
              </p>
              {robotsBlocked && (
                <p className="mt-1">
                  Trang nguồn không cho phép crawler tải các tệp này. Nội dung trang vẫn được thu
                  thập, nhưng ảnh/tệp bị chặn sẽ không được lưu vào kho.
                </p>
              )}
              {domainBlocked && (
                <p className="mt-1">
                  Liên kết tệp trỏ tới tên miền ngoài danh sách an toàn. Trang vẫn được thu thập;
                  các tệp này không được tải xuống.
                </p>
              )}
              <details className="mt-2">
                <summary className="cursor-pointer font-medium">
                  Chi tiết lỗi tải tệp ({downloadErrorSummary?.details.length ?? 0})
                </summary>
                <ul className="mt-1 max-h-40 list-disc space-y-1 overflow-auto pl-4 break-all">
                  {downloadErrorSummary?.details.map((detail, index) => (
                    <li key={`${index}-${detail}`}>{detail}</li>
                  ))}
                </ul>
              </details>
            </div>
          )}

          {!directResult.ingested && ingestionIssue && (
            <p className="mt-3 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900">
              {ingestionIssue}
            </p>
          )}

          <div className="mt-4 space-y-3 border-t border-border/60 pt-4">
            <section className="rounded-lg border border-border bg-surface">
              <h4 className="px-3 py-2 text-xs font-medium text-heading">Nội dung trang</h4>
              <pre className="max-h-80 overflow-y-auto border-t border-border/60 p-3 text-xs leading-relaxed whitespace-pre-wrap text-body">
                {directResult.markdown_content || "Không có nội dung văn bản để xem trước."}
              </pre>
            </section>

            {(directResult.pdfs.length > 0 || directResult.images.length > 0) && (
              <section className="space-y-2">
                <p className="text-xs font-medium text-heading">
                  Tệp đính kèm ({directResult.pdfs.length + directResult.images.length})
                </p>
                {directResult.pdfs.length > 0 && (
                  <ul className="space-y-2">
                    {directResult.pdfs.map((pdf) => (
                      <li
                        key={pdf.url}
                        className="flex items-center justify-between gap-3 rounded-lg border border-border bg-surface px-3 py-2"
                      >
                        <label className="flex min-w-0 cursor-pointer items-center gap-2 text-xs">
                          <input
                            type="checkbox"
                            checked={selectedMedia.has(getMediaKey("document", pdf.name))}
                            disabled={isSavingDirect || directResult.ingested}
                            onChange={(event) =>
                              setSelectedMedia((current) => {
                                const next = new Set(current)
                                const key = getMediaKey("document", pdf.name)
                                if (event.target.checked) next.add(key)
                                else next.delete(key)
                                return next
                              })
                            }
                            className="rounded border-border text-brand-primary"
                          />
                          <span className="truncate text-heading" title={pdf.name}>
                            {pdf.name}
                          </span>
                        </label>
                        <a
                          href={crawlerService.getMediaUrl(pdf.url)}
                          target="_blank"
                          rel="noreferrer"
                          className="shrink-0 text-xs text-brand-primary hover:underline"
                        >
                          Xem tệp
                        </a>
                      </li>
                    ))}
                  </ul>
                )}

                {directResult.images.length > 0 && (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {directResult.images.map((image) => (
                      <div
                        key={image.url}
                        className="flex min-w-0 items-center gap-2 rounded-lg border border-border p-2"
                      >
                        <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-xs">
                          <input
                            type="checkbox"
                            checked={selectedMedia.has(getMediaKey("image", image.name))}
                            disabled={isSavingDirect || directResult.ingested}
                            onChange={(event) =>
                              setSelectedMedia((current) => {
                                const next = new Set(current)
                                const key = getMediaKey("image", image.name)
                                if (event.target.checked) next.add(key)
                                else next.delete(key)
                                return next
                              })
                            }
                            className="mt-0.5 rounded border-border text-brand-primary"
                          />
                          <span className="truncate font-medium text-heading" title={image.name}>
                            {image.name}
                          </span>
                        </label>
                        <a
                          href={crawlerService.getMediaUrl(image.url)}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={`Xem ảnh ${image.name}`}
                          className="shrink-0"
                        >
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={crawlerService.getMediaUrl(image.url)}
                            alt={image.name}
                            loading="lazy"
                            className="h-14 w-20 rounded-md border border-border/60 bg-muted object-cover"
                          />
                        </a>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {!directResult.ingested && directResult.page_hash && (
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                {!hasSelectedContent ? (
                  <p className="text-xs text-amber-800">
                    Chưa có nội dung thực chất hoặc tệp nào được chọn để lưu.
                  </p>
                ) : (
                  <>
                    <p className="text-xs text-muted">
                      {totalMediaCount > 0
                        ? `${selectedMediaCount}/${totalMediaCount} tệp đính kèm được chọn; nội dung trang cũng sẽ được lưu.`
                        : "Chỉ có nội dung trang để lưu."}
                    </p>
                    <Button
                      type="button"
                      loading={isSavingDirect}
                      loadingText="Đang lưu..."
                      onClick={handleSaveReviewedResult}
                      className="h-9 shrink-0 px-4 text-xs font-semibold"
                    >
                      Lưu nội dung đã duyệt
                    </Button>
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </Card>
  )
}
