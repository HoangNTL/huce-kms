import assert from "node:assert/strict"
import test from "node:test"
import {
  removeConversationSummary,
  restoreConversationSummary,
  upsertConversationSummary,
} from "./chat-store-helpers.ts"

const mk = (id, title, updated_at) => ({
  id,
  title,
  created_at: "2026-12-01T00:00:00Z",
  updated_at,
})

test("upsertConversationSummary inserts, updates, and keeps updated_at descending order", () => {
  const initial = [
    mk("c2", "Second", "2026-12-01T10:00:00Z"),
    mk("c1", "First", "2026-12-01T09:00:00Z"),
  ]

  // Updating c1 with a newer updated_at moves it to the top
  const afterUpdate = upsertConversationSummary(initial, mk("c1", "First (renamed)", "2026-12-01T11:00:00Z"))
  assert.deepEqual(afterUpdate.map((c) => c.id), ["c1", "c2"])
  assert.equal(afterUpdate[0].title, "First (renamed)")

  // Inserting an older conversation places it at the bottom
  const afterOlder = upsertConversationSummary(afterUpdate, mk("c0", "Oldest", "2026-12-01T08:00:00Z"))
  assert.deepEqual(afterOlder.map((c) => c.id), ["c1", "c2", "c0"])
})

test("upsertConversationSummary inserts older direct-linked thread at updated_at position without evicting or leaking messages", () => {
  const recent20 = Array.from({ length: 20 }, (_, i) => {
    const day = String(20 - i).padStart(2, "0")
    return mk(`recent-${i + 1}`, `Recent ${i + 1}`, `2026-11-${day}T10:00:00Z`)
  })

  const bookmarkedOlder = {
    ...mk("old-bookmarked", "Học bổng KKHT", "2026-10-15T08:30:00Z"),
    messages: [{ id: "m1", role: "user", content: "secret", citations: [{ title: "Doc" }] }],
    citations: [{ title: "Doc" }],
  }

  const next = upsertConversationSummary(recent20, bookmarkedOlder)

  // All 20 recent threads remain in original order; older thread sits at the end (not top)
  assert.equal(next.length, 21)
  assert.deepEqual(
    next.map((c) => c.id),
    [...recent20.map((c) => c.id), "old-bookmarked"]
  )

  // Stored entry contains ONLY summary fields (no messages or citations)
  assert.deepEqual(Object.keys(next[20]).sort(), ["created_at", "id", "title", "updated_at"])
})

test("removeConversationSummary and restoreConversationSummary roll back at exact previous index", () => {
  const initial = [
    mk("c3", "Third", "2026-12-01T12:00:00Z"),
    mk("c2", "Second", "2026-12-01T11:00:00Z"),
    mk("c1", "First", "2026-12-01T10:00:00Z"),
  ]

  const { next, removed, index } = removeConversationSummary(initial, "c2")
  assert.equal(index, 1)
  assert.equal(removed?.id, "c2")
  assert.deepEqual(next.map((c) => c.id), ["c3", "c1"])

  // Simulated API failure rollback restores c2 at index 1
  const rolledBack = restoreConversationSummary(next, removed, index)
  assert.deepEqual(rolledBack.map((c) => c.id), ["c3", "c2", "c1"])
})
