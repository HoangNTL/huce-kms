"use client"

import Link from "next/link"
import { ArrowRight, Globe } from "lucide-react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { ROUTES } from "@/constants/routes"
import type { CrawlerStats } from "../types"
import { SectionErrorState } from "./section-error-card"

interface CrawlerCardProps {
  crawler: CrawlerStats | null | undefined
  isLoading: boolean
  hasError: boolean
  onRetry: () => void
}

export function CrawlerCard({
  crawler,
  isLoading,
  hasError,
  onRetry,
}: CrawlerCardProps) {
  const pendingReviewText =
    crawler && crawler.review_queue_pending != null
      ? crawler.review_queue_pending.toLocaleString()
      : "N/A"

  return (
    <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between px-5 pt-4 pb-3">
        <div>
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Thu thập Dữ liệu (Crawler)
          </CardTitle>
          <CardDescription className="text-xs text-muted">
            Phiên thu thập 7 ngày gần nhất và hàng đợi chờ duyệt
          </CardDescription>
        </div>
        <Link
          href={ROUTES.ADMIN.CRAWLER}
          className="flex items-center gap-1 text-xs font-semibold text-brand-primary hover:underline"
        >
          <span>Quản lý</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </CardHeader>
      <CardContent className="px-5 pb-4">
        {isLoading ? (
          <div className="grid grid-cols-2 gap-2.5">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-16 rounded-xl" />
            ))}
          </div>
        ) : hasError || !crawler ? (
          <SectionErrorState
            message="Không thể tải thống kê thu thập dữ liệu."
            onRetry={onRetry}
            compact
          />
        ) : (
          <div className="grid grid-cols-2 gap-2.5">
            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <div className="flex items-center gap-1.5 text-2xs font-medium text-muted">
                <Globe className="h-3.5 w-3.5 text-brand-primary" />
                <span>Phiên trong 7 ngày</span>
              </div>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {crawler.recent_sessions_7d.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">Chờ duyệt / Hàng đợi</p>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {pendingReviewText}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">Đang chạy</p>
              <p className="mt-1 font-heading text-xl font-bold text-sky-600 dark:text-sky-400">
                {crawler.in_progress_sessions.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">Lỗi / Gián đoạn</p>
              <p
                className={`mt-1 font-heading text-xl font-bold ${
                  crawler.failed_sessions + crawler.interrupted_sessions > 0
                    ? "text-red-600 dark:text-red-400"
                    : "text-heading"
                }`}
              >
                {(crawler.failed_sessions + crawler.interrupted_sessions).toLocaleString()}
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
