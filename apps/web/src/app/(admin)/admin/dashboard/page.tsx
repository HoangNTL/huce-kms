"use client"

import * as React from "react"
import { RefreshCw } from "lucide-react"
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

export default function AdminDashboardPage() {
  const [stats, setStats] = React.useState<DashboardStats | null>(null)
  const [recentDocs, setRecentDocs] = React.useState<DocumentMetadata[]>([])
  const [statsError, setStatsError] = React.useState(false)
  const [docsError, setDocsError] = React.useState(false)
  const [isLoading, setIsLoading] = React.useState(true)
  const [isRefreshing, setIsRefreshing] = React.useState(false)
  const [isUploadOpen, setIsUploadOpen] = React.useState(false)
  const [refreshKey, setRefreshKey] = React.useState(0)

  React.useEffect(() => {
    let ignore = false

    Promise.allSettled([
      dashboardService.getStats(),
      documentService.getDocuments({ page: 1, pageSize: 4 }),
    ]).then(([statsRes, docsRes]) => {
      if (ignore) return

      if (statsRes.status === "fulfilled") {
        setStats(statsRes.value)
        setStatsError(false)
      } else {
        setStatsError(true)
        toast.error("Không thể tải thống kê hệ thống", {
          description: "Vui lòng kiểm tra kết nối máy chủ và thử lại.",
        })
      }

      if (docsRes.status === "fulfilled") {
        setRecentDocs(docsRes.value.items || [])
        setDocsError(false)
      } else {
        setDocsError(true)
        toast.error("Không thể tải danh sách tài liệu mới nhất")
      }

      setIsLoading(false)
      setIsRefreshing(false)
    })

    return () => {
      ignore = true
    }
  }, [refreshKey])

  // Auto-refresh every 45s while tab is visible (pauses when tab is hidden)
  React.useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        setRefreshKey((prev) => prev + 1)
      }
    }, AUTO_REFRESH_INTERVAL_MS)

    return () => window.clearInterval(timer)
  }, [])

  const handleRefresh = React.useCallback(() => {
    setIsRefreshing(true)
    setRefreshKey((prev) => prev + 1)
  }, [])

  const partialErrors = React.useMemo(
    () => new Set(stats?.errors ?? []),
    [stats?.errors]
  )
  const documentsSectionError = statsError || partialErrors.has("documents")
  const chatSectionError = statsError || partialErrors.has("chat")
  const crawlerSectionError = statsError || partialErrors.has("crawler")

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
          Tổng quan Hệ thống
        </h1>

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
        hasRequestError={statsError}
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
          hasError={statsError}
          onRetry={handleRefresh}
        />

        <RecentDocumentsCard
          documents={recentDocs}
          isLoading={isLoading}
          hasError={docsError}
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
