"use client"

import { Cpu, Database, HardDrive, Layers, Server } from "lucide-react"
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

function getServiceMeta(name: string) {
  const lower = name.toLowerCase()
  if (lower.includes("postgres") || lower.includes("database")) {
    return { icon: Database, role: "Cơ sở dữ liệu quan hệ" }
  }
  if (lower.includes("qdrant") || lower.includes("vector")) {
    return { icon: Layers, role: "Cơ sở dữ liệu vector RAG" }
  }
  if (lower.includes("minio") || lower.includes("storage")) {
    return { icon: HardDrive, role: "Kho lưu trữ tệp S3/MinIO" }
  }
  if (lower.includes("fastapi") || lower.includes("backend")) {
    return { icon: Server, role: "Cổng giao tiếp API hệ thống" }
  }
  if (
    lower.includes("gemini") ||
    lower.includes("groq") ||
    lower.includes("openrouter") ||
    lower.includes("openai") ||
    lower.includes(" ai")
  ) {
    return { icon: Cpu, role: "Nhà cung cấp AI" }
  }
  return { icon: Server, role: "Dịch vụ hệ thống" }
}

function getStatusVisual(status?: string | null) {
  switch (status) {
    case "healthy":
      return {
        label: "Sẵn sàng",
        dot: "bg-emerald-500",
        text: "text-emerald-700 dark:text-emerald-300",
      }
    case "degraded":
      return {
        label: "Suy giảm",
        dot: "bg-amber-500",
        text: "text-amber-700 dark:text-amber-300",
      }
    case "down":
      return {
        label: "Ngưng hoạt động",
        dot: "bg-red-500",
        text: "text-red-700 dark:text-red-300",
      }
    default:
      return {
        label: "Không xác định",
        dot: "bg-slate-400",
        text: "text-muted-foreground",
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
  const totalCount = services?.length ?? 0
  const healthyCount = (services ?? []).filter((s) => s.status === "healthy").length
  const allHealthy = totalCount > 0 && healthyCount === totalCount

  return (
    <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between gap-2 px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Trạng thái dịch vụ
        </CardTitle>
        {!isLoading && !hasError && totalCount > 0 && (
          <span
            className={`text-xs font-medium tabular-nums ${
              allHealthy
                ? "text-emerald-700 dark:text-emerald-400"
                : "text-amber-700 dark:text-amber-400"
            }`}
          >
            {healthyCount}/{totalCount} sẵn sàng
          </span>
        )}
      </CardHeader>
      <CardContent className="px-5 pb-4 text-xs">
        {isLoading ? (
          <div className="divide-y divide-border/70">
            {Array.from({ length: 7 }).map((_, idx) => (
              <div key={idx} className="flex items-center justify-between py-2.5">
                <div className="flex items-center gap-2.5">
                  <Skeleton className="h-4 w-4 rounded" />
                  <Skeleton className="h-3.5 w-36" />
                </div>
                <Skeleton className="h-3.5 w-14 rounded" />
              </div>
            ))}
          </div>
        ) : hasError ? (
          <SectionErrorState
            message="Không thể kiểm tra trạng thái dịch vụ nền tảng."
            onRetry={onRetry}
          />
        ) : services && services.length > 0 ? (
          <div className="divide-y divide-border/70">
            {services.map((svc) => {
              const visual = getStatusVisual(svc.status)
              const meta = getServiceMeta(svc.name)
              const ServiceIcon = meta.icon
              const isHealthy = svc.status === "healthy"
              const latency =
                svc.latency_ms != null && typeof svc.latency_ms === "number"
                  ? `${svc.latency_ms} ms`
                  : null
              const cooldownText = formatCooldownTime(svc.cooldown_until)
              const issueDetail =
                !isHealthy && (svc.details || cooldownText)
                  ? `${svc.details || ""}${cooldownText ? `${svc.details ? " · " : ""}tạm nghỉ đến ${cooldownText}` : ""}`
                  : null

              return (
                <div
                  key={svc.name}
                  title={meta.role}
                  className="flex items-center justify-between gap-2 py-2.5 first:pt-0.5 last:pb-0.5"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <ServiceIcon className="h-4 w-4 shrink-0 text-brand-primary dark:text-sky-400" />
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-heading">{svc.name}</p>
                      {issueDetail && (
                        <p className="truncate text-2xs text-muted-foreground">{issueDetail}</p>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2.5">
                    {latency && (
                      <span className="font-mono text-2xs tabular-nums text-muted-foreground">
                        {latency}
                      </span>
                    )}
                    {isHealthy ? (
                      <span
                        title={visual.label}
                        aria-label={visual.label}
                        className={`h-2 w-2 shrink-0 rounded-full ${visual.dot}`}
                      />
                    ) : (
                      <span
                        className={`inline-flex items-center gap-1.5 text-2xs font-medium ${visual.text}`}
                      >
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${visual.dot}`} />
                        <span>{visual.label}</span>
                      </span>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        ) : (
          <p className="py-4 text-center text-xs text-muted-foreground">
            Chưa nhận được phản hồi từ dịch vụ theo dõi.
          </p>
        )}
      </CardContent>
    </Card>
  )
}
