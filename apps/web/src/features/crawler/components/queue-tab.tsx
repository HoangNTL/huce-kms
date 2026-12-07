"use client"

import * as React from "react"
import { ExternalLink, Trash2, ListTree } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import { Empty, EmptyHeader, EmptyTitle, EmptyMedia } from "@/components/ui/empty"
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@/components/ui/table"
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select"
import { DataTablePagination } from "@/components/shared/data-table-pagination"
import { toast } from "@/components/ui/sonner"
import { crawlerService, type QueueResponse } from "@/features/crawler"
import type { CategoryItem } from "@/features/categories"

interface QueueTabProps {
  categories: CategoryItem[]
  onQueueCountChange?: (count: number) => void
  onCompleted?: () => void
}

interface ActiveSessionState {
  session_id: string
  status: string
  total_urls: number
  completed_urls: number
  successful: number
  failed: number
}

function formatQueueUrl(urlStr: string): { domain: string; path: string } {
  try {
    const u = new URL(urlStr)
    return { domain: u.hostname, path: decodeURIComponent(u.pathname + u.search) }
  } catch {
    return { domain: "", path: urlStr }
  }
}

export function QueueTab({ categories, onQueueCountChange, onCompleted }: QueueTabProps) {
  const [queueData, setQueueData] = React.useState<QueueResponse | null>(null)
  const [isStartingQueue, setIsStartingQueue] = React.useState(false)
  const [isClearingQueue, setIsClearingQueue] = React.useState(false)
  const [isCancelling, setIsCancelling] = React.useState(false)
  const [removingUrl, setRemovingUrl] = React.useState<string | null>(null)
  const [queueCategoryId, setQueueCategoryId] = React.useState<string>("NONE")
  const [queuePage, setQueuePage] = React.useState(1)
  const [queuePageSize, setQueuePageSize] = React.useState(10)

  // Live session progress tracking
  const [activeSessionId, setActiveSessionId] = React.useState<string | null>(null)
  const [activeSession, setActiveSession] = React.useState<ActiveSessionState | null>(null)

  const loadQueue = React.useCallback(async () => {
    try {
      const data = await crawlerService.getQueue()
      setQueueData(data)
      onQueueCountChange?.(data.approved_total ?? data.approved_urls?.length ?? 0)
    } catch {
      toast.error("Không thể nạp dữ liệu hàng đợi")
    }
  }, [onQueueCountChange])

  // Initial queue load
  React.useEffect(() => {
    let ignore = false
    crawlerService
      .getQueue()
      .then((data) => {
        if (!ignore) {
          setQueueData(data)
          onQueueCountChange?.(data.approved_total ?? data.approved_urls?.length ?? 0)
        }
      })
      .catch(() => {
        if (!ignore) toast.error("Không thể nạp dữ liệu hàng đợi")
      })
    return () => {
      ignore = true
    }
  }, [onQueueCountChange])

  // Check for any currently active crawl session on mount to resume polling
  React.useEffect(() => {
    let ignore = false
    crawlerService
      .getSessions()
      .then((sessions) => {
        if (ignore) return
        const running = sessions.find((s) => {
          const st = String(s.status || "").toLowerCase()
          return st === "in_progress" || st === "pending"
        })
        if (running) {
          const sid = String(running.session_id || running.id || "")
          if (sid) {
            setActiveSessionId(sid)
            setActiveSession({
              session_id: sid,
              status: String(running.status || "in_progress").toLowerCase(),
              total_urls: Number(running.total_urls || running.total || 0),
              completed_urls: Number(running.completed_urls || 0),
              successful: Number(running.successful || running.succeeded || 0),
              failed: Number(running.failed || 0),
            })
          }
        }
      })
      .catch(() => {})

    return () => {
      ignore = true
    }
  }, [])

  // Periodic polling for active session
  React.useEffect(() => {
    if (!activeSessionId) return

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
        const detail = await crawlerService.getSessionDetails(activeSessionId)
        if (isFinished) return
        const sess = (detail.session || {}) as {
          session_id?: string
          status?: string
          total_urls?: number
          completed_urls?: number
          successful?: number
          failed?: number
        }

        const status = String(sess.status || "in_progress").toLowerCase()
        const total = Number(sess.total_urls || 0)
        const completed = Number(sess.completed_urls || 0)
        const succ = Number(sess.successful || 0)
        const fail = Number(sess.failed || 0)

        setActiveSession({
          session_id: activeSessionId,
          status,
          total_urls: total,
          completed_urls: completed,
          successful: succ,
          failed: fail,
        })

        if (["completed", "failed", "cancelled", "interrupted"].includes(status)) {
          stopPolling()
          if (status === "completed") {
            toast.success(`Thu thập hoàn tất ${succ}/${total} liên kết!`, {
              description: `Mã phiên: ${activeSessionId}`,
            })
          } else if (status === "cancelled") {
            toast.info("Phiên thu thập đã được hủy.")
          } else if (status === "interrupted") {
            toast.warning("Phiên thu thập bị gián đoạn do khởi động lại hệ thống.")
          } else {
            toast.error("Phiên thu thập thất bại.")
          }
          await loadQueue()
          onCompleted?.()
        }
      } catch {
        // Silently tolerate transient network poll failure
      }
    }

    intervalId = setInterval(poll, 2500)
    poll()

    return () => {
      stopPolling()
    }
  }, [activeSessionId, loadQueue, onCompleted])

  const approvedUrls = React.useMemo(() => queueData?.approved_urls || [], [queueData])

  const paginatedQueueUrls = React.useMemo(() => {
    const start = (queuePage - 1) * queuePageSize
    return approvedUrls.slice(start, start + queuePageSize)
  }, [approvedUrls, queuePage, queuePageSize])

  const isSessionRunning =
    activeSession?.status === "in_progress" || activeSession?.status === "pending"

  const handleStartQueue = async () => {
    if (approvedUrls.length === 0 || isSessionRunning) return
    setIsStartingQueue(true)
    try {
      const res = await crawlerService.startQueue({
        auto_ingest: false,
        auto_publish: false,
        category_id: queueCategoryId !== "NONE" ? queueCategoryId : undefined,
        clear_queue: true,
      })
      toast.info("Đã khởi chạy phiên thu thập ngầm.", {
        description: `Mã phiên: ${res.session_id}`,
      })
      setActiveSessionId(res.session_id)
      setActiveSession({
        session_id: res.session_id,
        status: "in_progress",
        total_urls: res.total_urls,
        completed_urls: 0,
        successful: 0,
        failed: 0,
      })
      await loadQueue()
    } catch (err) {
      toast.error("Khởi chạy thu thập hàng đợi thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại sau.",
      })
    } finally {
      setIsStartingQueue(false)
    }
  }

  const handleCancelSession = async () => {
    if (!activeSessionId || isCancelling) return
    setIsCancelling(true)
    try {
      await crawlerService.cancelSession(activeSessionId)
      toast.info("Đã gửi tín hiệu hủy phiên thu thập.")
    } catch (err) {
      toast.error("Hủy phiên thu thập thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setIsCancelling(false)
    }
  }

  const handleClearQueue = async () => {
    setIsClearingQueue(true)
    try {
      await crawlerService.clearQueue()
      await loadQueue()
      setQueuePage(1)
      toast.success("Đã làm trống hàng đợi")
    } catch {
      toast.error("Không thể xóa hàng đợi")
    } finally {
      setIsClearingQueue(false)
    }
  }

  const handleRemoveQueueItem = async (url: string) => {
    if (removingUrl) return
    setRemovingUrl(url)
    try {
      await crawlerService.removeQueueItem(url)
      await loadQueue()
      if (paginatedQueueUrls.length === 1 && queuePage > 1) {
        setQueuePage((p) => p - 1)
      }
      toast.success("Đã xóa liên kết khỏi hàng đợi")
    } catch {
      toast.error("Xóa liên kết thất bại")
    } finally {
      setRemovingUrl(null)
    }
  }

  return (
    <div className="space-y-4">
      {/* Active Session Progress Banner */}
      {activeSession && (
        <Card className="rounded-2xl border border-border bg-muted/40 p-4 shadow-xs">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-heading">
                  Tiến độ thu thập: <span className="font-mono text-muted-foreground">{activeSession.session_id}</span>
                </span>
                <Badge
                  variant="outline"
                  className={
                    activeSession.status === "in_progress" || activeSession.status === "pending"
                      ? "text-blue-700 bg-blue-50 border-blue-200 font-medium text-2xs"
                      : activeSession.status === "completed"
                      ? "text-emerald-700 bg-emerald-50 border-emerald-200 font-medium text-2xs"
                      : activeSession.status === "cancelled"
                      ? "text-muted-foreground bg-muted border-border font-medium text-2xs"
                      : "text-rose-700 bg-rose-50 border-rose-200 font-medium text-2xs"
                  }
                >
                  {activeSession.status === "in_progress" || activeSession.status === "pending"
                    ? "Đang chạy"
                    : activeSession.status === "completed"
                    ? "Hoàn thành"
                    : activeSession.status === "cancelled"
                    ? "Đã hủy"
                    : "Thất bại"}
                </Badge>
              </div>
              <div className="flex items-center gap-3 text-2xs text-muted mt-1">
                <span>
                  Đã xử lý: {activeSession.completed_urls}/{activeSession.total_urls}
                </span>
                <span>·</span>
                <span className="text-emerald-600 font-medium">Thành công: {activeSession.successful}</span>
                <span>·</span>
                <span className="text-rose-600 font-medium">Thất bại: {activeSession.failed}</span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              {isSessionRunning && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleCancelSession}
                  disabled={isCancelling}
                  loading={isCancelling}
                  className="h-7 px-3 text-xs text-rose-600 hover:text-rose-700 hover:bg-rose-50 border-rose-200 rounded-lg font-medium"
                >
                  <span>Hủy thu thập</span>
                </Button>
              )}
            </div>
          </div>

          {/* Progress Bar */}
          <div className="w-full bg-muted h-1.5 rounded-full mt-3 overflow-hidden">
            <div
              className={`h-1.5 rounded-full transition-all duration-300 ${
                activeSession.status === "completed"
                  ? "bg-emerald-600"
                  : activeSession.status === "cancelled"
                  ? "bg-muted-foreground"
                  : "bg-brand-primary"
              }`}
              style={{
                width: `${
                  activeSession.total_urls > 0
                    ? Math.min(100, Math.round((activeSession.completed_urls / activeSession.total_urls) * 100))
                    : 0
                }%`,
              }}
            />
          </div>
        </Card>
      )}

      <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0 overflow-hidden">
        {/* Header Bar with Action Controls */}
        <div className="flex flex-col gap-3 p-4 border-b border-border/60 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-heading">Danh sách URL đã duyệt</span>
              {approvedUrls.length > 0 && (
                <span className="text-xs text-muted font-normal">
                  ({approvedUrls.length} URL)
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              Sau khi thu thập, hãy duyệt nội dung rồi lưu để AI tra cứu.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {approvedUrls.length > 0 && (
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted whitespace-nowrap">Danh mục:</span>
                <div className="w-48">
                  <Select
                    value={queueCategoryId}
                    onValueChange={(val) => setQueueCategoryId(val ?? "NONE")}
                  >
                    <SelectTrigger className="h-8 rounded-lg text-xs font-normal">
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
            )}

            {approvedUrls.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleClearQueue}
                disabled={isClearingQueue || isStartingQueue || isSessionRunning}
                className="h-8 gap-1.5 rounded-lg border-border/80 px-3 text-xs text-body hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600 dark:hover:border-rose-800/70 dark:hover:bg-rose-950/50 dark:hover:text-rose-400"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Xóa hàng đợi</span>
              </Button>
            )}

            <Button
              size="sm"
              onClick={handleStartQueue}
              disabled={approvedUrls.length === 0 || isStartingQueue || isSessionRunning}
              loading={isStartingQueue}
              loadingText="Đang thu thập..."
              className="h-8 px-3.5 text-xs font-semibold bg-brand-primary text-white hover:bg-brand-primary-hover shadow-xs rounded-lg"
            >
              {isSessionRunning
                ? "Phiên đang chạy..."
                : "Thu thập"}
            </Button>
          </div>
        </div>

        {/* Content: Standard Table with TableHeader */}
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <Table className="table-fixed w-full">
              <TableHeader>
                <TableRow className="border-b border-border/60 bg-muted/40 hover:bg-muted/40">
                  <TableHead className="w-14 text-center text-2xs font-semibold uppercase tracking-wider text-muted-foreground">
                    STT
                  </TableHead>
                  <TableHead className="pl-4 text-2xs font-semibold uppercase tracking-wider text-muted-foreground">
                    Địa chỉ liên kết
                  </TableHead>
                  <TableHead className="w-20 pr-4 text-center text-2xs font-semibold uppercase tracking-wider text-muted-foreground">
                    Thao tác
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {approvedUrls.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={3} className="py-10 text-center">
                      <Empty className="border-0 p-0">
                        <EmptyMedia variant="icon" className="h-10 w-10 rounded-full bg-muted text-muted-foreground">
                          <ListTree className="h-5 w-5" />
                        </EmptyMedia>
                        <EmptyHeader>
                          <EmptyTitle className="text-sm font-medium text-muted-foreground">
                            Chưa có URL được duyệt
                          </EmptyTitle>
                        </EmptyHeader>
                      </Empty>
                    </TableCell>
                  </TableRow>
                ) : (
                  paginatedQueueUrls.map((url, i) => {
                    const { domain, path } = formatQueueUrl(url)
                    return (
                      <TableRow key={url || i} className="transition-colors hover:bg-muted/50">
                        <TableCell className="w-14 text-center text-xs font-medium text-slate-500">
                          {(queuePage - 1) * queuePageSize + i + 1}
                        </TableCell>
                        <TableCell className="py-2.5 pl-4 font-mono text-xs">
                          <a
                            href={url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1.5 hover:text-brand-primary truncate max-w-3xl transition-colors group"
                            title={url}
                          >
                            {domain ? (
                              <>
                                <span className="text-muted-foreground font-semibold shrink-0">{domain}</span>
                                <span className="text-muted truncate">{path}</span>
                              </>
                            ) : (
                              <span className="text-heading truncate">{url}</span>
                            )}
                            <ExternalLink className="h-3 w-3 shrink-0 text-muted opacity-60 group-hover:opacity-100" />
                          </a>
                        </TableCell>
                        <TableCell className="w-20 text-center pr-4">
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            onClick={() => handleRemoveQueueItem(url)}
                            disabled={Boolean(removingUrl) || isStartingQueue || isSessionRunning}
                            loading={removingUrl === url}
                            className="h-7 w-7 rounded-lg text-rose-500 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/50 dark:hover:text-rose-400 mx-auto"
                            title="Xóa liên kết này khỏi hàng đợi"
                            aria-label="Xóa liên kết khỏi hàng đợi"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </div>

          {approvedUrls.length > queuePageSize && (
            <DataTablePagination
              currentPage={queuePage}
              pageSize={queuePageSize}
              totalItems={approvedUrls.length}
              onPageChange={setQueuePage}
              onPageSizeChange={(newSize) => {
                setQueuePageSize(newSize)
                setQueuePage(1)
              }}
              pageSizeOptions={[10, 20, 50]}
            />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
