import assert from "node:assert/strict"
import test from "node:test"
import { extractCitedIndices, isSafeUrl, normalizeMathText } from "./markdown-utils.ts"

test("normalizeMathText converts OCR LaTeX symbols while preserving currency amounts", () => {
  assert.equal(normalizeMathText("Điểm trung bình $\\geq 2,5$ và $\\leq 4,0$."), "Điểm trung bình ≥ 2,5 và ≤ 4,0.")
  assert.equal(normalizeMathText("Tỷ lệ $100\\%$ và $2 \\times 3$."), "Tỷ lệ 100% và 2 × 3.")
  assert.equal(
    normalizeMathText("Học phí $500 cho học kỳ 1 và $600 cho học kỳ 2."),
    "Học phí $500 cho học kỳ 1 và $600 cho học kỳ 2."
  )
})

test("extractCitedIndices parses [N], [1, 2], [Excerpt N] and ignores out-of-range or course codes", () => {
  const cited = extractCitedIndices(
    "Theo [2] và [Excerpt 4 - Điều 4] cũng như [1, 3], mã môn [050211] không phải trích dẫn, bỏ qua [9].",
    5
  )
  assert.deepEqual([...cited].sort((a, b) => a - b), [0, 1, 2, 3])
})

test("isSafeUrl allows http/https/mailto and blocks javascript/data URIs", () => {
  assert.equal(isSafeUrl("https://huce.edu.vn"), true)
  assert.equal(isSafeUrl("mailto:daotao@huce.edu.vn"), true)
  assert.equal(isSafeUrl("javascript:alert(1)"), false)
  assert.equal(isSafeUrl("data:text/html,<script>alert(1)</script>"), false)
})
