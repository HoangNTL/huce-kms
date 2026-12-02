"use client"

import Link from "next/link"
import { ArrowRight } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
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
    <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Thu thập dữ liệu (Crawler)
        </CardTitle>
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
          <div className="divide-y divide-border/70 border-t border-border/70">
            <div className="grid grid-cols-2 divide-x divide-border/70">
              <div className="py-3 pr-4">
                <p className="text-2xs font-medium text-muted-foreground">Phiên 7 ngày qua</p>
                <p
                  className={`mt-1 font-heading text-xl font-bold tabular-nums ${
                    crawler.recent_sessions_7d > 0 ? "text-heading" : "text-muted-foreground"
                  }`}
                >
                  {crawler.recent_sessions_7d.toLocaleString()}
                </p>
              </div>

              {crawler.review_queue_pending && crawler.review_queue_pending > 0 ? (
                <Link
                  href={ROUTES.ADMIN.CRAWLER}
                  className="block py-3 pl-4 transition-colors hover:bg-amber-50/50 dark:hover:bg-amber-950/20"
                >
                  <p className="text-2xs font-semibold text-amber-800 dark:text-amber-300">
                    Chờ duyệt
                  </p>
                  <p className="mt-1 font-heading text-xl font-bold tabular-nums text-amber-700 dark:text-amber-400">
                    {pendingReviewText}
                  </p>
                </Link>
              ) : (
                <div className="py-3 pl-4">
                  <p className="text-2xs font-medium text-muted-foreground">Chờ duyệt</p>
                  <p className="mt-1 font-heading text-xl font-bold tabular-nums text-muted-foreground">
                    {pendingReviewText}
                  </p>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 divide-x divide-border/70">
              <div className="pt-3 pr-4 pb-1">
                <p className="text-2xs font-medium text-muted-foreground">Đang chạy</p>
                <p
                  className={`mt-1 font-heading text-xl font-bold tabular-nums ${
                    crawler.in_progress_sessions > 0
                      ? "text-sky-600 dark:text-sky-400"
                      : "text-muted-foreground"
                  }`}
                >
                  {crawler.in_progress_sessions.toLocaleString()}
                </p>
              </div>

              {crawler.failed_sessions + crawler.interrupted_sessions > 0 ? (
                <Link
                  href={ROUTES.ADMIN.CRAWLER}
                  className="block pt-3 pl-4 pb-1 transition-colors hover:bg-red-50/50 dark:hover:bg-red-950/20"
                >
                  <p className="text-2xs font-semibold text-red-700 dark:text-red-300">
                    Lỗi &amp; gián đoạn
                  </p>
                  <p className="mt-1 font-heading text-xl font-bold tabular-nums text-red-600 dark:text-red-400">
                    {(crawler.failed_sessions + crawler.interrupted_sessions).toLocaleString()}
                  </p>
                </Link>
              ) : (
                <div className="pt-3 pl-4 pb-1">
                  <p className="text-2xs font-medium text-muted-foreground">
                    Lỗi &amp; gián đoạn
                  </p>
                  <p className="mt-1 font-heading text-xl font-bold tabular-nums text-muted-foreground">
                    0
                  </p>
                </div>
              )}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
