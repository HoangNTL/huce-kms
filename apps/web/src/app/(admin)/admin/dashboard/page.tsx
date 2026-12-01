"use client"

import * as React from "react"
import { AlertCircle, RefreshCw } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { toast } from "@/components/ui/sonner"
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
import {
  DocumentUploadModal,
  documentService,
  type DocumentMetadata,
} from "@/features/documents"

const AUTO_REFRESH_INTERVAL_MS = 45_000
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
  const [isUploadOpen, setIsUploadOpen] = React.useState(false)

  const inFlightRef = React.useRef(false)
  const isMountedRef = React.useRef(true)
  const hasStatsRef = React.useRef(false)
  const hasDocsRef = React.useRef(false)

  const fetchDashboard = React.useCallback(async () => {
    if (inFlightRef.current) return
    inFlightRef.current = true

    try {
      const [statsRes, docsRes] = await Promise.allSettled([
        dashboardService.getStats(),
        documentService.getDocuments({ page: 1, pageSize: 4 }),
      ])

      if (!isMountedRef.current) return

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
    } finally {
      inFlightRef.current = false
      if (isMountedRef.current) {
        setIsLoading(false)
        setIsRefreshing(false)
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
      document.removeEventListener("visibilitychange", handleVisibilityChange)
    }
  }, [fetchDashboard])

  const handleRefresh = React.useCallback(() => {
    if (inFlightRef.current) return
    setIsRefreshing(true)
    void fetchDashboard()
  }, [fetchDashboard])

  const partialErrors = React.useMemo(
    () => new Set(stats?.errors ?? []),
    [stats?.errors]
  )
  const showInitialStatsError = statsError && stats === null
  const showInitialDocsError = docsError && !hasLoadedDocs
  const documentsSectionError = showInitialStatsError || partialErrors.has("documents")
  const chatSectionError = showInitialStatsError || partialErrors.has("chat")
  const crawlerSectionError = showInitialStatsError || partialErrors.has("crawler")

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2.5">
          <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
            Tổng quan Hệ thống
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

        <Button
          variant="outline"
          size="sm"
          onClick={handleRefresh}
          disabled={isRefreshing}
          className="h-8 gap-1.5 border-border bg-surface text-xs font-medium text-heading hover:bg-surface-hover"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
          />
          <span>Làm mới</span>
        </Button>
      </div>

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
        <HealthPanel
          services={stats?.services ?? null}
          isLoading={isLoading}
          hasError={showInitialStatsError}
          onRetry={handleRefresh}
        />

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
