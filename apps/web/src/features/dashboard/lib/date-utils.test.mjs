import assert from "node:assert/strict"
import test from "node:test"
import { formatVnFullDate, formatVnShortDate } from "./date-utils.ts"

test("formatVnShortDate formats YYYY-MM-DD directly as dd/MM without timezone drift", () => {
  assert.equal(formatVnShortDate("2026-12-01"), "01/12")
  assert.equal(formatVnShortDate("2026-01-09"), "09/01")
})

test("formatVnShortDate converts UTC ISO timestamp using Asia/Ho_Chi_Minh timezone", () => {
  // 2026-12-01T17:30:00Z is 2026-12-02 00:30:00 +07:00
  assert.equal(formatVnShortDate("2026-12-01T17:30:00Z"), "02/12")
})

test("formatVnFullDate formats YYYY-MM-DD directly as dd/MM/yyyy without timezone drift", () => {
  assert.equal(formatVnFullDate("2026-12-01"), "01/12/2026")
})

test("formatVnFullDate converts UTC ISO timestamp using Asia/Ho_Chi_Minh timezone", () => {
  // 2026-12-01T17:30:00Z is 2026-12-02 00:30:00 +07:00
  assert.equal(formatVnFullDate("2026-12-01T17:30:00Z"), "02/12/2026")
})
