"use client"

import {
  AlertCircle,
  FileText,
  HardDrive,
  Layers,
  Users,
} from "lucide-react"
import { Card } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { formatBytes } from "@/lib/utils"
import type { DashboardStats } from "../types"

interface StatCardsProps {
  stats: DashboardStats | null
  isLoading: boolean
  hasRequestError: boolean
  onRetry: () => void
}

export function StatCards({
  stats,
  isLoading,
  hasRequestError,
  onRetry,
}: StatCardsProps) {
  if (isLoading) {
    return (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, idx) => (
          <Card
            key={idx}
            className="rounded-xl border border-border bg-surface p-4 shadow-xs"
          >
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <Skeleton className="h-3.5 w-28" />
                <Skeleton className="h-4 w-4 rounded" />
              </div>
              <Skeleton className="h-7 w-20" />
              <Skeleton className="h-3 w-24" />
            </div>
          </Card>
        ))}
      </div>
    )
  }

  const errorSet = new Set(stats?.errors ?? [])
  const docsFailed = hasRequestError || !stats || errorSet.has("documents")
  const catalogFailed = hasRequestError || !stats || errorSet.has("catalog")

  const indexedCount = stats ? (stats.indexed_documents ?? stats.total_documents) : 0
  const avgChunksPerDoc =
    !docsFailed && stats && indexedCount > 0
      ? Math.round(stats.total_chunks / indexedCount)
      : null

  const metrics = [
    {
      title: "Tổng số tài liệu",
      failed: docsFailed,
      value: stats ? stats.total_documents.toLocaleString() : "—",
      subText:
        !catalogFailed && stats
          ? `${stats.total_categories} danh mục`
          : null,
      icon: FileText,
    },
    {
      title: "Đoạn đã lập chỉ mục",
      failed: catalogFailed,
      value: stats ? stats.total_chunks.toLocaleString() : "—",
      subText: avgChunksPerDoc ? `TB ${avgChunksPerDoc} đoạn/tài liệu` : null,
      icon: Layers,
    },
    {
      title: "Người dùng hệ thống",
      failed: catalogFailed,
      value: stats ? stats.total_users.toLocaleString() : "—",
      subText: stats ? `${stats.active_users} đã kích hoạt` : null,
      icon: Users,
    },
    {
      title: "Dung lượng lưu trữ",
      failed: docsFailed,
      value: stats ? formatBytes(stats.total_file_size_bytes) : "—",
      subText: stats ? `${stats.total_documents.toLocaleString()} tệp` : null,
      icon: HardDrive,
    },
  ]

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {metrics.map((item) => {
        const Icon = item.icon
        return (
          <Card
            key={item.title}
            className="rounded-xl border border-border bg-surface p-4 gap-0 shadow-xs"
          >
            {item.failed ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <p className="text-xs font-medium text-muted-foreground">{item.title}</p>
                  <AlertCircle className="h-4 w-4 text-destructive" />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-semibold text-destructive">Lỗi tải dữ liệu</p>
                  <button
                    type="button"
                    onClick={onRetry}
                    className="cursor-pointer text-xs font-medium text-brand-primary hover:underline"
                  >
                    Thử lại
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-medium text-muted-foreground">{item.title}</p>
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-brand-primary/8 text-brand-primary dark:bg-sky-400/10 dark:text-sky-400">
                    <Icon className="h-3.5 w-3.5" />
                  </div>
                </div>

                <p className="font-heading text-2xl font-bold tracking-tight tabular-nums text-heading">
                  {item.value}
                </p>

                {item.subText && (
                  <p className="text-xs text-muted-foreground">{item.subText}</p>
                )}
              </div>
            )}
          </Card>
        )
      })}
    </div>
  )
}
