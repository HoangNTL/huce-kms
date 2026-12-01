"use client"

import { AlertTriangle, CheckCircle2, Clock, Loader2, Upload } from "lucide-react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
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
  return (
    <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Trạng thái Lập chỉ mục Tài liệu
        </CardTitle>
        <CardDescription className="text-xs text-muted">
          Theo dõi tiến độ xử lý và phát hiện tài liệu bị lỗi
        </CardDescription>
      </CardHeader>
      <CardContent className="px-5 pb-4">
        {isLoading ? (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-16 rounded-xl" />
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
            <div className="rounded-xl border border-emerald-200/70 bg-emerald-50/60 p-3 dark:border-emerald-900 dark:bg-emerald-950/30">
              <div className="flex items-center gap-1.5 text-2xs font-semibold text-emerald-700 dark:text-emerald-300">
                <CheckCircle2 className="h-3.5 w-3.5" />
                <span>Đã Index</span>
              </div>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {breakdown.indexed.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-sky-200/80 bg-sky-50/70 p-3 dark:border-sky-900 dark:bg-sky-950/30">
              <div className="flex items-center gap-1.5 text-2xs font-semibold text-sky-700 dark:text-sky-300">
                <Loader2 className="h-3.5 w-3.5" />
                <span>Đang xử lý</span>
              </div>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {breakdown.processing.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-amber-200/80 bg-amber-50/70 p-3 dark:border-amber-900 dark:bg-amber-950/30">
              <div className="flex items-center gap-1.5 text-2xs font-semibold text-amber-800 dark:text-amber-300">
                <Clock className="h-3.5 w-3.5" />
                <span>Chờ xử lý</span>
              </div>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {breakdown.pending.toLocaleString()}
              </p>
            </div>

            <div
              className={`rounded-xl border p-3 ${
                breakdown.failed > 0
                  ? "border-red-300 bg-red-50/80 dark:border-red-800 dark:bg-red-950/40"
                  : "border-border bg-surface/60"
              }`}
            >
              <div
                className={`flex items-center gap-1.5 text-2xs font-semibold ${
                  breakdown.failed > 0
                    ? "text-red-700 dark:text-red-300"
                    : "text-muted"
                }`}
              >
                <AlertTriangle className="h-3.5 w-3.5" />
                <span>Thất bại</span>
              </div>
              <p
                className={`mt-1 font-heading text-xl font-bold ${
                  breakdown.failed > 0 ? "text-red-700 dark:text-red-300" : "text-heading"
                }`}
              >
                {breakdown.failed.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border bg-surface/60 p-3">
              <div className="flex items-center gap-1.5 text-2xs font-semibold text-muted">
                <Upload className="h-3.5 w-3.5" />
                <span>Mới tải lên</span>
              </div>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {breakdown.uploaded.toLocaleString()}
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
