export interface RetryableMessageLike {
  role: string
  content: string
}

export type RetryDecision<TMessage extends RetryableMessageLike> =
  | { action: "adopt_persisted"; messages: TMessage[] }
  | { action: "resend" }

/**
 * Decide whether retrying a stopped/errored turn should resend or adopt an already-persisted
 * turn from the backend (handles the stop-at-the-end race where the server finished saving
 * right as the client aborted).
 */
export async function decideRetryAction<TMessage extends RetryableMessageLike>(params: {
  conversationId: string | null
  lastUserContent: string
  fetchConversation: (id: string) => Promise<{ messages?: TMessage[] }>
}): Promise<RetryDecision<TMessage>> {
  const { conversationId, lastUserContent, fetchConversation } = params
  const normalizedTarget = lastUserContent.trim()
  if (!conversationId || !normalizedTarget) {
    return { action: "resend" }
  }

  try {
    const conv = await fetchConversation(conversationId)
    const serverMessages = conv?.messages ?? []
    if (serverMessages.length >= 2) {
      const last = serverMessages[serverMessages.length - 1]
      const prev = serverMessages[serverMessages.length - 2]
      if (
        prev.role === "user" &&
        prev.content.trim() === normalizedTarget &&
        last.role === "assistant" &&
        last.content.trim().length > 0
      ) {
        return { action: "adopt_persisted", messages: serverMessages }
      }
    }
  } catch {
    // Fall back to resend if verification fetch fails
  }

  return { action: "resend" }
}
