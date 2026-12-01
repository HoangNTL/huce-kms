"use client"

import { MessageSquare, ThumbsDown, ThumbsUp } from "lucide-react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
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
    <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="px-5 pt-4 pb-3">
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="font-heading text-sm font-bold text-heading">
              Hỏi đáp AI &amp; Đánh giá
            </CardTitle>
            <CardDescription className="text-xs text-muted">
              Lượt câu hỏi người dùng và mức độ hài lòng câu trả lời
            </CardDescription>
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-brand-primary/20 bg-brand-primary/10 text-brand-primary">
            <MessageSquare className="h-4 w-4" />
          </div>
        </div>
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
          <div className="grid grid-cols-2 gap-2.5">
            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">Câu hỏi hôm nay</p>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {chat.questions_today.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">7 ngày gần nhất</p>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {chat.questions_last_7_days.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <p className="text-2xs font-medium text-muted">Tổng phiên hội thoại</p>
              <p className="mt-1 font-heading text-xl font-bold text-heading">
                {chat.total_conversations.toLocaleString()}
              </p>
            </div>

            <div className="rounded-xl border border-border/80 bg-surface/60 p-3">
              <div className="flex items-center justify-between">
                <p className="text-2xs font-medium text-muted">Tỷ lệ hài lòng</p>
                <span className="text-2xs text-muted">
                  {feedback.sample_size.toLocaleString()} phản hồi
                </span>
              </div>
              <div className="mt-1 flex items-baseline justify-between gap-2">
                <p className="font-heading text-xl font-bold text-heading">
                  {satisfactionText}
                </p>
                <div className="flex items-center gap-2 text-2xs text-muted">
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
        )}
      </CardContent>
    </Card>
  )
}
