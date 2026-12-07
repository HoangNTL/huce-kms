"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { StopCircle, History, RotateCcw } from "lucide-react"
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
import { DataTablePagination } from "@/components/shared/data-table-pagination"
import { toast } from "@/components/ui/sonner"
import { crawlerService } from "@/features/crawler"
import { ROUTES } from "@/constants/routes"

function formatDateTime(dateStr?: string | null): string {
  if (!dateStr || dateStr === "—") return "—"
  try {
    const d = new Date(dateStr)
    if (isNaN(d.getTime())) return dateStr
    const time = d.toLocaleTimeString("vi-VN", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    })
    const date = d.toLocaleDateString("vi-VN", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    })
    return `${time} · ${date}`
  } catch {
    return dateStr
  }
}

function renderStatusBadge(statusStr?: string, completed?: number, total?: number) {
  const st = String(statusStr || "completed").toLowerCase()
  if (st === "in_progress" || st === "pending") {
    return (
      <Badge
        variant="outline"
        className="inline-flex items-center gap-1.5 border-blue-200 bg-blue-50 font-medium text-blue-700 dark:border-blue-800/70 dark:bg-blue-950/50 dark:text-blue-300"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-blue-500" />
        <span>
          Đang chạy ({completed ?? 0}/{total ?? 0})
        </span>
      </Badge>
    )
  }
  if (st === "cancelled") {
    return (
      <Badge variant="outline" className="border-border bg-muted font-medium text-muted-foreground">
        Đã hủy
      </Badge>
    )
  }
  if (st === "interrupted") {
    return (
      <Badge
        variant="outline"
        className="border-amber-200 bg-amber-50 font-medium text-amber-700 dark:border-amber-800/70 dark:bg-amber-950/50 dark:text-amber-300"
      >
        Bị gián đoạn
      </Badge>
    )
  }
  if (st === "failed") {
    return (
      <Badge
        variant="outline"
        className="border-rose-200 bg-rose-50 font-medium text-rose-700 dark:border-rose-800/70 dark:bg-rose-950/50 dark:text-rose-300"
      >
        Thất bại
      </Badge>
    )
  }
  return (
    <Badge
      variant="outline"
      className="border-emerald-200 bg-emerald-50 font-medium text-emerald-700 dark:border-emerald-800/70 dark:bg-emerald-950/50 dark:text-emerald-300"
    >
      Hoàn thành
    </Badge>
  )
}

export function HistoryContent() {
  const router = useRouter()
  const [sessions, setSessions] = React.useState<Array<Record<string, unknown>>>([])
  const [cancellingSessionId, setCancellingSessionId] = React.useState<string | null>(null)
  const [resumingSessionId, setResumingSessionId] = React.useState<string | null>(null)
  const [sessionPage, setSessionPage] = React.useState(1)
  const [sessionPageSize, setSessionPageSize] = React.useState(10)

  const isFetchingRef = React.useRef(false)

  const loadSessions = React.useCallback(async (silent = false) => {
    if (silent && isFetchingRef.current) return
    isFetchingRef.current = true
    try {
      const data = await crawlerService.getSessions()
      setSessions(data || [])
    } catch {
      if (!silent) {
        toast.error("Không thể nạp lịch sử phiên thu thập")
      }
    } finally {
      isFetchingRef.current = false
    }
  }, [])

  React.useEffect(() => {
    let ignore = false
    crawlerService
      .getSessions()
      .then((data) => {
        if (!ignore) setSessions(data || [])
      })
      .catch(() => {
        if (!ignore) toast.error("Không thể nạp lịch sử phiên thu thập")
      })
    return () => {
      ignore = true
    }
  }, [])

  // Auto-refresh when any session is active
  const hasActiveSession = React.useMemo(() => {
    return sessions.some((s) => {
      const st = String(s.status || "").toLowerCase()
      const ingestionStatus = String(s.ingestion_status || "").toLowerCase()
      return st === "in_progress" || st === "pending" || ingestionStatus === "in_progress"
    })
  }, [sessions])

  React.useEffect(() => {
    if (!hasActiveSession) return
    const interval = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return
      if (isFetchingRef.current) return
      void loadSessions(true)
    }, 3000)
    return () => clearInterval(interval)
  }, [hasActiveSession, loadSessions])

  const paginatedSessions = React.useMemo(() => {
    const start = (sessionPage - 1) * sessionPageSize
    return sessions.slice(start, start + sessionPageSize)
  }, [sessions, sessionPage, sessionPageSize])

  const hasSessionActions = paginatedSessions.some((session) => {
    const status = String(session.status || "").toLowerCase()
    return (
      session.resumable === true ||
      status === "in_progress" ||
      status === "pending"
    )
  })

  const handleCancelSession = async (sessionId: string) => {
    if (cancellingSessionId) return
    setCancellingSessionId(sessionId)
    try {
      await crawlerService.cancelSession(sessionId)
      toast.info("Đã gửi tín hiệu hủy phiên thu thập.")
      await loadSessions()
    } catch (err) {
      toast.error("Hủy phiên thu thập thất bại", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setCancellingSessionId(null)
    }
  }

  const handleResumeSession = async (sessionId: string) => {
    if (resumingSessionId) return
    setResumingSessionId(sessionId)
    try {
      const response = await crawlerService.resumeSession(sessionId)
      toast.success("Đã tiếp tục các liên kết chưa hoàn tất.", {
        description: `Mã phiên mới: ${response.session_id}`,
      })
      router.push(ROUTES.ADMIN.CRAWLER_SESSION(response.session_id))
    } catch (err) {
      toast.error("Không thể tiếp tục phiên thu thập", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại.",
      })
    } finally {
      setResumingSessionId(null)
    }
  }

  return (
    <div className="space-y-4">
      <Card className="gap-0 overflow-hidden rounded-2xl border border-border bg-surface py-0 shadow-xs">
        {/* Header Bar */}
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <span className="text-sm font-semibold text-heading">Các lần thu thập</span>
        </div>

        {/* Content: Standard 5-column Table */}
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <Table className="w-full table-fixed">
              <TableHeader>
                <TableRow className="border-b border-border/60 bg-muted/40 hover:bg-muted/40">
                  <TableHead className="w-64 max-w-64 min-w-[220px] pl-4 text-2xs font-semibold tracking-wider text-muted-foreground uppercase">
                    Mã phiên
                  </TableHead>
                  <TableHead className="w-48 text-2xs font-semibold tracking-wider text-muted-foreground uppercase">
                    Thời gian bắt đầu
                  </TableHead>
                  <TableHead className="w-36 text-center text-2xs font-semibold tracking-wider text-muted-foreground uppercase">
                    Trạng thái
                  </TableHead>
                  <TableHead className="w-32 text-center text-2xs font-semibold tracking-wider text-muted-foreground uppercase">
                    Kết quả
                  </TableHead>
                  {hasSessionActions && (
                    <TableHead className="w-24 pr-4 text-right text-2xs font-semibold tracking-wider text-muted-foreground uppercase">
                      Thao tác
                    </TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {sessions.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={hasSessionActions ? 5 : 4} className="py-10 text-center">
                      <Empty className="border-0 p-0">
                        <EmptyMedia
                          variant="icon"
                          className="h-10 w-10 rounded-full bg-muted text-muted-foreground"
                        >
                          <History className="h-5 w-5" />
                        </EmptyMedia>
                        <EmptyHeader>
                          <EmptyTitle className="text-sm font-medium text-muted-foreground">
                            Chưa có lần thu thập nào
                          </EmptyTitle>
                        </EmptyHeader>
                      </Empty>
                    </TableCell>
                  </TableRow>
                ) : (
                  paginatedSessions.map((s, idx) => {
                    const sid = String(s.session_id || s.id || `session-${idx}`)
                    const total = Number(s.total_urls ?? s.total ?? 0)
                    const completed = Number(s.completed_urls ?? total)
                    const succ = Number(s.successful ?? s.succeeded ?? s.success_count ?? 0)
                    const failed = Number(s.failed ?? 0)
                    const status = String(s.status || "completed").toLowerCase()
                    const ingestionStatus = String(s.ingestion_status || "").toLowerCase()
                    const started = String(s.started_at || s.created_at || "—")
                    const isCancelling = cancellingSessionId === sid
                    const isRunning = status === "in_progress" || status === "pending"

                    return (
                      <TableRow key={sid} className="transition-colors hover:bg-muted/50">
                        {/* Column 1: Mã phiên */}
                        <TableCell className="w-64 max-w-64 min-w-[220px] py-2.5 pl-4">
                          <Link
                            href={ROUTES.ADMIN.CRAWLER_SESSION(sid)}
                            className="block max-w-56 truncate font-mono text-xs font-semibold text-heading transition-colors hover:text-brand-primary hover:underline underline-offset-2"
                            title={`Xem chi tiết phiên: ${sid}`}
                          >
                            {sid}
                          </Link>
                        </TableCell>

                        {/* Column 2: Thời gian bắt đầu */}
                        <TableCell className="w-48 py-2.5 text-xs font-normal whitespace-nowrap text-muted">
                          {formatDateTime(started)}
                        </TableCell>

                        {/* Column 3: Trạng thái */}
                        <TableCell className="w-36 py-2.5 text-center">
                          <div className="flex flex-col items-center gap-1">
                            {renderStatusBadge(status, completed, total)}
                            {ingestionStatus === "in_progress" && (
                              <Badge
                                variant="outline"
                                className="border-blue-200 bg-blue-50 text-2xs text-blue-700"
                              >
                                Đang lưu tài liệu
                              </Badge>
                            )}
                            {(ingestionStatus === "failed" ||
                              ingestionStatus === "interrupted") && (
                              <Badge
                                variant="outline"
                                className="border-rose-200 bg-rose-50 text-2xs text-rose-700"
                              >
                                Lưu tài liệu chưa xong
                              </Badge>
                            )}
                          </div>
                        </TableCell>

                        {/* Column 4: Kết quả */}
                        <TableCell className="w-32 py-2.5 text-center">
                          <div className="text-xs font-medium text-heading tabular-nums">
                            <span>
                              {succ}/{total} bài
                            </span>
                            {failed > 0 && (
                              <span className="block text-2xs font-normal text-rose-500">
                                ({failed} lỗi)
                              </span>
                            )}
                          </div>
                        </TableCell>

                        {hasSessionActions && (
                          <TableCell className="w-24 py-2.5 pr-4 text-right">
                            <div className="flex items-center justify-end gap-1.5">
                              {s.resumable === true && (
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  onClick={() => handleResumeSession(sid)}
                                  disabled={Boolean(resumingSessionId)}
                                  loading={resumingSessionId === sid}
                                  className="h-7 w-7 rounded-lg text-amber-700 hover:bg-amber-50 hover:text-amber-800"
                                  title="Tiếp tục các liên kết chưa hoàn tất"
                                  aria-label="Tiếp tục phiên thu thập"
                                >
                                  <RotateCcw className="h-3.5 w-3.5" />
                                </Button>
                              )}
                              {isRunning && (
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  onClick={() => handleCancelSession(sid)}
                                  disabled={Boolean(cancellingSessionId)}
                                  loading={isCancelling}
                                  className="h-7 w-7 rounded-lg text-rose-600 hover:bg-rose-50 hover:text-rose-700"
                                  title="Hủy phiên thu thập đang chạy"
                                  aria-label="Hủy phiên thu thập đang chạy"
                                >
                                  <StopCircle className="h-3.5 w-3.5" />
                                </Button>
                              )}
                            </div>
                          </TableCell>
                        )}
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </div>

          {sessions.length > sessionPageSize && (
            <DataTablePagination
              currentPage={sessionPage}
              pageSize={sessionPageSize}
              totalItems={sessions.length}
              onPageChange={setSessionPage}
              onPageSizeChange={(newSize) => {
                setSessionPageSize(newSize)
                setSessionPage(1)
              }}
              pageSizeOptions={[10, 20, 50]}
            />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
