"use client"

import * as React from "react"
import {
  AlertCircle,
  CalendarClock,
  CheckCircle2,
  Clock3,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Empty, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { toast } from "@/components/ui/sonner"
import { crawlerService } from "../services/crawler-service"
import type { CrawlSource, CrawlSourcePayload } from "../types"

type ScheduleMode = "manual" | "daily" | "weekdays" | "weekly" | "custom"

const DEPTH_OPTIONS = [
  { value: "1", label: "1 · Chỉ trang nguồn" },
  { value: "2", label: "2 · Thêm 1 cấp liên kết" },
  { value: "3", label: "3 · Thêm 2 cấp liên kết" },
  { value: "4", label: "4 · Thêm 3 cấp liên kết" },
  { value: "5", label: "5 · Thêm 4 cấp liên kết" },
] as const

const SCHEDULE_OPTIONS: { value: ScheduleMode; label: string }[] = [
  { value: "manual", label: "Không lên lịch" },
  { value: "daily", label: "Mỗi ngày" },
  { value: "weekdays", label: "Thứ Hai–Thứ Sáu" },
  { value: "weekly", label: "Hằng tuần (Thứ Hai)" },
  { value: "custom", label: "Tùy chỉnh (nâng cao)" },
]

interface SourceForm {
  name: string
  url: string
  crawl_depth: number
  schedule_mode: ScheduleMode
  schedule_time: string
  custom_cron: string
  is_active: boolean
}

const EMPTY_FORM: SourceForm = {
  name: "",
  url: "",
  crawl_depth: 1,
  schedule_mode: "manual",
  schedule_time: "09:00",
  custom_cron: "",
  is_active: true,
}

const VIETNAM_UTC_OFFSET_HOURS = 7

function isValidClockTime(value: string): boolean {
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(value)
}

function getCronFromForm(form: SourceForm): string | null {
  if (form.schedule_mode === "manual") return null
  if (form.schedule_mode === "custom") return form.custom_cron.trim() || null

  const [localHourText, minute] = form.schedule_time.split(":")
  const localHour = Number(localHourText)
  const utcHour = (localHour - VIETNAM_UTC_OFFSET_HOURS + 24) % 24
  const utcDayShift = localHour < VIETNAM_UTC_OFFSET_HOURS

  let weekdays = "*"
  if (form.schedule_mode === "weekdays") weekdays = utcDayShift ? "0-4" : "1-5"
  if (form.schedule_mode === "weekly") weekdays = utcDayShift ? "0" : "1"
  return `${Number(minute)} ${utcHour} * * ${weekdays}`
}

function getScheduleForm(
  cron?: string | null
): Pick<SourceForm, "schedule_mode" | "schedule_time" | "custom_cron"> {
  if (!cron) return { schedule_mode: "manual", schedule_time: "09:00", custom_cron: "" }

  const fields = cron.trim().split(/\s+/)
  if (fields.length !== 5 || !/^\d+$/.test(fields[0]) || !/^\d+$/.test(fields[1])) {
    return { schedule_mode: "custom", schedule_time: "09:00", custom_cron: cron }
  }

  const utcHour = Number(fields[1])
  const localHour = (utcHour + VIETNAM_UTC_OFFSET_HOURS) % 24
  const scheduleTime = `${String(localHour).padStart(2, "0")}:${String(Number(fields[0])).padStart(2, "0")}`
  const dayShift = utcHour >= 17
  let scheduleMode: ScheduleMode = "custom"
  if (fields[2] === "*" && fields[3] === "*") {
    if (fields[4] === "*") scheduleMode = "daily"
    if (fields[4] === (dayShift ? "0-4" : "1-5")) scheduleMode = "weekdays"
    if (fields[4] === (dayShift ? "0" : "1")) scheduleMode = "weekly"
  }

  return scheduleMode === "custom"
    ? { schedule_mode: "custom", schedule_time: scheduleTime, custom_cron: cron }
    : { schedule_mode: scheduleMode, schedule_time: scheduleTime, custom_cron: "" }
}

function describeSchedule(cron?: string | null): string {
  if (!cron) return "Chưa có lịch tự động"
  const parsed = getScheduleForm(cron)
  if (parsed.schedule_mode === "custom") return `Lịch nâng cao · ${cron}`
  if (parsed.schedule_mode === "manual") return "Chưa lên lịch"

  const frequency = SCHEDULE_OPTIONS.find((option) => option.value === parsed.schedule_mode)?.label
  return `${frequency} lúc ${parsed.schedule_time} (giờ Việt Nam)`
}

function formatDate(value?: string | null): string {
  if (!value) return "—"
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime())
    ? value
    : new Intl.DateTimeFormat("vi-VN", {
        timeZone: "Asia/Ho_Chi_Minh",
        dateStyle: "medium",
        timeStyle: "short",
      }).format(parsed)
}

export function SourcesContent() {
  const [sources, setSources] = React.useState<CrawlSource[]>([])
  const [form, setForm] = React.useState<SourceForm>(EMPTY_FORM)
  const [editingId, setEditingId] = React.useState<string | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [isFormOpen, setIsFormOpen] = React.useState(false)

  const loadSources = React.useCallback(async () => {
    try {
      setSources(await crawlerService.getSources())
    } catch (error) {
      toast.error("Không thể tải nguồn thu thập", {
        description: error instanceof Error ? error.message : "Vui lòng thử lại.",
      })
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    let cancelled = false
    crawlerService
      .getSources()
      .then((sourceData) => {
        if (cancelled) return
        setSources(sourceData)
      })
      .catch((error: unknown) => {
        if (cancelled) return
        toast.error("Không thể tải nguồn thu thập", {
          description: error instanceof Error ? error.message : "Vui lòng thử lại.",
        })
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const resetForm = () => {
    setForm(EMPTY_FORM)
    setEditingId(null)
    setIsFormOpen(false)
  }

  const openCreateForm = () => {
    setForm(EMPTY_FORM)
    setEditingId(null)
    setIsFormOpen(true)
  }

  const submitForm = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (saving) return
    if (
      ["daily", "weekdays", "weekly"].includes(form.schedule_mode) &&
      !isValidClockTime(form.schedule_time)
    ) {
      toast.error("Nhập giờ theo định dạng 24 giờ, ví dụ 09:00.")
      return
    }
    if (form.schedule_mode === "custom" && !form.custom_cron.trim()) {
      toast.error("Nhập biểu thức cron hoặc chọn một lịch có sẵn.")
      return
    }
    setSaving(true)
    const payload: CrawlSourcePayload = {
      name: form.name.trim(),
      url: form.url.trim(),
      crawl_depth: form.crawl_depth,
      schedule_cron: getCronFromForm(form),
      is_active: form.is_active,
    }
    try {
      if (editingId) {
        await crawlerService.updateSource(editingId, payload)
        toast.success("Đã cập nhật nguồn thu thập")
      } else {
        await crawlerService.createSource(payload)
        toast.success("Đã thêm nguồn thu thập")
      }
      resetForm()
      await loadSources()
    } catch (error) {
      toast.error("Không thể lưu nguồn thu thập", {
        description: error instanceof Error ? error.message : "Vui lòng kiểm tra thông tin.",
      })
    } finally {
      setSaving(false)
    }
  }

  const beginEdit = (source: CrawlSource) => {
    setEditingId(source.id)
    setForm({
      name: source.name,
      url: source.url,
      crawl_depth: source.crawl_depth,
      ...getScheduleForm(source.schedule_cron),
      is_active: source.is_active,
    })
    setIsFormOpen(true)
  }

  const toggleSource = async (source: CrawlSource) => {
    try {
      await crawlerService.updateSource(source.id, { is_active: !source.is_active })
      await loadSources()
    } catch (error) {
      toast.error("Không thể đổi trạng thái nguồn", {
        description: error instanceof Error ? error.message : "Vui lòng thử lại.",
      })
    }
  }

  const deleteSource = async (source: CrawlSource) => {
    if (!window.confirm(`Xóa nguồn "${source.name}"?`)) return
    try {
      await crawlerService.deleteSource(source.id)
      toast.success("Đã xóa nguồn thu thập")
      if (editingId === source.id) resetForm()
      await loadSources()
    } catch (error) {
      toast.error("Không thể xóa nguồn thu thập", {
        description: error instanceof Error ? error.message : "Vui lòng thử lại.",
      })
    }
  }

  return (
    <div className="space-y-4">
      <Dialog
        open={isFormOpen}
        onOpenChange={(open) => {
          if (open) {
            setIsFormOpen(true)
          } else if (!saving) {
            resetForm()
          }
        }}
      >
        <DialogContent className="max-h-[90vh] overflow-y-auto rounded-2xl sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle className="font-heading text-lg font-bold text-heading">
              {editingId ? "Chỉnh sửa nguồn" : "Thêm nguồn"}
            </DialogTitle>
            <DialogDescription className="sr-only">
              {editingId
                ? "Cập nhật URL nguồn, phạm vi và lịch chạy tự động."
                : "Thêm URL nguồn và cấu hình lịch chạy tự động."}
            </DialogDescription>
          </DialogHeader>

          <form id="crawl-source-form" onSubmit={submitForm} className="space-y-5">
            <div className="grid gap-4 md:grid-cols-2">
              <label className="space-y-1.5 text-xs font-semibold text-heading">
                Tên
                <Input
                  required
                  maxLength={255}
                  value={form.name}
                  onChange={(event) => setForm({ ...form, name: event.target.value })}
                  placeholder="Cổng thông tin HUCE"
                  className="h-8 rounded-lg text-xs font-normal"
                  autoFocus
                />
              </label>
              <label className="space-y-1.5 text-xs font-semibold text-heading">
                URL nguồn
                <Input
                  required
                  type="url"
                  maxLength={1000}
                  value={form.url}
                  onChange={(event) => setForm({ ...form, url: event.target.value })}
                  placeholder="https://huce.edu.vn/"
                  className="h-8 rounded-lg text-xs font-normal"
                />
                <span className="block text-xs font-normal text-muted-foreground">
                  Nhập URL trang danh sách, sitemap hoặc RSS.
                </span>
              </label>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-heading">Độ sâu tìm kiếm</label>
                <Select
                  value={String(form.crawl_depth)}
                  onValueChange={(value) => {
                    if (value) setForm({ ...form, crawl_depth: Number(value) })
                  }}
                >
                  <SelectTrigger className="h-8 w-full rounded-lg text-xs font-normal">
                    <SelectValue placeholder="Chọn độ sâu">
                      {(value) =>
                        DEPTH_OPTIONS.find((option) => option.value === value)?.label ??
                        "Chọn độ sâu"
                      }
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {DEPTH_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  Mỗi cấp đi sâu thêm một lớp liên kết; tối đa 500 địa chỉ mỗi lần.
                </p>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-heading">Tần suất tự động</label>
                <Select
                  value={form.schedule_mode}
                  onValueChange={(value) => {
                    if (value) setForm({ ...form, schedule_mode: value as ScheduleMode })
                  }}
                >
                  <SelectTrigger className="h-8 w-full rounded-lg text-xs font-normal">
                    <SelectValue placeholder="Chọn tần suất">
                      {(value) =>
                        SCHEDULE_OPTIONS.find((option) => option.value === value)?.label ??
                        "Chọn tần suất"
                      }
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {SCHEDULE_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  {form.schedule_mode === "manual"
                    ? "Không tự chạy; vào Thu thập để bắt đầu."
                    : "Không chạy ngay khi lưu; lần đầu chạy vào lịch kế tiếp."}
                </p>
              </div>
            </div>

            {["daily", "weekdays", "weekly"].includes(form.schedule_mode) && (
              <div className="grid gap-3 sm:grid-cols-[12rem_minmax(0,1fr)] sm:items-end">
                <label className="space-y-1.5 text-xs font-semibold text-heading">
                  Giờ chạy
                  <Input
                    type="text"
                    inputMode="numeric"
                    required
                    maxLength={5}
                    pattern="([01][0-9]|2[0-3]):[0-5][0-9]"
                    title="Nhập giờ theo định dạng 24 giờ, ví dụ 09:00."
                    aria-describedby="schedule-time-help"
                    value={form.schedule_time}
                    onChange={(event) => setForm({ ...form, schedule_time: event.target.value })}
                    placeholder="09:00"
                    className="h-8 max-w-48 rounded-lg text-xs font-normal"
                  />
                </label>
                <div className="flex items-start gap-2 text-sm text-muted-foreground">
                  <Clock3 className="mt-0.5 size-4 shrink-0 text-brand-primary" />
                  <p id="schedule-time-help">
                    {isValidClockTime(form.schedule_time)
                      ? describeSchedule(getCronFromForm(form))
                      : "Nhập giờ theo định dạng 24 giờ, ví dụ 09:00."}
                  </p>
                </div>
              </div>
            )}

            {form.schedule_mode === "custom" && (
              <div className="grid gap-3 sm:grid-cols-[minmax(0,20rem)_minmax(0,1fr)] sm:items-end">
                <label className="space-y-1.5 text-xs font-semibold text-heading">
                  Biểu thức lịch nâng cao
                  <Input
                    value={form.custom_cron}
                    onChange={(event) => setForm({ ...form, custom_cron: event.target.value })}
                    placeholder="0 2 * * *"
                    className="h-8 rounded-lg font-mono text-xs font-normal sm:max-w-xs"
                    aria-describedby="custom-cron-help"
                  />
                </label>
                <p id="custom-cron-help" className="text-xs text-muted-foreground">
                  Nhập 5 giá trị theo thứ tự phút, giờ, ngày, tháng, thứ (UTC). Ví dụ{" "}
                  <code className="rounded bg-background px-1">0 2 * * *</code> chạy mỗi ngày lúc
                  09:00 giờ Việt Nam.
                </p>
              </div>
            )}

            {form.schedule_mode !== "manual" && (
              <p className="text-xs text-muted-foreground">
                Lịch chỉ tự thu thập bài viết. Mở Lịch sử để kiểm tra và lưu bài cho AI tra cứu.
              </p>
            )}

            {form.schedule_mode !== "manual" && (
              <label className="flex items-center gap-2 text-xs text-heading">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(event) => setForm({ ...form, is_active: event.target.checked })}
                  className="size-4 rounded border-border accent-brand-primary"
                />
                Bật lịch chạy
              </label>
            )}
          </form>

          <DialogFooter className="mt-2 gap-2 sm:gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={saving}
              onClick={resetForm}
              className="rounded-lg text-xs"
            >
              Hủy
            </Button>
            <Button
              type="submit"
              form="crawl-source-form"
              size="sm"
              disabled={saving}
              loading={saving}
              loadingText="Đang lưu..."
              className="rounded-lg text-xs font-medium"
            >
              Lưu
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Card className="gap-0 overflow-hidden rounded-2xl border border-border bg-surface py-0 shadow-xs">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <div>
            <span className="text-sm font-semibold text-heading">Nguồn đã thêm</span>
            {!loading && (
              <span className="ml-2 text-xs text-muted-foreground">({sources.length})</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              onClick={() => void loadSources()}
            >
              <RefreshCw className="size-3.5" />
              Làm mới
            </Button>
            <Button size="sm" className="gap-1.5" onClick={openCreateForm}>
              <Plus className="size-4" />
              Thêm nguồn
            </Button>
          </div>
        </div>
        {loading ? (
          <div className="space-y-3 p-4" aria-label="Đang tải nguồn">
            <div className="h-16 animate-pulse rounded-lg bg-muted" />
            <div className="h-16 animate-pulse rounded-lg bg-muted" />
          </div>
        ) : sources.length === 0 ? (
          <Empty className="py-10">
            <EmptyHeader>
              <EmptyTitle>Chưa có nguồn thu thập</EmptyTitle>
            </EmptyHeader>
          </Empty>
        ) : (
          <CardContent className="divide-y divide-border/60 p-0">
            {sources.map((source) => (
              <div
                key={source.id}
                className="flex flex-col gap-3 p-4 md:flex-row md:items-center md:justify-between"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-heading">{source.name}</span>
                    <Badge
                      variant="outline"
                      className={
                        source.is_active ? "border-emerald-200 bg-emerald-50 text-emerald-700" : ""
                      }
                    >
                      {source.is_active ? "Đang bật" : "Đang tạm dừng"}
                    </Badge>
                    <Badge variant="outline">
                      {source.crawl_depth === 1 ? "Từ trang nguồn" : `Độ sâu ${source.crawl_depth}`}
                    </Badge>
                  </div>
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer"
                    className="block truncate text-sm text-brand-primary hover:underline"
                  >
                    {source.url}
                  </a>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    <span className="inline-flex items-center gap-1">
                      <CalendarClock className="size-3.5" />
                      {describeSchedule(source.schedule_cron)}
                    </span>
                    {source.next_run_at && <span>Kế tiếp: {formatDate(source.next_run_at)}</span>}
                    <span>Chạy gần nhất: {formatDate(source.last_crawled_at)}</span>
                  </div>
                  {source.last_error && (
                    <p
                      className="inline-flex items-center gap-1 text-xs text-destructive"
                      title={source.last_error}
                    >
                      <AlertCircle className="size-3.5 shrink-0" />
                      Lỗi gần nhất: {source.last_error}
                    </p>
                  )}
                  {!source.last_error && source.last_crawled_at && (
                    <p className="inline-flex items-center gap-1 text-xs text-emerald-700">
                      <CheckCircle2 className="size-3.5" />
                      Đã có lần chạy hoàn tất
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 gap-2">
                  <Button variant="outline" size="sm" onClick={() => void toggleSource(source)}>
                    {source.is_active ? "Tạm dừng" : "Kích hoạt"}
                  </Button>
                  <Button
                    variant="outline"
                    size="icon"
                    aria-label={`Sửa ${source.name}`}
                    onClick={() => beginEdit(source)}
                  >
                    <Pencil className="size-4" />
                  </Button>
                  <Button
                    variant="outline"
                    size="icon"
                    aria-label={`Xóa ${source.name}`}
                    onClick={() => void deleteSource(source)}
                  >
                    <Trash2 className="size-4 text-destructive" />
                  </Button>
                </div>
              </div>
            ))}
          </CardContent>
        )}
      </Card>
    </div>
  )
}
