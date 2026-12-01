import { apiClient } from "@/lib/api-client"
import type { ChatMessage, Conversation } from "../types"

export const CONVERSATIONS_UPDATED_EVENT = "huce-conversations-updated"

export function notifyConversationsUpdated() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(CONVERSATIONS_UPDATED_EVENT))
  }
}

export const chatService = {
  async getConversations(limit = 20): Promise<Conversation[]> {
    return apiClient.get<Conversation[]>("/chat/conversations", { params: { limit } })
  },

  async getConversation(id: string): Promise<Conversation> {
    return apiClient.get<Conversation>(`/chat/conversations/${id}`)
  },

  async createConversation(title?: string): Promise<Conversation> {
    return apiClient.post<Conversation>("/chat/conversations", { title: title || null })
  },

  async deleteConversation(id: string): Promise<{ success: boolean }> {
    return apiClient.delete<{ success: boolean }>(`/chat/conversations/${id}`)
  },

  async submitFeedback(
    messageId: string,
    feedback: "like" | "dislike" | null
  ): Promise<ChatMessage> {
    return apiClient.post<ChatMessage>(`/chat/messages/${messageId}/feedback`, {
      feedback,
    })
  },
}
