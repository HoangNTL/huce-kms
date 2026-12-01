"use client"

import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import type { CategoryDocumentCount, DailyQuestionCount } from "../types"
import { SectionErrorState } from "./section-error-card"

interface DashboardChartsProps {
  questionsPerDay: DailyQuestionCount[] | null | undefined
  documentsByCategory: CategoryDocumentCount[] | null | undefined
  isLoading: boolean
  chatError: boolean
  documentsError: boolean
  onRetry: () => void
}

/** Format YYYY-MM-DD (already in Asia/Ho_Chi_Minh from backend) as dd/MM without UTC shift. */
function formatVnShortDate(isoDate: string): string {
  const parts = isoDate.split("-")
  if (parts.length === 3) {
    return `${parts[2]}/${parts[1]}`
  }
  const parsed = Date.parse(isoDate)
  if (Number.isNaN(parsed)) return isoDate
  return new Intl.DateTimeFormat("vi-VN", {
    timeZone: "Asia/Ho_Chi_Minh",
    day: "2-digit",
    month: "2-digit",
  }).format(new Date(parsed))
}

export function DashboardCharts({
  questionsPerDay,
  documentsByCategory,
  isLoading,
  chatError,
  documentsError,
  onRetry,
}: DashboardChartsProps) {
  const questionChartData = (questionsPerDay ?? []).map((item) => ({
    label: formatVnShortDate(item.date),
    date: item.date,
    count: item.count,
  }))
  const hasAnyQuestions = questionChartData.some((d) => d.count > 0)

  const categoryChartData = (documentsByCategory ?? [])
    .slice(0, 6)
    .map((item) => ({
      name:
        item.category_name.length > 22
          ? `${item.category_name.slice(0, 20)}…`
          : item.category_name,
      fullName: item.category_name,
      count: item.count,
    }))
  const hasAnyCategoryDocs = categoryChartData.some((d) => d.count > 0)

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {/* (a) Questions per day (7 days) */}
      <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
        <CardHeader className="px-5 pt-4 pb-2">
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Lượt hỏi đáp 7 ngày gần nhất
          </CardTitle>
          <CardDescription className="text-xs text-muted">
            Số câu hỏi của người dùng theo ngày (múi giờ Việt Nam)
          </CardDescription>
        </CardHeader>
        <CardContent className="px-5 pb-4">
          {isLoading ? (
            <Skeleton className="h-56 w-full rounded-xl" />
          ) : chatError || !questionsPerDay ? (
            <SectionErrorState
              message="Không thể tải biểu đồ lượt hỏi đáp 7 ngày."
              onRetry={onRetry}
            />
          ) : !hasAnyQuestions ? (
            <div className="flex h-56 items-center justify-center rounded-xl border border-dashed border-border text-xs text-muted">
              Chưa có câu hỏi nào trong 7 ngày gần nhất.
            </div>
          ) : (
            <div
              role="img"
              aria-label="Biểu đồ số câu hỏi người dùng theo ngày trong 7 ngày gần nhất"
              className="h-56 w-full"
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={questionChartData}
                  margin={{ top: 8, right: 8, left: -16, bottom: 0 }}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    vertical={false}
                    stroke="var(--border)"
                    opacity={0.6}
                  />
                  <XAxis
                    dataKey="label"
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--muted)", opacity: 0.2 }}
                    contentStyle={{
                      backgroundColor: "var(--popover)",
                      borderColor: "var(--border)",
                      borderRadius: "0.75rem",
                      color: "var(--popover-foreground)",
                      fontSize: "12px",
                    }}
                    formatter={(value) => [`${String(value ?? 0)} câu hỏi`, "Số lượng"]}
                    labelFormatter={(label) => `Ngày ${String(label)}`}
                  />
                  <Bar
                    dataKey="count"
                    fill="var(--brand-primary, #005A9C)"
                    radius={[6, 6, 0, 0]}
                    maxBarSize={36}
                  />
                </BarChart>
              </ResponsiveContainer>
              <p className="sr-only">
                {questionChartData
                  .map((d) => `${d.label}: ${d.count} câu hỏi`)
                  .join(", ")}
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      {/* (b) Document distribution by category */}
      <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
        <CardHeader className="px-5 pt-4 pb-2">
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Phân bố Tài liệu theo Danh mục
          </CardTitle>
          <CardDescription className="text-xs text-muted">
            Số lượng tài liệu đang hoạt động theo từng danh mục tri thức
          </CardDescription>
        </CardHeader>
        <CardContent className="px-5 pb-4">
          {isLoading ? (
            <Skeleton className="h-56 w-full rounded-xl" />
          ) : documentsError || !documentsByCategory ? (
            <SectionErrorState
              message="Không thể tải biểu đồ phân bố tài liệu theo danh mục."
              onRetry={onRetry}
            />
          ) : !hasAnyCategoryDocs ? (
            <div className="flex h-56 items-center justify-center rounded-xl border border-dashed border-border text-xs text-muted">
              Chưa có tài liệu nào được phân loại.
            </div>
          ) : (
            <div
              role="img"
              aria-label="Biểu đồ phân bố tài liệu theo danh mục"
              className="h-56 w-full"
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={categoryChartData}
                  layout="vertical"
                  margin={{ top: 4, right: 16, left: 8, bottom: 0 }}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    horizontal={false}
                    stroke="var(--border)"
                    opacity={0.6}
                  />
                  <XAxis
                    type="number"
                    allowDecimals={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    type="category"
                    dataKey="name"
                    width={120}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--muted)", opacity: 0.2 }}
                    contentStyle={{
                      backgroundColor: "var(--popover)",
                      borderColor: "var(--border)",
                      borderRadius: "0.75rem",
                      color: "var(--popover-foreground)",
                      fontSize: "12px",
                    }}
                    formatter={(value) => [`${String(value ?? 0)} tài liệu`, "Số lượng"]}
                    labelFormatter={(_label, payload) => {
                      const first = payload?.[0]?.payload as { fullName?: string } | undefined
                      return first?.fullName ?? String(_label)
                    }}
                  />
                  <Bar
                    dataKey="count"
                    fill="#10b981"
                    radius={[0, 6, 6, 0]}
                    maxBarSize={24}
                  />
                </BarChart>
              </ResponsiveContainer>
              <p className="sr-only">
                {categoryChartData
                  .map((d) => `${d.fullName}: ${d.count} tài liệu`)
                  .join(", ")}
              </p>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
