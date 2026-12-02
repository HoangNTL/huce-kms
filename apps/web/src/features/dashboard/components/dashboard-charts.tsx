"use client"

import * as React from "react"
import {
  Bar,
  BarChart,
  CartesianGrid,
  Pie,
  PieChart,
  ResponsiveContainer,
  Sector,
  Tooltip,
  XAxis,
  YAxis,
  type PieSectorShapeProps,
} from "recharts"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { formatVnShortDate } from "../lib/date-utils"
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

const CATEGORY_COLORS = [
  "#005A9C", // HUCE brand blue
  "#0D9488", // Teal
  "#3B82F6", // Soft blue
  "#6366F1", // Indigo
  "#D97706", // Warm amber
  "#64748B", // Slate
]

export function DashboardCharts({
  questionsPerDay,
  documentsByCategory,
  isLoading,
  chatError,
  documentsError,
  onRetry,
}: DashboardChartsProps) {
  const [activeCategoryIdx, setActiveCategoryIdx] = React.useState<number | null>(null)

  const questionChartData = (questionsPerDay ?? []).map((item) => ({
    label: formatVnShortDate(item.date),
    date: item.date,
    count: item.count,
  }))
  const hasAnyQuestions = questionChartData.some((d) => d.count > 0)

  const allCategories = documentsByCategory ?? []
  const activeCategories = allCategories.filter((c) => c.count > 0)
  const totalCategoryDocs = activeCategories.reduce((sum, c) => sum + c.count, 0)
  const hasAnyCategoryDocs = totalCategoryDocs > 0

  const visibleCategories =
    activeCategories.length <= 6 ? activeCategories : activeCategories.slice(0, 5)
  const donutData = visibleCategories.map((c, idx) => ({
    id: c.category_id ?? c.category_name,
    name: c.category_name,
    count: c.count,
    share: totalCategoryDocs > 0 ? Math.round((c.count / totalCategoryDocs) * 100) : 0,
    color: CATEGORY_COLORS[idx % CATEGORY_COLORS.length],
  }))
  if (activeCategories.length > 6) {
    const restCount = activeCategories.slice(5).reduce((sum, c) => sum + c.count, 0)
    donutData.push({
      id: "__others__",
      name: `Danh mục khác (${activeCategories.length - 5})`,
      count: restCount,
      share: totalCategoryDocs > 0 ? Math.round((restCount / totalCategoryDocs) * 100) : 0,
      color: CATEGORY_COLORS[5],
    })
  }

  const activeCategory =
    activeCategoryIdx !== null ? (donutData[activeCategoryIdx] ?? null) : null

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {/* (a) Questions per day (7 days) */}
      <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
        <CardHeader className="px-5 pt-4 pb-3">
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Lượt hỏi đáp 7 ngày gần nhất
          </CardTitle>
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
      <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
        <CardHeader className="px-5 pt-4 pb-3">
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Phân bố tài liệu theo danh mục
          </CardTitle>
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
              className="flex flex-col items-center justify-center gap-4 sm:h-56 sm:flex-row sm:gap-8"
            >
              <div className="relative h-44 w-44 shrink-0 sm:h-48 sm:w-48">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={donutData}
                      dataKey="count"
                      nameKey="name"
                      cx="50%"
                      cy="50%"
                      innerRadius="62%"
                      outerRadius="88%"
                      paddingAngle={2}
                      strokeWidth={0}
                      onMouseEnter={(_, idx) => setActiveCategoryIdx(idx)}
                      onMouseLeave={() => setActiveCategoryIdx(null)}
                      shape={(props: PieSectorShapeProps) => {
                        const { key: sectorKey, ...rest } = props as PieSectorShapeProps & {
                          key?: React.Key
                        }
                        return (
                          <Sector
                            key={sectorKey}
                            {...rest}
                            fill={donutData[props.index]?.color ?? CATEGORY_COLORS[0]}
                            fillOpacity={
                              activeCategory === null || activeCategoryIdx === props.index
                                ? 1
                                : 0.28
                            }
                            className="cursor-pointer transition-opacity duration-150 outline-none"
                          />
                        )
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-4 text-center">
                  {activeCategory ? (
                    <>
                      <span className="font-heading text-xl font-bold tabular-nums text-heading">
                        {activeCategory.count.toLocaleString()}
                      </span>
                      <span className="text-2xs font-semibold tabular-nums text-muted-foreground">
                        {activeCategory.share}%
                      </span>
                      <span className="mt-0.5 max-w-[96px] truncate text-[10px] text-muted-foreground">
                        {activeCategory.name}
                      </span>
                    </>
                  ) : (
                    <>
                      <span className="font-heading text-xl font-bold tabular-nums text-heading">
                        {totalCategoryDocs.toLocaleString()}
                      </span>
                      <span className="text-2xs text-muted-foreground">tài liệu</span>
                    </>
                  )}
                </div>
              </div>

              <div className="w-full max-w-[270px] space-y-1">
                {donutData.map((item, idx) => {
                  const isActive = activeCategoryIdx === idx
                  const isDimmed = activeCategory !== null && !isActive
                  return (
                    <div
                      key={item.id}
                      onMouseEnter={() => setActiveCategoryIdx(idx)}
                      onMouseLeave={() => setActiveCategoryIdx(null)}
                      className={`flex cursor-default items-center justify-between gap-3 rounded-md px-2 py-1 text-xs transition-all duration-150 ${
                        isActive ? "bg-muted/60" : ""
                      } ${isDimmed ? "opacity-55" : "opacity-100"}`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          className="h-2.5 w-2.5 shrink-0 rounded-xs"
                          style={{ backgroundColor: item.color }}
                        />
                        <span
                          title={item.name}
                          className="truncate font-medium text-heading"
                        >
                          {item.name}
                        </span>
                      </div>
                      <span className="shrink-0 tabular-nums text-muted-foreground">
                        <strong className="font-semibold text-heading">
                          {item.count.toLocaleString()}
                        </strong>{" "}
                        <span className="text-2xs">({item.share}%)</span>
                      </span>
                    </div>
                  )
                })}
              </div>

              <p className="sr-only">
                {donutData
                  .map((d) => `${d.name}: ${d.count} tài liệu (${d.share}%)`)
                  .join(", ")}
              </p>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
