"use client"

import * as React from "react"
import Link from "next/link"
import { AlertCircle, Plus, RefreshCw, Sparkles } from "lucide-react"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Button } from "@/components/ui/button"
import { LoadingSpinner } from "@/components/shared/loading-spinner"
import {
  ChatComposer,
  CitationDetailModal,
  CitationList,
  FeedbackButtons,
  MarkdownContent,
  useRAGStream,
  type ChatCategoryOption,
  type Citation,
} from "@/features/chat"
import { categoryService } from "@/features/categories"
import { ROUTES } from "@/constants/routes"
import { cn } from "@/lib/utils"

interface ChatDetailPageProps {
  params: Promise<{ id: string }>
}

export default function ChatDetailPage({ params }: ChatDetailPageProps) {
  const resolvedParams = React.use(params)
  const threadId = resolvedParams.id
  return <ChatDetailView key={threadId} threadId={threadId} />
}

function ChatDetailView({ threadId }: { threadId: string }) {
  const {
    messages,
    isLoading,
    isLoadingHistory,
    historyError,
    rateLimitSeconds,
    sendMessage,
    stopStreaming,
    retryLastTurn,
    reloadHistory,
    submitFeedback,
  } = useRAGStream(threadId)
  const scrollContainerRef = React.useRef<HTMLDivElement>(null)
  const isNearBottomRef = React.useRef(true)
  const [activeCitation, setActiveCitation] = React.useState<Citation | null>(null)
  const [categories, setCategories] = React.useState<ChatCategoryOption[]>([])
  const [selectedCategoryId, setSelectedCategoryId] = React.useState<string>(() => {
    if (typeof window === "undefined") return ""
    try {
      const raw = sessionStorage.getItem("huce_pending_query")
      if (!raw) return ""
      const parsed = JSON.parse(raw) as { threadId?: unknown; categoryId?: unknown }
      if (
        parsed &&
        typeof parsed === "object" &&
        (!parsed.threadId || parsed.threadId === threadId) &&
        typeof parsed.categoryId === "string"
      ) {
        return parsed.categoryId
      }
    } catch {
      // Ignore storage read error
    }
    return ""
  })

  // Load categories for the optional scope filter (non-blocking); reset selection if category no longer exists
  React.useEffect(() => {
    let cancelled = false
    categoryService
      .getCategories()
      .then((items) => {
        if (cancelled || !Array.isArray(items)) return
        const mapped = items.map((c) => ({ id: String(c.id), name: c.name }))
        setCategories(mapped)
        setSelectedCategoryId((prev) =>
          prev && !mapped.some((c) => c.id === prev) ? "" : prev
        )
      })
      .catch(() => {
        // Non-blocking: hide category selector, sending questions still works
        if (!cancelled) {
          setCategories([])
          setSelectedCategoryId("")
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Check and consume initial pending query if redirected from new chat page
  const hasTriggeredInitial = React.useRef(false)
  React.useEffect(() => {
    if (hasTriggeredInitial.current || isLoadingHistory) return
    try {
      const raw = sessionStorage.getItem("huce_pending_query")
      if (!raw) return

      let pendingQuery = raw
      let pendingThreadId: string | null = null
      let pendingCategoryId: string | undefined
      try {
        const parsed = JSON.parse(raw) as {
          threadId?: unknown
          query?: unknown
          categoryId?: unknown
        }
        if (parsed && typeof parsed === "object" && typeof parsed.query === "string") {
          pendingQuery = parsed.query
          pendingThreadId = typeof parsed.threadId === "string" ? parsed.threadId : null
          pendingCategoryId =
            typeof parsed.categoryId === "string" && parsed.categoryId
              ? parsed.categoryId
              : undefined
        }
      } catch {
        // Legacy plain-string payload fallback
      }

      if (pendingThreadId && pendingThreadId !== threadId) {
        return
      }

      sessionStorage.removeItem("huce_pending_query")
      hasTriggeredInitial.current = true
      isNearBottomRef.current = true
      if (pendingQuery.trim()) {
        sendMessage(pendingQuery, pendingCategoryId)
      }
    } catch {
      // Ignore storage error
    }
  }, [threadId, sendMessage, isLoadingHistory])

  const handleScroll = React.useCallback(() => {
    const el = scrollContainerRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    isNearBottomRef.current = distanceFromBottom < 120
  }, [])

  // Scroll only the inner message container (never ancestor layout/main/window)
  React.useEffect(() => {
    const el = scrollContainerRef.current
    if (!el || !isNearBottomRef.current) return
    el.scrollTop = el.scrollHeight
  }, [messages, isLoading])

  const handleSend = (content: string) => {
    isNearBottomRef.current = true
    sendMessage(content, selectedCategoryId || undefined)
  }

  return (
    <div className="flex h-full min-h-0 w-full flex-col overflow-hidden">
      {/* Full-width scrollable message area so scrollbar sits cleanly at viewport edge */}
      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 overflow-y-auto"
      >
        <div className="mx-auto w-full max-w-3xl space-y-6 px-4 py-6 sm:px-6">
          {isLoadingHistory ? (
            <div className="flex h-64 items-center justify-center">
              <LoadingSpinner size="sm" label="Đang tải lịch sử hội thoại..." />
            </div>
          ) : historyError === "not_found" ? (
            <div
              role="alert"
              className="flex h-64 flex-col items-center justify-center gap-3 text-center"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-amber-100 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300">
                <AlertCircle className="h-5 w-5" />
              </div>
              <div className="space-y-1">
                <p className="text-sm font-semibold text-heading">Không tìm thấy hội thoại</p>
                <p className="text-xs text-muted">
                  Đoạn hội thoại này có thể đã bị xóa hoặc bạn không có quyền truy cập.
                </p>
              </div>
              <Link href={ROUTES.USER.CHAT}>
                <Button size="sm" className="gap-1.5 bg-brand-primary text-white hover:bg-brand-primary-hover">
                  <Plus className="h-3.5 w-3.5" />
                  <span>Tạo đoạn chat mới</span>
                </Button>
              </Link>
            </div>
          ) : historyError === "network" ? (
            <div
              role="alert"
              className="flex h-64 flex-col items-center justify-center gap-3 text-center"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-destructive/10 text-destructive">
                <AlertCircle className="h-5 w-5" />
              </div>
              <div className="space-y-1">
                <p className="text-sm font-semibold text-heading">Không thể tải lịch sử hội thoại</p>
                <p className="text-xs text-muted">
                  Vui lòng kiểm tra kết nối mạng và thử lại.
                </p>
              </div>
              <Button size="sm" variant="outline" onClick={reloadHistory} className="gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" />
                <span>Thử lại</span>
              </Button>
            </div>
          ) : messages.length === 0 ? (
            <div className="flex h-64 flex-col items-center justify-center gap-2 text-center text-xs text-muted">
              <p className="text-sm font-medium text-heading">Bắt đầu phiên hỏi đáp</p>
              <p className="text-xs text-muted">Nhập câu hỏi bên dưới để tra cứu thông tin nhanh chóng.</p>
            </div>
          ) : (
            messages.map((msg, msgIndex) => {
              const isLastRetryable =
                msgIndex === messages.length - 1 &&
                msg.role === "assistant" &&
                (msg.status === "error" || msg.status === "stopped") &&
                !isLoading

              return (
              <div
                key={msg.id}
                className={cn(
                  "flex items-start gap-3 text-sm",
                  msg.role === "user" ? "justify-end" : "justify-start"
                )}
              >
                {/* Assistant AI Avatar */}
                {msg.role === "assistant" && (
                  <Avatar className="mt-0.5 h-8 w-8 shrink-0 border border-border shadow-xs">
                    <AvatarFallback className="bg-brand-primary text-white">
                      <Sparkles className="h-4 w-4" />
                    </AvatarFallback>
                  </Avatar>
                )}

                {/* Bubble */}
                <div
                  className={cn(
                    "max-w-[88%] rounded-2xl p-4 shadow-xs sm:p-5",
                    msg.role === "user"
                      ? "rounded-tr-xs bg-brand-primary text-white"
                      : "w-full space-y-3 rounded-tl-xs border border-border bg-surface text-heading"
                  )}
                >
                  {/* Content or Loader */}
                  {msg.role === "assistant" && !msg.content ? (
                    <LoadingSpinner
                      size="sm"
                      label="Đang đối chứng tài liệu và suy luận câu trả lời..."
                      className="justify-start text-xs text-slate-500"
                    />
                  ) : msg.role === "assistant" ? (
                    <MarkdownContent
                      content={msg.content}
                      citations={msg.citations}
                      onCitationClick={(idx) => {
                        const target = msg.citations?.[idx]
                        if (target) setActiveCitation(target)
                      }}
                    />
                  ) : (
                    <div className="text-xs leading-relaxed whitespace-pre-wrap sm:text-sm">
                      {msg.content}
                    </div>
                  )}

                  {/* Structured Source Cards for assistant */}
                  {msg.role === "assistant" && msg.citations && msg.citations.length > 0 && (
                    <CitationList
                      citations={msg.citations}
                      answerContent={msg.content}
                      onSelectCitation={(idx) => {
                        const target = msg.citations?.[idx]
                        if (target) setActiveCitation(target)
                      }}
                    />
                  )}

                  {/* Assistant actions: Copy, Retry (failed/stopped only), Feedback */}
                  {msg.role === "assistant" && msg.content && (
                    <div className="flex items-center justify-between border-t border-border/30 pt-2">
                      <div className="flex items-center gap-2">
                        <span className="text-3xs text-muted">{msg.created_at}</span>
                        {msg.status === "stopped" && (
                          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-3xs font-medium text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
                            Đã dừng
                          </span>
                        )}
                        {isLastRetryable && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={rateLimitSeconds > 0}
                            onClick={() => retryLastTurn(selectedCategoryId || undefined)}
                            className="h-6 gap-1 px-2 text-3xs font-medium"
                          >
                            <RefreshCw className="h-3 w-3" />
                            <span>Thử lại</span>
                          </Button>
                        )}
                      </div>
                      <FeedbackButtons
                        messageId={msg.id}
                        contentToCopy={msg.content}
                        initialFeedback={msg.feedback}
                        onFeedback={submitFeedback}
                      />
                    </div>
                  )}
                </div>
              </div>
              )
            })
          )}
        </div>
      </div>

      {/* Shared Citation Detail Modal */}
      <CitationDetailModal
        citation={activeCitation}
        open={activeCitation !== null}
        onOpenChange={(open) => {
          if (!open) setActiveCitation(null)
        }}
      />

      {/* Input Composer pinned cleanly at bottom */}
      <div className="w-full shrink-0 px-4 pt-2 pb-4 sm:px-6">
        <div className="mx-auto w-full max-w-3xl">
          <ChatComposer
            onSend={handleSend}
            onStop={stopStreaming}
            isStreaming={isLoading}
            disabled={isLoading || isLoadingHistory || historyError === "not_found"}
            cooldownSeconds={rateLimitSeconds}
            categories={categories}
            selectedCategoryId={selectedCategoryId}
            onCategoryChange={setSelectedCategoryId}
          />
        </div>
      </div>
    </div>
  )
}
