"use client"

import * as React from "react"
import Link from "next/link"
import { AlertCircle, AlertTriangle, Check, RefreshCw } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { toast } from "@/components/ui/sonner"
import { ROUTES } from "@/constants/routes"
import {
  ChatFeedbackCard,
  CrawlerCard,
  DashboardCharts,
  DocumentStatusBreakdownCard,
  HealthPanel,
  RecentDocumentsCard,
  StatCards,
  dashboardService,
  type DashboardStats,
} from "@/features/dashboard"
import { formatVnTime } from "@/features/dashboard/lib/date-utils"
import {
  DocumentUploadModal,
  documentService,
  type DocumentMetadata,
} from "@/features/documents"

const AUTO_REFRESH_INTERVAL_MS = 45_000
const MIN_REFRESH_SPIN_MS = 450
const REFRESHED_FEEDBACK_MS = 1_500
const STATS_ERROR_TOAST_ID = "dashboard-stats-error"
const DOCS_ERROR_TOAST_ID = "dashboard-docs-error"

export default function AdminDashboardPage() {
  const [stats, setStats] = React.useState<DashboardStats | null>(null)
  const [recentDocs, setRecentDocs] = React.useState<DocumentMetadata[]>([])
  const [hasLoadedDocs, setHasLoadedDocs] = React.useState(false)
  const [statsError, setStatsError] = React.useState(false)
  const [docsError, setDocsError] = React.useState(false)
  const [isStale, setIsStale] = React.useState(false)
  const [isLoading, setIsLoading] = React.useState(true)
  const [isRefreshing, setIsRefreshing] = React.useState(false)
  const [justRefreshed, setJustRefreshed] = React.useState(false)
  const [lastUpdatedAt, setLastUpdatedAt] = React.useState<Date | null>(null)
  const [isUploadOpen, setIsUploadOpen] = React.useState(false)

  const inFlightRef = React.useRef(false)
  const isMountedRef = React.useRef(true)
  const hasStatsRef = React.useRef(false)
  const hasDocsRef = React.useRef(false)
  const feedbackTimerRef = React.useRef<number | null>(null)

  const fetchDashboard = React.useCallback(async (): Promise<boolean> => {
    if (inFlightRef.current) return false
    inFlightRef.current = true

    try {
      const [statsRes, docsRes] = await Promise.allSettled([
        dashboardService.getStats(),
        documentService.getDocuments({ page: 1, pageSize: 5 }),
      ])

      if (!isMountedRef.current) return false

      let anyPollFailed = false

      if (statsRes.status === "fulfilled") {
        setStats(statsRes.value)
        hasStatsRef.current = true
        setStatsError(false)
      } else {
        anyPollFailed = true
        if (!hasStatsRef.current) {
          setStatsError(true)
        }
        toast.error("Không thể tải thống kê hệ thống", {
          id: STATS_ERROR_TOAST_ID,
          description: "Vui lòng kiểm tra kết nối máy chủ và thử lại.",
        })
      }

      if (docsRes.status === "fulfilled") {
        setRecentDocs(docsRes.value.items || [])
        hasDocsRef.current = true
        setHasLoadedDocs(true)
        setDocsError(false)
      } else {
        anyPollFailed = true
        if (!hasDocsRef.current) {
          setDocsError(true)
        }
        toast.error("Không thể tải danh sách tài liệu mới nhất", {
          id: DOCS_ERROR_TOAST_ID,
        })
      }

      setIsStale(anyPollFailed && (hasStatsRef.current || hasDocsRef.current))
      if (!anyPollFailed) {
        setLastUpdatedAt(new Date())
      }
      return !anyPollFailed
    } finally {
      inFlightRef.current = false
      if (isMountedRef.current) {
        setIsLoading(false)
      }
    }
  }, [])

  React.useEffect(() => {
    isMountedRef.current = true
    void fetchDashboard()

    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void fetchDashboard()
      }
    }, AUTO_REFRESH_INTERVAL_MS)

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void fetchDashboard()
      }
    }
    document.addEventListener("visibilitychange", handleVisibilityChange)

    return () => {
      isMountedRef.current = false
      window.clearInterval(timer)
      if (feedbackTimerRef.current !== null) {
        window.clearTimeout(feedbackTimerRef.current)
      }
      document.removeEventListener("visibilitychange", handleVisibilityChange)
    }
  }, [fetchDashboard])

  const handleRefresh = React.useCallback(async () => {
    if (inFlightRef.current || isRefreshing) return
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current)
      feedbackTimerRef.current = null
    }
    setJustRefreshed(false)
    setIsRefreshing(true)

    const [succeeded] = await Promise.all([
      fetchDashboard(),
      new Promise<void>((resolve) => window.setTimeout(resolve, MIN_REFRESH_SPIN_MS)),
    ])

    if (!isMountedRef.current) return
    setIsRefreshing(false)
    if (succeeded) {
      setJustRefreshed(true)
      feedbackTimerRef.current = window.setTimeout(() => {
        if (isMountedRef.current) {
          setJustRefreshed(false)
        }
      }, REFRESHED_FEEDBACK_MS)
    }
  }, [fetchDashboard, isRefreshing])

  const partialErrors = React.useMemo(
    () => new Set(stats?.errors ?? []),
    [stats?.errors]
  )
  const showInitialStatsError = statsError && stats === null
  const showInitialDocsError = docsError && !hasLoadedDocs
  const documentsSectionError = showInitialStatsError || partialErrors.has("documents")
  const chatSectionError = showInitialStatsError || partialErrors.has("chat")
  const crawlerSectionError = showInitialStatsError || partialErrors.has("crawler")

  const unhealthyServices = (stats?.services ?? []).filter((s) => s.status !== "healthy").length
  const failedDocsCount = stats?.document_status_breakdown?.failed ?? 0
  const pendingReviewCount = stats?.crawler?.review_queue_pending ?? 0
  const crawlerErrorCount =
    (stats?.crawler?.failed_sessions ?? 0) + (stats?.crawler?.interrupted_sessions ?? 0)
  const hasActionableAlerts =
    !isLoading &&
    (unhealthyServices > 0 ||
      failedDocsCount > 0 ||
      pendingReviewCount > 0 ||
      crawlerErrorCount > 0)

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
            Tổng quan hệ thống
          </h1>
          {isStale && (
            <Badge
              variant="outline"
              className="gap-1 border-amber-300 bg-amber-50 text-2xs font-medium text-amber-800 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
            >
              <AlertCircle className="h-3 w-3" />
              <span>Chưa cập nhật</span>
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-2.5">
          {lastUpdatedAt && (
            <span className="text-xs tabular-nums text-muted-foreground">
              Cập nhật lúc {formatVnTime(lastUpdatedAt)}
            </span>
          )}
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleRefresh()}
            disabled={isRefreshing}
            className="h-8 min-w-[96px] gap-1.5 border-border bg-surface text-xs font-medium text-heading transition-all hover:bg-surface-hover active:scale-[0.98]"
          >
            {isRefreshing ? (
              <>
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                <span>Đang tải...</span>
              </>
            ) : justRefreshed ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                <span className="text-emerald-700 dark:text-emerald-400">Đã cập nhật</span>
              </>
            ) : (
              <>
                <RefreshCw className="h-3.5 w-3.5" />
                <span>Làm mới</span>
              </>
            )}
          </Button>
        </div>
      </div>

      {hasActionableAlerts && (
        <div
          role="status"
          className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-amber-300/80 bg-amber-50/80 px-4 py-2.5 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
        >
          <div className="flex items-center gap-1.5 font-semibold">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
            <span>Cần chú ý:</span>
          </div>
          {unhealthyServices > 0 && (
            <a href="#health-panel" className="underline-offset-2 hover:underline">
              {unhealthyServices} dịch vụ gặp sự cố
            </a>
          )}
          {failedDocsCount > 0 && (
            <Link
              href={ROUTES.ADMIN.DOCUMENTS}
              className="underline-offset-2 hover:underline"
            >
              {failedDocsCount} tài liệu xử lý thất bại
            </Link>
          )}
          {pendingReviewCount > 0 && (
            <Link
              href={ROUTES.ADMIN.CRAWLER}
              className="underline-offset-2 hover:underline"
            >
              {pendingReviewCount} mục crawler chờ duyệt
            </Link>
          )}
          {crawlerErrorCount > 0 && (
            <Link
              href={ROUTES.ADMIN.CRAWLER}
              className="underline-offset-2 hover:underline"
            >
              {crawlerErrorCount} phiên crawler lỗi/gián đoạn
            </Link>
          )}
        </div>
      )}

      <StatCards
        stats={stats}
        isLoading={isLoading}
        hasRequestError={showInitialStatsError}
        onRetry={handleRefresh}
      />

      <DocumentStatusBreakdownCard
        breakdown={stats?.document_status_breakdown}
        isLoading={isLoading}
        hasError={documentsSectionError}
        onRetry={handleRefresh}
      />

      <DashboardCharts
        questionsPerDay={stats?.questions_per_day_7d}
        documentsByCategory={stats?.documents_by_category}
        isLoading={isLoading}
        chatError={chatSectionError}
        documentsError={documentsSectionError}
        onRetry={handleRefresh}
      />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ChatFeedbackCard
          chat={stats?.chat}
          feedback={stats?.feedback}
          isLoading={isLoading}
          hasError={chatSectionError}
          onRetry={handleRefresh}
        />

        <CrawlerCard
          crawler={stats?.crawler}
          isLoading={isLoading}
          hasError={crawlerSectionError}
          onRetry={handleRefresh}
        />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div id="health-panel" className="scroll-mt-4">
          <HealthPanel
            services={stats?.services ?? null}
            isLoading={isLoading}
            hasError={showInitialStatsError}
            onRetry={handleRefresh}
          />
        </div>

        <RecentDocumentsCard
          documents={recentDocs}
          isLoading={isLoading}
          hasError={showInitialDocsError}
          onRetry={handleRefresh}
          onUploadClick={() => setIsUploadOpen(true)}
        />
      </div>

      <DocumentUploadModal
        open={isUploadOpen}
        onOpenChange={setIsUploadOpen}
        onSuccess={handleRefresh}
      />
    </div>
  )
}
