"use client"

import * as React from "react"
import { Send, Square } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

interface ChatComposerProps {
  onSend: (message: string) => void
  onStop?: () => void
  isStreaming?: boolean
  disabled?: boolean
  cooldownSeconds?: number
  placeholder?: string
  className?: string
}

const MAX_QUERY_LENGTH = 1000

export function ChatComposer({
  onSend,
  onStop,
  isStreaming = false,
  disabled = false,
  cooldownSeconds = 0,
  placeholder = "Nhập câu hỏi của bạn...",
  className,
}: ChatComposerProps) {
  const [input, setInput] = React.useState("")
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)
  const isCoolingDown = cooldownSeconds > 0
  const isSendBlocked = disabled || isCoolingDown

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
        "relative rounded-2xl border border-slate-200/90 bg-surface p-3 shadow-xs transition-all focus-within:border-brand-primary focus-within:ring-1 focus-within:ring-brand-primary",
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
        className="min-h-[50px] resize-none border-0 bg-transparent p-1 text-sm text-heading placeholder:text-slate-400 dark:placeholder:text-slate-500 focus-visible:ring-0 focus-visible:outline-none"
      />
      <div className="flex items-center justify-between pt-2">
        <div className="flex items-center gap-3">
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
