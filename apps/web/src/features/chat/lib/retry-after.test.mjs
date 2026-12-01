import assert from "node:assert/strict"
import test from "node:test"
import { parseRetryAfter } from "./retry-after.ts"

test("parseRetryAfter handles numeric seconds", () => {
  assert.equal(parseRetryAfter("15"), 15)
  assert.equal(parseRetryAfter(" 7.2 "), 8)
})

test("parseRetryAfter handles HTTP-date in the future and clamps to 1..120", () => {
  const now = Date.UTC(2026, 11, 1, 10, 0, 0)
  const future30s = new Date(now + 30_000).toUTCString()
  assert.equal(parseRetryAfter(future30s, now), 30)

  const farFuture = new Date(now + 600_000).toUTCString()
  assert.equal(parseRetryAfter(farFuture, now), 120)
})

test("parseRetryAfter handles HTTP-date in the past (clamped to 1)", () => {
  const now = Date.UTC(2026, 11, 1, 10, 0, 0)
  const past = new Date(now - 20_000).toUTCString()
  assert.equal(parseRetryAfter(past, now), 1)
})

test("parseRetryAfter handles negative, zero, non-numeric, missing, and huge values", () => {
  assert.equal(parseRetryAfter("-10"), 1)
  assert.equal(parseRetryAfter("0"), 1)
  assert.equal(parseRetryAfter("not-a-number"), 5)
  assert.equal(parseRetryAfter(""), 5)
  assert.equal(parseRetryAfter(null), 5)
  assert.equal(parseRetryAfter(undefined), 5)
  assert.equal(parseRetryAfter("999999"), 120)
})
