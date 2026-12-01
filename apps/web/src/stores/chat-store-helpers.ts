export interface ConversationSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
}

export function toConversationSummary(item: ConversationSummary): ConversationSummary {
  return {
    id: item.id,
    title: item.title,
    created_at: item.created_at,
    updated_at: item.updated_at,
  }
}

export function sortConversationsDesc(items: ConversationSummary[]): ConversationSummary[] {
  return [...items].sort((a, b) => {
    const tb = Date.parse(b.updated_at) || 0
    const ta = Date.parse(a.updated_at) || 0
    return tb - ta
  })
}

export function upsertConversationSummary(
  list: ConversationSummary[],
  incoming: ConversationSummary,
  maxItems = 50
): ConversationSummary[] {
  const clean = toConversationSummary(incoming)
  const filtered = list.filter((c) => c.id !== clean.id)
  return sortConversationsDesc([clean, ...filtered]).slice(0, maxItems)
}

export function removeConversationSummary(
  list: ConversationSummary[],
  id: string
): { next: ConversationSummary[]; removed: ConversationSummary | null; index: number } {
  const index = list.findIndex((c) => c.id === id)
  if (index === -1) {
    return { next: list, removed: null, index: -1 }
  }
  const removed = list[index]
  const next = [...list.slice(0, index), ...list.slice(index + 1)]
  return { next, removed, index }
}

export function restoreConversationSummary(
  list: ConversationSummary[],
  item: ConversationSummary,
  index: number
): ConversationSummary[] {
  if (list.some((c) => c.id === item.id)) {
    return list
  }
  const clamped = Math.max(0, Math.min(index, list.length))
  return [...list.slice(0, clamped), toConversationSummary(item), ...list.slice(clamped)]
}
