import { create } from "zustand"
import { chatService } from "@/features/chat/services/chat-service"
import {
  type ConversationSummary,
  removeConversationSummary,
  restoreConversationSummary,
  sortConversationsDesc,
  toConversationSummary,
  upsertConversationSummary,
} from "./chat-store-helpers"

export type { ConversationSummary }

const activeStreamAborters = new Map<string, () => void>()

interface ChatStoreState {
  conversations: ConversationSummary[]
  isLoading: boolean
  hasLoaded: boolean
  error: string | null
  setConversations: (items: ConversationSummary[]) => void
  upsertConversation: (item: ConversationSummary) => void
  removeConversation: (id: string) => { removed: ConversationSummary | null; index: number }
  restoreConversation: (item: ConversationSummary, index: number) => void
  registerStreamAbort: (id: string, abortFn: () => void) => () => void
  abortStream: (id: string) => void
  fetchConversations: (force?: boolean) => Promise<void>
  deleteConversation: (id: string) => Promise<void>
  reset: () => void
}

export const useChatStore = create<ChatStoreState>((set, get) => ({
  conversations: [],
  isLoading: false,
  hasLoaded: false,
  error: null,

  setConversations: (items) => {
    set({
      conversations: sortConversationsDesc(items.map(toConversationSummary)),
      hasLoaded: true,
      error: null,
    })
  },

  upsertConversation: (item) => {
    set((state) => ({
      conversations: upsertConversationSummary(state.conversations, item),
    }))
  },

  removeConversation: (id) => {
    const { next, removed, index } = removeConversationSummary(get().conversations, id)
    if (removed) {
      set({ conversations: next })
    }
    return { removed, index }
  },

  restoreConversation: (item, index) => {
    set((state) => ({
      conversations: restoreConversationSummary(state.conversations, item, index),
    }))
  },

  registerStreamAbort: (id, abortFn) => {
    activeStreamAborters.set(id, abortFn)
    return () => {
      if (activeStreamAborters.get(id) === abortFn) {
        activeStreamAborters.delete(id)
      }
    }
  },

  abortStream: (id) => {
    const abortFn = activeStreamAborters.get(id)
    if (abortFn) {
      activeStreamAborters.delete(id)
      abortFn()
    }
  },

  fetchConversations: async (force = false) => {
    const { isLoading, hasLoaded } = get()
    if (isLoading || (hasLoaded && !force)) return

    set({ isLoading: true, error: null })
    try {
      const items = await chatService.getConversations(20)
      const summaries = Array.isArray(items) ? items.map(toConversationSummary) : []
      set({
        conversations: sortConversationsDesc(summaries),
        isLoading: false,
        hasLoaded: true,
        error: null,
      })
    } catch (err) {
      set({
        isLoading: false,
        hasLoaded: true,
        error: err instanceof Error ? err.message : "Không thể tải danh sách đoạn chat",
      })
    }
  },

  deleteConversation: async (id) => {
    get().abortStream(id)
    const { removed, index } = get().removeConversation(id)
    try {
      await chatService.deleteConversation(id)
    } catch (err) {
      if (removed) {
        get().restoreConversation(removed, index)
      }
      throw err
    }
  },

  reset: () => {
    activeStreamAborters.forEach((abortFn) => abortFn())
    activeStreamAborters.clear()
    set({
      conversations: [],
      isLoading: false,
      hasLoaded: false,
      error: null,
    })
  },
}))
