"use client"

import Link from "next/link"
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, Loader2, Upload } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { ROUTES } from "@/constants/routes"
import type { DocumentStatusBreakdown } from "../types"
import { SectionErrorState } from "./section-error-card"

interface DocumentStatusBreakdownCardProps {
  breakdown: DocumentStatusBreakdown | null | undefined
  isLoading: boolean
  hasError: boolean
  onRetry: () => void
}

export function DocumentStatusBreakdownCard({
  breakdown,
  isLoading,
  hasError,
  onRetry,
}: DocumentStatusBreakdownCardProps) {
  const items = breakdown
    ? [
        {
          key: "uploaded",
          label: "Mới tải lên",
          count: breakdown.uploaded,
          icon: Upload,
          iconColor: "text-indigo-500 dark:text-indigo-400",
          activeCard:
            "border-indigo-200/80 bg-indigo-50/45 dark:border-indigo-900 dark:bg-indigo-950/30",
          activeLabel: "text-indigo-700 dark:text-indigo-300",
          activeValue: "text-heading",
        },
        {
          key: "pending",
          label: "Chờ xử lý",
          count: breakdown.pending,
          icon: Clock,
          iconColor: "text-amber-500 dark:text-amber-400",
          activeCard:
            "border-amber-200/80 bg-amber-50/50 dark:border-amber-900 dark:bg-amber-950/30",
          activeLabel: "text-amber-800 dark:text-amber-300",
          activeValue: "text-heading",
        },
        {
          key: "processing",
          label: "Đang xử lý",
          count: breakdown.processing,
          icon: Loader2,
          iconColor: "text-sky-500 dark:text-sky-400",
          activeCard:
            "border-sky-200/80 bg-sky-50/50 dark:border-sky-900 dark:bg-sky-950/30",
          activeLabel: "text-sky-700 dark:text-sky-300",
          activeValue: "text-heading",
        },
        {
          key: "indexed",
          label: "Đã lập chỉ mục",
          count: breakdown.indexed,
          icon: CheckCircle2,
          iconColor: "text-emerald-600 dark:text-emerald-400",
          activeCard:
            "border-emerald-200/80 bg-emerald-50/45 dark:border-emerald-900 dark:bg-emerald-950/30",
          activeLabel: "text-emerald-700 dark:text-emerald-300",
          activeValue: "text-heading",
        },
        {
          key: "failed",
          label: "Thất bại",
          count: breakdown.failed,
          icon: AlertTriangle,
          iconColor: "text-rose-500 dark:text-rose-400",
          activeCard:
            "border-red-300 bg-red-50/70 dark:border-red-800 dark:bg-red-950/40",
          activeLabel: "text-red-700 dark:text-red-300",
          activeValue: "text-red-700 dark:text-red-300",
        },
      ]
    : []

  return (
    <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Trạng thái xử lý tài liệu
        </CardTitle>
        <Link
          href={ROUTES.ADMIN.DOCUMENTS}
          className="flex items-center gap-1 text-xs font-semibold text-brand-primary hover:underline"
        >
          <span>Quản lý</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </CardHeader>
      <CardContent className="px-5 pb-4">
        {isLoading ? (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-16 rounded-lg" />
            ))}
          </div>
        ) : hasError || !breakdown ? (
          <SectionErrorState
            message="Không thể tải phân bổ trạng thái tài liệu."
            onRetry={onRetry}
            compact
          />
        ) : (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            {items.map((item) => {
              const Icon = item.icon
              const isActive = item.count > 0
              const content = (
                <>
                  <div
                    className={`flex items-center gap-1.5 text-2xs font-semibold ${
                      isActive ? item.activeLabel : "text-muted-foreground"
                    }`}
                  >
                    <Icon
                      className={`h-3.5 w-3.5 shrink-0 ${
                        isActive ? item.iconColor : `${item.iconColor} opacity-75`
                      }`}
                    />
                    <span>{item.label}</span>
                  </div>
                  <p
                    className={`mt-1 font-heading text-xl font-bold tabular-nums ${
                      isActive ? item.activeValue : "text-muted-foreground/75"
                    }`}
                  >
                    {item.count.toLocaleString()}
                  </p>
                </>
              )

              if (isActive) {
                return (
                  <Link
                    key={item.key}
                    href={ROUTES.ADMIN.DOCUMENTS}
                    title={`Xem tài liệu ở trạng thái ${item.label.toLowerCase()}`}
                    className={`block rounded-lg border p-3 transition-opacity hover:opacity-90 ${item.activeCard}`}
                  >
                    {content}
                  </Link>
                )
              }

              return (
                <div
                  key={item.key}
                  className="rounded-lg border border-border bg-surface/60 p-3"
                >
                  {content}
                </div>
              )
            })}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
