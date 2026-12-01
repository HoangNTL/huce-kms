import assert from "node:assert/strict"
import test from "node:test"
import { decideRetryAction } from "./retry-decision.ts"

test("decideRetryAction adopts persisted turn when last (user, assistant) matches", async () => {
  const persisted = [
    { role: "user", content: "Điều kiện tốt nghiệp là gì?" },
    { role: "assistant", content: "Theo Điều 4, sinh viên cần tích lũy đủ tín chỉ." },
  ]
  const decision = await decideRetryAction({
    conversationId: "conv-1",
    lastUserContent: "Điều kiện tốt nghiệp là gì?",
    fetchConversation: async () => ({ messages: persisted }),
  })
  assert.equal(decision.action, "adopt_persisted")
  assert.deepEqual(decision.messages, persisted)
})

test("decideRetryAction resends when turn is not persisted on server", async () => {
  const decision = await decideRetryAction({
    conversationId: "conv-1",
    lastUserContent: "Câu hỏi mới bị dừng?",
    fetchConversation: async () => ({
      messages: [
        { role: "user", content: "Câu hỏi trước đó" },
        { role: "assistant", content: "Câu trả lời trước đó" },
      ],
    }),
  })
  assert.equal(decision.action, "resend")
})

test("decideRetryAction falls back to resend on fetch failure", async () => {
  const decision = await decideRetryAction({
    conversationId: "conv-1",
    lastUserContent: "Điều kiện tốt nghiệp?",
    fetchConversation: async () => {
      throw new Error("Network unavailable")
    },
  })
  assert.equal(decision.action, "resend")
})
