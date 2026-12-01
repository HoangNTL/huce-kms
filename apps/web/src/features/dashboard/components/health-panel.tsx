"use client"

import { Cpu, Database, HardDrive, Layers, Server } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import type { ServiceStatus } from "../types"
import { SectionErrorState } from "./section-error-card"

interface HealthPanelProps {
  services: ServiceStatus[] | null
  isLoading: boolean
  hasError: boolean
  onRetry: () => void
}

function getServiceIcon(name: string) {
  const lower = name.toLowerCase()
  if (lower.includes("postgres") || lower.includes("database")) {
    return {
      icon: Database,
      bg: "bg-blue-50 text-blue-600 border-blue-100 dark:bg-blue-950/50 dark:text-blue-400 dark:border-blue-900",
      role: "Cơ sở dữ liệu quan hệ",
    }
  }
  if (lower.includes("qdrant") || lower.includes("vector")) {
    return {
      icon: Layers,
      bg: "bg-emerald-50 text-emerald-600 border-emerald-100 dark:bg-emerald-950/50 dark:text-emerald-400 dark:border-emerald-900",
      role: "Cơ sở dữ liệu vector RAG",
    }
  }
  if (lower.includes("minio") || lower.includes("storage")) {
    return {
      icon: HardDrive,
      bg: "bg-cyan-50 text-cyan-600 border-cyan-100 dark:bg-cyan-950/50 dark:text-cyan-400 dark:border-cyan-900",
      role: "Kho lưu trữ đối tượng S3/MinIO",
    }
  }
  if (lower.includes("fastapi") || lower.includes("backend")) {
    return {
      icon: Server,
      bg: "bg-indigo-50 text-indigo-600 border-indigo-100 dark:bg-indigo-950/50 dark:text-indigo-400 dark:border-indigo-900",
      role: "Cổng giao tiếp API hệ thống",
    }
  }
  if (
    lower.includes("gemini") ||
    lower.includes("groq") ||
    lower.includes("openrouter") ||
    lower.includes("ai")
  ) {
    return {
      icon: Cpu,
      bg: "bg-amber-50 text-amber-600 border-amber-100 dark:bg-amber-950/50 dark:text-amber-400 dark:border-amber-900",
      role: "Nhà cung cấp mô hình AI",
    }
  }
  return {
    icon: Server,
    bg: "bg-slate-50 text-slate-600 border-slate-100 dark:bg-slate-900 dark:text-slate-400 dark:border-slate-800",
    role: "Dịch vụ hệ thống",
  }
}

function getStatusVisual(status?: string | null) {
  switch (status) {
    case "healthy":
      return {
        label: "Sẵn sàng",
        dot: "bg-emerald-500",
        ping: true,
        badge:
          "border-emerald-200/80 bg-emerald-50/80 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300",
      }
    case "degraded":
      return {
        label: "Suy giảm",
        dot: "bg-amber-500",
        ping: false,
        badge:
          "border-amber-300/80 bg-amber-50/80 text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300",
      }
    case "down":
      return {
        label: "Ngưng hoạt động",
        dot: "bg-red-500",
        ping: false,
        badge:
          "border-red-200/80 bg-red-50/80 text-red-700 dark:border-red-800 dark:bg-red-950/60 dark:text-red-300",
      }
    default:
      return {
        label: "Không xác định",
        dot: "bg-slate-400",
        ping: false,
        badge:
          "border-slate-200 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300",
      }
  }
}

function formatCooldownTime(iso?: string | null): string | null {
  if (!iso) return null
  const parsed = Date.parse(iso)
  if (Number.isNaN(parsed)) return null
  return new Intl.DateTimeFormat("vi-VN", {
    timeZone: "Asia/Ho_Chi_Minh",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date(parsed))
}

export function HealthPanel({
  services,
  isLoading,
  hasError,
  onRetry,
}: HealthPanelProps) {
  return (
    <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Sức khỏe Dịch vụ &amp; AI Providers
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2.5 px-5 pb-4 text-xs">
        {isLoading ? (
          <div className="space-y-2.5">
            {Array.from({ length: 5 }).map((_, idx) => (
              <div
                key={idx}
                className="flex items-center justify-between rounded-xl border border-border/80 p-3"
              >
                <div className="flex items-center gap-3">
                  <Skeleton className="h-9 w-9 rounded-lg" />
                  <div className="space-y-1.5">
                    <Skeleton className="h-4 w-32" />
                    <Skeleton className="h-3 w-40" />
                  </div>
                </div>
                <Skeleton className="h-6 w-20 rounded-md" />
              </div>
            ))}
          </div>
        ) : hasError ? (
          <SectionErrorState
            message="Không thể kiểm tra sức khỏe dịch vụ nền tảng."
            onRetry={onRetry}
          />
        ) : services && services.length > 0 ? (
          services.map((svc) => {
            const visual = getStatusVisual(svc.status)
            const meta = getServiceIcon(svc.name)
            const ServiceIcon = meta.icon
            const latency =
              svc.latency_ms != null && typeof svc.latency_ms === "number"
                ? `${svc.latency_ms} ms`
                : null
            const cooldownText = formatCooldownTime(svc.cooldown_until)

            return (
              <div
                key={svc.name}
                className="flex items-center justify-between gap-2 rounded-xl border border-border/80 bg-surface/50 p-3 transition-colors hover:bg-surface-hover/70"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <div
                    className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border ${meta.bg}`}
                  >
                    <ServiceIcon className="h-4.5 w-4.5" />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate font-semibold text-heading">
                        {svc.name}
                      </span>
                      <span className="relative flex h-2 w-2 shrink-0">
                        {visual.ping && (
                          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                        )}
                        <span
                          className={`relative inline-flex h-2 w-2 rounded-full ${visual.dot}`}
                        />
                      </span>
                    </div>
                    <p className="truncate text-2xs text-muted">
                      {svc.details || meta.role}
                      {cooldownText ? ` (đến ${cooldownText})` : ""}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {latency && (
                    <span className="rounded-md border border-border bg-muted/30 px-2 py-0.5 text-2xs font-mono text-muted">
                      {latency}
                    </span>
                  )}
                  <Badge
                    variant="outline"
                    className={`text-2xs font-medium ${visual.badge}`}
                  >
                    {visual.label}
                  </Badge>
                </div>
              </div>
            )
          })
        ) : (
          <p className="py-4 text-center text-xs text-muted">
            Chưa nhận được phản hồi từ dịch vụ theo dõi.
          </p>
        )}
      </CardContent>
    </Card>
  )
}
