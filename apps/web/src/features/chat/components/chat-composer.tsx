"use client"

import * as React from "react"
import { Send, Square } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

export interface ChatCategoryOption {
  id: string
  name: string
}

interface ChatComposerProps {
  onSend: (message: string) => void
  onStop?: () => void
  isStreaming?: boolean
  disabled?: boolean
  cooldownSeconds?: number
  categories?: ChatCategoryOption[]
  selectedCategoryId?: string
  onCategoryChange?: (categoryId: string) => void
  placeholder?: string
  className?: string
}

const MAX_QUERY_LENGTH = 1000
const ALL_CATEGORIES_VALUE = "ALL"

export function ChatComposer({
  onSend,
  onStop,
  isStreaming = false,
  disabled = false,
  cooldownSeconds = 0,
  categories,
  selectedCategoryId = "",
  onCategoryChange,
  placeholder = "Nhập câu hỏi của bạn...",
  className,
}: ChatComposerProps) {
  const [input, setInput] = React.useState("")
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)
  const isCoolingDown = cooldownSeconds > 0
  const isSendBlocked = disabled || isCoolingDown
  const selectValue = selectedCategoryId || ALL_CATEGORIES_VALUE
  const isCategoryFiltered = Boolean(selectedCategoryId)

  const categoryLabels = React.useMemo<Record<string, string>>(() => {
    const map: Record<string, string> = {
      [ALL_CATEGORIES_VALUE]: "Tất cả danh mục",
    }
    for (const cat of categories ?? []) {
      map[cat.id] = cat.name
    }
    return map
  }, [categories])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const handleSend = () => {
    const trimmed = input.trim().slice(0, MAX_QUERY_LENGTH)
    if (!trimmed || isSendBlocked) return
    onSend(trimmed)
    setInput("")
  }

  return (
    <div
      className={cn(
        "relative rounded-2xl border border-border bg-surface p-3 shadow-xs transition-all focus-within:border-brand-primary focus-within:ring-1 focus-within:ring-brand-primary",
        className
      )}
    >
      <Textarea
        ref={textareaRef}
        value={input}
        onChange={(e) => setInput(e.target.value.slice(0, MAX_QUERY_LENGTH))}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        disabled={disabled}
        maxLength={MAX_QUERY_LENGTH}
        rows={2}
        className="min-h-[50px] resize-none border-0 bg-transparent p-1 text-sm text-heading placeholder:text-muted-foreground/70 focus-visible:ring-0 focus-visible:outline-none dark:bg-transparent"
      />
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
        <div className="flex flex-wrap items-center gap-2.5">
          {categories && categories.length > 0 && onCategoryChange && (
            <Select
              items={categoryLabels}
              value={selectValue}
              disabled={disabled}
              onValueChange={(val) =>
                onCategoryChange(!val || val === ALL_CATEGORIES_VALUE ? "" : String(val))
              }
            >
              <SelectTrigger
                size="sm"
                aria-label="Lọc câu hỏi theo danh mục"
                className={cn(
                  "h-7 max-w-[180px] gap-1.5 rounded-lg border-border/80 bg-background/70 px-2.5 text-2xs font-medium text-heading shadow-none transition-colors hover:bg-muted/60 focus-visible:border-brand-primary focus-visible:ring-0 [&_svg:not([class*='size-'])]:size-3.5",
                  isCategoryFiltered &&
                    "border-brand-primary/30 bg-brand-primary/10 text-brand-primary hover:bg-brand-primary/15 dark:border-sky-400/30 dark:bg-sky-400/10 dark:text-sky-400"
                )}
              >
                <SelectValue placeholder="Tất cả danh mục" className="truncate">
                  {(val) => categoryLabels[String(val)] ?? "Tất cả danh mục"}
                </SelectValue>
              </SelectTrigger>
              <SelectContent
                align="start"
                alignItemWithTrigger={false}
                className="max-h-64 min-w-48"
              >
                <SelectItem value={ALL_CATEGORIES_VALUE} className="text-xs">
                  Tất cả danh mục
                </SelectItem>
                {categories.map((cat) => (
                  <SelectItem key={cat.id} value={cat.id} className="text-xs">
                    {cat.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          {isCoolingDown ? (
            <span className="text-2xs font-medium text-amber-700 dark:text-amber-400">
              Vui lòng thử lại sau {cooldownSeconds} giây
            </span>
          ) : (
            <span className="hidden text-2xs text-muted sm:inline">
              Shift + Enter để xuống dòng
            </span>
          )}
          {input.length > 800 && (
            <span
              className={cn(
                "text-2xs font-medium",
                input.length >= MAX_QUERY_LENGTH ? "text-destructive" : "text-muted"
              )}
            >
              {input.length}/{MAX_QUERY_LENGTH}
            </span>
          )}
        </div>

        {isStreaming && onStop ? (
          <Button
            type="button"
            size="icon"
            variant="destructive"
            onClick={onStop}
            className="ml-auto h-8 w-8 rounded-xl shadow-xs"
            title="Dừng tạo câu trả lời"
            aria-label="Dừng tạo câu trả lời"
          >
            <Square className="h-3.5 w-3.5 fill-current" />
          </Button>
        ) : (
          <Button
            type="button"
            size="icon"
            onClick={handleSend}
            disabled={!input.trim() || isSendBlocked}
            className="h-8 w-8 rounded-xl bg-brand-primary text-white shadow-xs hover:bg-brand-primary-hover disabled:opacity-30 ml-auto"
            aria-label={isCoolingDown ? `Đợi ${cooldownSeconds} giây để gửi lại` : "Gửi câu hỏi"}
          >
            <Send className="h-3.5 w-3.5" />
          </Button>
        )}
      </div>
    </div>
  )
}
