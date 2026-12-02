"use client"

import { ThumbsDown, ThumbsUp } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import type { ChatStats, FeedbackStats } from "../types"
import { SectionErrorState } from "./section-error-card"

interface ChatFeedbackCardProps {
  chat: ChatStats | null | undefined
  feedback: FeedbackStats | null | undefined
  isLoading: boolean
  hasError: boolean
  onRetry: () => void
}

export function ChatFeedbackCard({
  chat,
  feedback,
  isLoading,
  hasError,
  onRetry,
}: ChatFeedbackCardProps) {
  const satisfactionText =
    feedback && feedback.satisfaction_rate != null
      ? `${Math.round(feedback.satisfaction_rate * 100)}%`
      : "N/A"

  return (
    <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Hỏi đáp AI &amp; đánh giá
        </CardTitle>
      </CardHeader>
      <CardContent className="px-5 pb-4">
        {isLoading ? (
          <div className="grid grid-cols-2 gap-2.5">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-16 rounded-xl" />
            ))}
          </div>
        ) : hasError || !chat || !feedback ? (
          <SectionErrorState
            message="Không thể tải thống kê hỏi đáp và đánh giá."
            onRetry={onRetry}
            compact
          />
        ) : (
          <div className="divide-y divide-border/70 border-t border-border/70">
            <div className="grid grid-cols-2 divide-x divide-border/70">
              <div className="py-3 pr-4">
                <p className="text-2xs font-medium text-muted-foreground">Hôm nay</p>
                <p className="mt-1 font-heading text-xl font-bold tabular-nums text-heading">
                  {chat.questions_today.toLocaleString()}
                </p>
              </div>

              <div className="py-3 pl-4">
                <p className="text-2xs font-medium text-muted-foreground">7 ngày qua</p>
                <p className="mt-1 font-heading text-xl font-bold tabular-nums text-heading">
                  {chat.questions_last_7_days.toLocaleString()}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 divide-x divide-border/70">
              <div className="pt-3 pr-4 pb-1">
                <p className="text-2xs font-medium text-muted-foreground">
                  Tổng phiên (tất cả)
                </p>
                <p className="mt-1 font-heading text-xl font-bold tabular-nums text-heading">
                  {chat.total_conversations.toLocaleString()}
                </p>
              </div>

              <div className="pt-3 pl-4 pb-1">
                <div className="flex items-center justify-between gap-1">
                  <p className="text-2xs font-medium text-muted-foreground">Tỷ lệ hài lòng</p>
                  <span
                    className="text-2xs text-muted-foreground"
                    title={
                      feedback.sample_size > 0 && feedback.sample_size < 10
                        ? "Cỡ mẫu phản hồi còn nhỏ, tỷ lệ có thể biến động mạnh"
                        : undefined
                    }
                  >
                    {feedback.sample_size.toLocaleString()} phản hồi
                    {feedback.sample_size > 0 && feedback.sample_size < 10
                      ? " · mẫu nhỏ"
                      : ""}
                  </span>
                </div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <p className="font-heading text-xl font-bold tabular-nums text-heading">
                    {satisfactionText}
                  </p>
                  <div className="flex items-center gap-2 text-2xs text-muted-foreground">
                    <span className="inline-flex items-center gap-0.5 text-emerald-600 dark:text-emerald-400">
                      <ThumbsUp className="h-3 w-3" />
                      {feedback.likes}
                    </span>
                    <span className="inline-flex items-center gap-0.5 text-red-600 dark:text-red-400">
                      <ThumbsDown className="h-3 w-3" />
                      {feedback.dislikes}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
