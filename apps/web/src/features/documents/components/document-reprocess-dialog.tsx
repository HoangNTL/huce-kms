"use client"

import * as React from "react"
import { RotateCcw } from "lucide-react"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"

interface DocumentReprocessDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  documentTitle?: string
  fileType?: string
  isSubmitting?: boolean
  onConfirm: (forceOcr: boolean) => void
}

export function DocumentReprocessDialog({
  open,
  onOpenChange,
  documentTitle,
  fileType,
  isSubmitting = false,
  onConfirm,
}: DocumentReprocessDialogProps) {
  const [forceOcr, setForceOcr] = React.useState(false)

  const handleOpenChange = (isOpen: boolean) => {
    if (isSubmitting) return
    if (!isOpen) setForceOcr(false)
    onOpenChange(isOpen)
  }

  const isPdf = !fileType || fileType.toLowerCase() === "pdf"

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md rounded-2xl">
        <DialogHeader>
          <div className="flex items-center gap-2">
            <RotateCcw className="h-5 w-5 text-brand-primary" />
            <DialogTitle className="font-heading text-lg font-bold text-heading">
              Xử lý lại tài liệu
            </DialogTitle>
          </div>
          <DialogDescription className="text-xs text-muted pt-1">
            Cập nhật lại dữ liệu tìm kiếm cho{" "}
            <strong className="text-heading">&ldquo;{documentTitle}&rdquo;</strong>.
          </DialogDescription>
        </DialogHeader>

        {isPdf && (
          <label className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-xs text-heading cursor-pointer select-none">
            <input
              type="checkbox"
              checked={forceOcr}
              onChange={(e) => setForceOcr(e.target.checked)}
              disabled={isSubmitting}
              className="h-3.5 w-3.5 rounded border-border accent-brand-primary"
            />
            <span>Quét lại toàn bộ OCR (nếu chữ trước đó bị lỗi)</span>
          </label>
        )}

        <DialogFooter className="gap-2 sm:gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => handleOpenChange(false)}
            disabled={isSubmitting}
          >
            Hủy
          </Button>
          <Button
            size="sm"
            onClick={() => {
              const selected = forceOcr
              setForceOcr(false)
              onConfirm(selected)
            }}
            loading={isSubmitting}
            loadingText="Đang xử lý..."
          >
            Xử lý lại
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
