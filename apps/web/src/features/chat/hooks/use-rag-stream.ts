"use client"

import * as React from "react"
import type { ChatMessage, Citation } from "../types"
import { useAuthStore } from "@/stores/use-auth-store"
import { useChatStore } from "@/stores/use-chat-store"
import { toast } from "@/components/ui/sonner"
import { API_BASE_URL } from "@/config/env"
import { ApiError, silentRefreshToken } from "@/lib/api-client"
import { decideRetryAction } from "../lib/retry-decision"
import { chatService } from "../services/chat-service"

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function parseRetryAfterSeconds(headerValue: string | null, fallback = 5): number {
  if (!headerValue) return fallback
  const trimmed = headerValue.trim()
  if (!trimmed) return fallback
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
    const parsed = Math.ceil(Number(trimmed))
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : fallback
  }
  const dateMs = Date.parse(trimmed)
  if (!Number.isNaN(dateMs)) {
    const diffSec = Math.ceil((dateMs - Date.now()) / 1000)
    return diffSec >= 1 ? diffSec : 1
  }
  return fallback
}

function formatDisplayTime(isoOrTime?: string): string {
  if (!isoOrTime) {
    return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  }
  const parsed = Date.parse(isoOrTime)
  if (Number.isNaN(parsed)) return isoOrTime
  return new Date(parsed).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
}

export function useRAGStream(threadId: string) {
  const isPersistedThread = UUID_RE.test(threadId)
  const [messages, setMessages] = React.useState<ChatMessage[]>(() => {
    if (isPersistedThread || typeof window === "undefined") return []
    try {
      const stored = localStorage.getItem(`huce_chat_thread_${threadId}`)
      if (stored) {
        const parsed = JSON.parse(stored)
        if (Array.isArray(parsed)) return parsed
      }
    } catch {
      // Ignore storage read error
    }
    return []
  })
  const [loadedThreadId, setLoadedThreadId] = React.useState<string | null>(
    isPersistedThread ? null : threadId
  )
  const [historyError, setHistoryError] = React.useState<"not_found" | "network" | null>(null)
  const [reloadNonce, setReloadNonce] = React.useState(0)
  const [isLoading, setIsLoading] = React.useState(false)
  const [rateLimitSeconds, setRateLimitSeconds] = React.useState(0)
  const isLoadingHistory = isPersistedThread && loadedThreadId !== threadId
  const abortControllerRef = React.useRef<AbortController | null>(null)
  const activeAssistantIdRef = React.useRef<string | null>(null)
  const isMountedRef = React.useRef(true)
  const lastStoppedAtRef = React.useRef<number>(0)

  // Countdown timer for HTTP 429 Retry-After cooldown
  React.useEffect(() => {
    if (rateLimitSeconds <= 0) return
    const timer = window.setInterval(() => {
      setRateLimitSeconds((prev) => (prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [rateLimitSeconds])

  // Register active stream abort callback so deleting this conversation aborts streaming first
  React.useEffect(() => {
    return useChatStore.getState().registerStreamAbort(threadId, () => {
      abortControllerRef.current?.abort()
      abortControllerRef.current = null
      activeAssistantIdRef.current = null
      setIsLoading(false)
    })
  }, [threadId])

  // Abort any in-flight SSE stream on unmount so a previous thread cannot update state/store
  React.useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
      abortControllerRef.current?.abort()
      abortControllerRef.current = null
    }
  }, [])

  // Load existing conversation from PostgreSQL for persisted UUID threads
  React.useEffect(() => {
    if (!isPersistedThread) return
    let cancelled = false

    chatService
      .getConversation(threadId)
      .then((conv) => {
        if (cancelled) return
        setHistoryError(null)
        useChatStore.getState().upsertConversation({
          id: conv.id,
          title: conv.title,
          created_at: conv.created_at,
          updated_at: conv.updated_at,
        })
        const loaded: ChatMessage[] = (conv.messages || []).map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          citations: m.citations || [],
          feedback: m.feedback || undefined,
          created_at: formatDisplayTime(m.created_at),
          status: "complete",
        }))
        setMessages(loaded)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setMessages([])
        if (err instanceof ApiError && err.status === 404) {
          setHistoryError("not_found")
        } else {
          setHistoryError("network")
        }
      })
      .finally(() => {
        if (!cancelled) setLoadedThreadId(threadId)
      })

    return () => {
      cancelled = true
    }
  }, [threadId, isPersistedThread, reloadNonce])

  const reloadHistory = React.useCallback(() => {
    if (!isPersistedThread) return
    setHistoryError(null)
    setLoadedThreadId(null)
    setReloadNonce((n) => n + 1)
  }, [isPersistedThread])

  const saveLegacyLocal = React.useCallback(
    (newMessages: ChatMessage[]) => {
      if (isPersistedThread) return
      try {
        localStorage.setItem(
          `huce_chat_thread_${threadId}`,
          JSON.stringify(newMessages.slice(-50))
        )
      } catch {
        // Ignore storage write error
      }
    },
    [threadId, isPersistedThread]
  )

  const sendMessage = React.useCallback(
    async (
      query: string,
      categoryId?: string | number,
      options?: { replaceLastPair?: boolean }
    ) => {
      const trimmed = query.trim().slice(0, 1000)
      if (!trimmed || isLoading || rateLimitSeconds > 0) return

      const baseMessages =
        options?.replaceLastPair && messages.length >= 2
          ? messages.slice(0, -2)
          : messages

      const tempUserId = `user-${Date.now()}`
      const tempAssistantId = `assistant-${Date.now()}`
      const nowLabel = formatDisplayTime()

      const userMsg: ChatMessage = {
        id: tempUserId,
        role: "user",
        content: trimmed,
        created_at: nowLabel,
      }

      const assistantMsg: ChatMessage = {
        id: tempAssistantId,
        role: "assistant",
        content: "",
        citations: [],
        created_at: nowLabel,
      }

      const recentHistory = baseMessages
        .filter((m) => (m.role === "user" || m.role === "assistant") && m.content.trim().length > 0)
        .slice(-6)
        .map((m) => ({
          role: m.role as "user" | "assistant",
          content: m.content.slice(0, 1500),
        }))

      setMessages([...baseMessages, userMsg, assistantMsg])
      activeAssistantIdRef.current = tempAssistantId
      setIsLoading(true)

      const streamEndpoint = `${API_BASE_URL}/rag/stream`
      const activeToken = useAuthStore.getState().accessToken

      const buildHeaders = (t: string | null) => ({
        "Content-Type": "application/json",
        ...(t ? { Authorization: `Bearer ${t}` } : {}),
      })

      const reqBody = JSON.stringify({
        query: trimmed,
        conversation_id: isPersistedThread ? threadId : null,
        category_id: categoryId || null,
        top_k: 5,
        temperature: 0.3,
        history: recentHistory,
      })

      abortControllerRef.current?.abort()
      const controller = new AbortController()
      abortControllerRef.current = controller

      try {
        let response = await fetch(streamEndpoint, {
          method: "POST",
          credentials: "include",
          headers: buildHeaders(activeToken),
          body: reqBody,
          signal: controller.signal,
        })

        if (response.status === 401) {
          const renewedToken = await silentRefreshToken()
          if (controller.signal.aborted || !isMountedRef.current) return
          if (renewedToken) {
            response = await fetch(streamEndpoint, {
              method: "POST",
              credentials: "include",
              headers: buildHeaders(renewedToken),
              body: reqBody,
              signal: controller.signal,
            })
          }
        }

        if (controller.signal.aborted || !isMountedRef.current) return

        // Handle HTTP 429 before reading stream (never triggers token refresh)
        if (response.status === 429) {
          let errData: { code?: string; message?: string; details?: { max_concurrent?: number } } = {}
          try {
            errData = (await response.json()) as typeof errData
          } catch {
            // Non-JSON 429 body
          }

          const isConcurrentCap = errData.details?.max_concurrent != null

          // After Stop, the server releases the SSE slot asynchronously; retry once briefly
          if (isConcurrentCap && Date.now() - lastStoppedAtRef.current < 2000) {
            await new Promise((resolve) => window.setTimeout(resolve, 350))
            if (controller.signal.aborted || !isMountedRef.current) return
            response = await fetch(streamEndpoint, {
              method: "POST",
              credentials: "include",
              headers: buildHeaders(useAuthStore.getState().accessToken),
              body: reqBody,
              signal: controller.signal,
            })
            if (controller.signal.aborted || !isMountedRef.current) return
            if (response.status === 429) {
              try {
                errData = (await response.json()) as typeof errData
              } catch {
                errData = {}
              }
            }
          }

          if (response.status === 429) {
            const waitSeconds = parseRetryAfterSeconds(response.headers.get("retry-after"), 5)
            const stillConcurrent = errData.details?.max_concurrent != null
            const friendlyMsg = stillConcurrent
              ? `Bạn đang có quá nhiều phiên trả lời đồng thời, vui lòng thử lại sau ${waitSeconds} giây.`
              : `Bạn hỏi quá nhanh, vui lòng thử lại sau ${waitSeconds} giây.`

            setRateLimitSeconds(waitSeconds)
            toast.error(stillConcurrent ? "Quá nhiều phiên đồng thời" : "Vượt giới hạn tốc độ", {
              id: "rag-rate-limit-429",
              description: friendlyMsg,
            })
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId
                  ? { ...m, content: friendlyMsg, status: "error" }
                  : m
              )
            )
            return
          }
        }

        if (!response.ok) {
          const errData = await response.json().catch(() => ({}))
          throw new Error(errData.message || errData.detail || `Server responded with ${response.status}`)
        }

        if (!response.body) {
          throw new Error("No response body received from server")
        }

        const reader = response.body.getReader()
        const decoder = new TextDecoder("utf-8")
        let streamedContent = ""
        let citations: Citation[] = []
        let savedUserId = tempUserId
        let savedAssistantId = tempAssistantId
        let buffer = ""

        while (true) {
          if (controller.signal.aborted || !isMountedRef.current) {
            await reader.cancel().catch(() => {})
            return
          }
          const { done, value } = await reader.read()
          if (done || controller.signal.aborted || !isMountedRef.current) break

          buffer += decoder.decode(value, { stream: true })
          const lines = buffer.split("\n\n")
          buffer = lines.pop() || ""

          for (const line of lines) {
            if (controller.signal.aborted || !isMountedRef.current) return
            const trimmedLine = line.trim()
            if (!trimmedLine.startsWith("data:")) continue

            const dataContent = trimmedLine.replace(/^data:\s*/, "")
            if (dataContent === "[DONE]") continue

            try {
              const parsed = JSON.parse(dataContent)
              if (parsed.type === "token") {
                streamedContent += parsed.content || ""
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === tempAssistantId ? { ...m, content: streamedContent } : m
                  )
                )
              } else if (parsed.type === "sources") {
                citations = parsed.sources || []
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === tempAssistantId ? { ...m, citations } : m
                  )
                )
              } else if (parsed.type === "saved") {
                if (parsed.user_message_id) savedUserId = parsed.user_message_id
                if (parsed.assistant_message_id) savedAssistantId = parsed.assistant_message_id
                const savedConvId = parsed.conversation_id || threadId
                const nowIso = new Date().toISOString()
                const existing = useChatStore
                  .getState()
                  .conversations.find((c) => c.id === savedConvId)
                useChatStore.getState().upsertConversation({
                  id: savedConvId,
                  title: parsed.title || existing?.title || "Đoạn chat mới",
                  created_at: existing?.created_at || nowIso,
                  updated_at: nowIso,
                })
              } else if (parsed.type === "error") {
                toast.error("Lỗi tạo câu trả lời", {
                  description: parsed.message,
                })
              }
            } catch {
              // Ignore malformed JSON in SSE chunk
            }
          }
        }

        if (controller.signal.aborted || !isMountedRef.current) return

        setMessages((prev) => {
          const finalized = prev.map((m) => {
            if (m.id === tempUserId) {
              return { ...m, id: savedUserId }
            }
            if (m.id === tempAssistantId) {
              return {
                ...m,
                id: savedAssistantId,
                content:
                  streamedContent ||
                  "Hệ thống không tìm thấy tài liệu phù hợp để trả lời câu hỏi của bạn.",
                citations,
                status: "complete" as const,
              }
            }
            return m
          })
          saveLegacyLocal(finalized)
          return finalized
        })
      } catch (err) {
        if (
          controller.signal.aborted ||
          !isMountedRef.current ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return
        }
        console.error("RAG stream error:", err)
        const errorMessage = err instanceof Error ? err.message : "Lỗi kết nối máy chủ AI"
        toast.error("Không thể hoàn thành câu trả lời", {
          description: errorMessage,
        })
        setMessages((prev) => {
          const finalized = prev.map((m) =>
            m.id === tempAssistantId
              ? {
                  ...m,
                  content: `Rất tiếc, đã xảy ra lỗi trong quá trình xử lý câu hỏi: ${errorMessage}. Vui lòng thử lại sau.`,
                  status: "error" as const,
                }
              : m
          )
          saveLegacyLocal(finalized)
          return finalized
        })
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null
        }
        if (activeAssistantIdRef.current === tempAssistantId) {
          activeAssistantIdRef.current = null
        }
        if (isMountedRef.current) {
          setIsLoading(false)
        }
      }
    },
    [messages, isLoading, rateLimitSeconds, isPersistedThread, threadId, saveLegacyLocal]
  )

  const stopStreaming = React.useCallback(() => {
    const controller = abortControllerRef.current
    if (!controller) return
    lastStoppedAtRef.current = Date.now()
    controller.abort()
    abortControllerRef.current = null

    const stoppedId = activeAssistantIdRef.current
    activeAssistantIdRef.current = null
    if (stoppedId) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === stoppedId
            ? {
                ...m,
                content: m.content || "Đã dừng tạo câu trả lời.",
                status: "stopped" as const,
              }
            : m
        )
      )
    }
    setIsLoading(false)
  }, [])

  const retryLastTurn = React.useCallback(
    async (categoryId?: string | number) => {
      if (isLoading || rateLimitSeconds > 0 || messages.length < 2) return
      const last = messages[messages.length - 1]
      const prevUser = messages[messages.length - 2]
      if (
        last.role !== "assistant" ||
        (last.status !== "error" && last.status !== "stopped") ||
        prevUser.role !== "user"
      ) {
        return
      }

      // Check for stop-at-the-end race: if backend already persisted this turn, adopt it instead of duplicating
      const decision = await decideRetryAction({
        conversationId: isPersistedThread ? threadId : null,
        lastUserContent: prevUser.content,
        fetchConversation: (id) => chatService.getConversation(id),
      })
      if (!isMountedRef.current) return

      if (decision.action === "adopt_persisted") {
        const adopted: ChatMessage[] = decision.messages.map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          citations: m.citations || [],
          feedback: m.feedback || undefined,
          created_at: formatDisplayTime(m.created_at),
          status: "complete",
        }))
        setMessages(adopted)
        return
      }

      void sendMessage(prevUser.content, categoryId, { replaceLastPair: true })
    },
    [isLoading, rateLimitSeconds, messages, isPersistedThread, threadId, sendMessage]
  )

  const submitFeedback = React.useCallback(
    async (messageId: string, feedback: "like" | "dislike" | null) => {
      setMessages((prev) =>
        prev.map((m) => (m.id === messageId ? { ...m, feedback: feedback || undefined } : m))
      )
      if (!UUID_RE.test(messageId)) return
      try {
        await chatService.submitFeedback(messageId, feedback)
      } catch {
        toast.error("Không thể lưu đánh giá lên máy chủ")
      }
    },
    []
  )

  return {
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
  }
}
