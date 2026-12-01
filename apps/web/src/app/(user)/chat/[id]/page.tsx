"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { Sparkles, Trash2 } from "lucide-react"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Button } from "@/components/ui/button"
import { LoadingSpinner } from "@/components/shared/loading-spinner"
import { toast } from "@/components/ui/sonner"
import { ROUTES } from "@/constants/routes"
import {
  ChatComposer,
  CitationDetailModal,
  CitationList,
  FeedbackButtons,
  MarkdownContent,
  chatService,
  notifyConversationsUpdated,
  useRAGStream,
  type Citation,
} from "@/features/chat"
import { cn } from "@/lib/utils"

interface ChatDetailPageProps {
  params: Promise<{ id: string }>
}

export default function ChatDetailPage({ params }: ChatDetailPageProps) {
  const resolvedParams = React.use(params)
  const threadId = resolvedParams.id
  const router = useRouter()
  const {
    title,
    messages,
    isLoading,
    isLoadingHistory,
    isPersistedThread,
    sendMessage,
    submitFeedback,
  } = useRAGStream(threadId)
  const messagesEndRef = React.useRef<HTMLDivElement>(null)
  const [activeCitation, setActiveCitation] = React.useState<Citation | null>(null)
  const [deleting, setDeleting] = React.useState(false)

  // Check and consume initial pending query if redirected from new chat page
  const hasTriggeredInitial = React.useRef(false)
  React.useEffect(() => {
    if (hasTriggeredInitial.current || isLoadingHistory) return
    try {
      const pending = sessionStorage.getItem("huce_pending_query")
      if (pending) {
        sessionStorage.removeItem("huce_pending_query")
        hasTriggeredInitial.current = true
        sendMessage(pending)
      }
    } catch {
      // Ignore storage error
    }
  }, [sendMessage, isLoadingHistory])

  // Scroll to bottom on new messages or streamed tokens
  React.useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages, isLoading])

  const handleSend = (content: string) => {
    sendMessage(content)
  }

  const handleDeleteConversation = async () => {
    if (deleting) return
    setDeleting(true)
    try {
      if (isPersistedThread) {
        await chatService.deleteConversation(threadId)
        notifyConversationsUpdated()
      } else {
        try {
          localStorage.removeItem(`huce_chat_thread_${threadId}`)
        } catch {
          // Ignore
        }
      }
      toast.success("Đã xóa đoạn chat")
      router.push(ROUTES.USER.CHAT)
    } catch {
      toast.error("Không thể xóa đoạn chat")
      setDeleting(false)
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col justify-between p-4 sm:p-6 lg:p-8">
      {/* Thread title header */}
      <div className="mb-4 flex items-center justify-between gap-3 border-b border-border/50 pb-3">
        <span className="truncate text-xs font-medium text-muted">{title}</span>
        {messages.length > 0 && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={handleDeleteConversation}
            disabled={deleting || isLoading}
            className="h-7 shrink-0 gap-1.5 px-2 text-xs text-muted hover:text-destructive"
            title="Xóa đoạn chat này"
          >
            <Trash2 className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Xóa</span>
          </Button>
        )}
      </div>

      {/* Message history */}
      <div className="flex-1 space-y-6 overflow-y-auto pb-6">
        {isLoadingHistory ? (
          <div className="flex h-64 items-center justify-center">
            <LoadingSpinner size="sm" label="Đang tải lịch sử hội thoại..." />
          </div>
        ) : messages.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center gap-2 text-center text-xs text-muted">
            <p className="text-sm font-medium text-heading">Bắt đầu phiên hỏi đáp</p>
            <p className="text-xs text-muted">Nhập câu hỏi bên dưới để tra cứu thông tin nhanh chóng.</p>
          </div>
        ) : (
          messages.map((msg) => (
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

                {/* Assistant actions: Copy, Feedback */}
                {msg.role === "assistant" && msg.content && (
                  <div className="flex items-center justify-between border-t border-border/30 pt-2">
                    <span className="text-3xs text-muted">{msg.created_at}</span>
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
          ))
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Shared Citation Detail Modal */}
      <CitationDetailModal
        citation={activeCitation}
        open={activeCitation !== null}
        onOpenChange={(open) => {
          if (!open) setActiveCitation(null)
        }}
      />

      {/* Input Composer */}
      <div className="sticky bottom-4 w-full pt-4">
        <ChatComposer onSend={handleSend} disabled={isLoading || isLoadingHistory} />
      </div>
    </div>
  )
}
