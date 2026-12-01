"use client"

import { AlertCircle, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"

interface SectionErrorStateProps {
  message?: string
  onRetry?: () => void
  compact?: boolean
}

export function SectionErrorState({
  message = "Không thể tải dữ liệu mục này.",
  onRetry,
  compact = false,
}: SectionErrorStateProps) {
  return (
    <div
      role="alert"
      className={`flex flex-col items-center justify-center rounded-xl border border-destructive/25 bg-destructive/5 text-center ${
        compact ? "gap-2 px-3 py-4" : "gap-2.5 px-4 py-7"
      }`}
    >
      <div className="flex h-8 w-8 items-center justify-center rounded-full bg-destructive/10 text-destructive">
        <AlertCircle className="h-4 w-4" />
      </div>
      <p className="text-xs font-medium text-heading">{message}</p>
      {onRetry && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={onRetry}
          className="h-7 gap-1.5 border-destructive/30 text-2xs font-medium text-destructive hover:bg-destructive/10"
        >
          <RefreshCw className="h-3 w-3" />
          <span>Thử lại</span>
        </Button>
      )}
    </div>
  )
}
