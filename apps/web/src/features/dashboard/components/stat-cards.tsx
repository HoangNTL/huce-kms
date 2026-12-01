"use client"

import {
  AlertCircle,
  ArrowUpRight,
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
            className="rounded-2xl border border-border bg-surface p-4 py-3.5 shadow-xs"
          >
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <Skeleton className="h-10 w-10 rounded-xl" />
                <Skeleton className="h-5 w-20 rounded-full" />
              </div>
              <div className="space-y-1">
                <Skeleton className="h-7 w-24" />
                <Skeleton className="h-3.5 w-32" />
              </div>
            </div>
          </Card>
        ))}
      </div>
    )
  }

  const errorSet = new Set(stats?.errors ?? [])
  const docsFailed = hasRequestError || !stats || errorSet.has("documents")
  const catalogFailed = hasRequestError || !stats || errorSet.has("catalog")

  const metrics = [
    {
      title: "Tổng số tài liệu",
      failed: docsFailed,
      value: stats ? stats.total_documents.toLocaleString() : "—",
      subBadge:
        !catalogFailed && stats
          ? `${stats.total_categories} danh mục`
          : "Danh mục: N/A",
      icon: FileText,
      squircle: "bg-indigo-50 text-indigo-600 border-indigo-100 dark:bg-indigo-950/50 dark:text-indigo-400 dark:border-indigo-900",
      badgeStyle: "bg-indigo-50 text-indigo-700 border-indigo-200/60 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800",
    },
    {
      title: "Chunks đã Index Vector",
      failed: catalogFailed,
      value: stats ? stats.total_chunks.toLocaleString() : "—",
      subBadge: "Qdrant Vector",
      icon: Layers,
      squircle: "bg-emerald-50 text-emerald-600 border-emerald-100 dark:bg-emerald-950/50 dark:text-emerald-400 dark:border-emerald-900",
      badgeStyle: "bg-emerald-50 text-emerald-700 border-emerald-200/60 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800",
    },
    {
      title: "Người dùng hệ thống",
      failed: catalogFailed,
      value: stats ? stats.total_users.toLocaleString() : "—",
      subBadge: stats ? `${stats.active_users} kích hoạt` : "—",
      icon: Users,
      squircle: "bg-sky-50 text-sky-600 border-sky-100 dark:bg-sky-950/50 dark:text-sky-400 dark:border-sky-900",
      badgeStyle: "bg-sky-50 text-sky-700 border-sky-200/60 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800",
    },
    {
      title: "Dung lượng Kho tri thức",
      failed: docsFailed,
      value: stats ? formatBytes(stats.total_file_size_bytes) : "—",
      subBadge: stats
        ? `${stats.indexed_documents ?? stats.total_documents} đã lập chỉ mục`
        : "—",
      icon: HardDrive,
      squircle: "bg-amber-50 text-amber-600 border-amber-100 dark:bg-amber-950/50 dark:text-amber-400 dark:border-amber-900",
      badgeStyle: "bg-amber-50 text-amber-700 border-amber-200/60 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800",
    },
  ]

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {metrics.map((item) => {
        const Icon = item.icon
        return (
          <Card
            key={item.title}
            className="group relative overflow-hidden rounded-2xl border border-border bg-surface p-4 py-3.5 gap-0 shadow-xs transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md"
          >
            {item.failed ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-destructive/25 bg-destructive/10 text-destructive">
                    <AlertCircle className="h-4.5 w-4.5" />
                  </div>
                  <button
                    type="button"
                    onClick={onRetry}
                    className="cursor-pointer rounded-full border border-destructive/30 bg-destructive/5 px-2.5 py-0.5 text-2xs font-semibold text-destructive hover:bg-destructive/10"
                  >
                    Thử lại
                  </button>
                </div>
                <div className="space-y-0.5">
                  <p className="text-sm font-semibold text-destructive">Lỗi tải dữ liệu</p>
                  <p className="text-xs font-medium text-muted">{item.title}</p>
                </div>
              </div>
            ) : (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <div
                    className={`flex h-10 w-10 items-center justify-center rounded-xl border ${item.squircle} shadow-2xs transition-transform duration-200 group-hover:scale-105`}
                  >
                    <Icon className="h-4.5 w-4.5" />
                  </div>
                  <span
                    className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-2xs font-semibold tracking-tight ${item.badgeStyle}`}
                  >
                    <ArrowUpRight className="h-3 w-3" />
                    {item.subBadge}
                  </span>
                </div>

                <div className="space-y-0.5">
                  <p className="font-heading text-2xl font-extrabold tracking-tight text-heading">
                    {item.value}
                  </p>
                  <p className="text-xs font-semibold text-heading/85">{item.title}</p>
                </div>
              </div>
            )}
          </Card>
        )
      })}
    </div>
  )
}
