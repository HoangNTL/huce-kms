"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { ChatComposer, chatService, type ChatCategoryOption } from "@/features/chat"
import { categoryService } from "@/features/categories"
import { useChatStore } from "@/stores/use-chat-store"
import { ROUTES } from "@/constants/routes"

const suggestionPrompts = [
  {
    title: "Điều kiện xét tốt nghiệp",
    prompt: "Điều kiện để được xét công nhận tốt nghiệp đại học chính quy là gì?",
  },
  {
    title: "Quy định làm đồ án",
    prompt: "Thời gian và quy trình nộp đồ án tốt nghiệp khóa mới nhất được quy định thế nào?",
  },
  {
    title: "Tiêu chuẩn xét học bổng",
    prompt: "Tiêu chuẩn xét cấp học bổng khuyến khích học tập gồm những điều kiện gì?",
  },
]

export default function NewChatPage() {
  const router = useRouter()
  const [creating, setCreating] = React.useState(false)
  const [categories, setCategories] = React.useState<ChatCategoryOption[]>([])
  const [selectedCategoryId, setSelectedCategoryId] = React.useState("")

  React.useEffect(() => {
    let cancelled = false
    categoryService
      .getCategories()
      .then((items) => {
        if (!cancelled && Array.isArray(items)) {
          setCategories(items.map((c) => ({ id: String(c.id), name: c.name })))
        }
      })
      .catch(() => {
        // Non-blocking: composer still works without category filter
      })
    return () => {
      cancelled = true
    }
  }, [])

  const handleSend = React.useCallback(
    async (promptMessage: string) => {
      const trimmed = promptMessage.trim()
      if (!trimmed || creating) return
      setCreating(true)
      try {
        let targetId = `thread-${Date.now()}`
        try {
          const conv = await chatService.createConversation()
          if (conv?.id) {
            targetId = conv.id
            useChatStore.getState().upsertConversation({
              id: conv.id,
              title: conv.title,
              created_at: conv.created_at,
              updated_at: conv.updated_at,
            })
          }
        } catch {
          // Fallback to local thread ID if unauthenticated or offline
        }
        try {
          sessionStorage.setItem(
            "huce_pending_query",
            JSON.stringify({
              threadId: targetId,
              query: trimmed,
              categoryId: selectedCategoryId || undefined,
            })
          )
        } catch {
          // Ignore storage error
        }
        router.push(ROUTES.USER.CHAT_DETAIL(targetId))
      } finally {
        setCreating(false)
      }
    },
    [creating, router, selectedCategoryId]
  )

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center p-4 sm:p-6 lg:p-8">
      {/* Welcome Hero */}
      <div className="my-auto space-y-6 py-6 text-center">
        <div>
          <h1 className="font-heading text-2xl font-bold tracking-tight text-heading sm:text-3xl">
            Tôi có thể giúp gì cho bạn?
          </h1>
        </div>

        {/* Input Composer in Center */}
        <div className="w-full text-left">
          <ChatComposer
            onSend={handleSend}
            disabled={creating}
            categories={categories}
            selectedCategoryId={selectedCategoryId}
            onCategoryChange={setSelectedCategoryId}
          />
        </div>

        {/* Compact 1-line suggestion chips */}
        <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
          {suggestionPrompts.map((item, idx) => (
            <button
              key={idx}
              type="button"
              disabled={creating}
              onClick={() => handleSend(item.prompt)}
              className="inline-flex cursor-pointer items-center rounded-full border border-slate-200/80 bg-surface px-3.5 py-1.5 text-xs text-muted shadow-2xs transition-all hover:border-brand-primary/40 hover:bg-brand-primary/5 hover:text-brand-primary disabled:opacity-50"
            >
              <span>{item.title}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
