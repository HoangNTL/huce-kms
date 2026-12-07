"use client"

import * as React from "react"
import { FileText, UploadCloud, X } from "lucide-react"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { toast } from "@/components/ui/sonner"
import { documentService } from "../services/document-service"
import type { DocumentPreview } from "../types"
import { categoryService, type CategoryItem } from "@/features/categories"

const MAX_FILES_PER_BATCH = 5
const MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024
const ALLOWED_EXTENSIONS = new Set([
  ".pdf",
  ".txt",
  ".md",
  ".docx",
  ".xlsx",
  ".jpg",
  ".jpeg",
  ".png",
  ".webp",
])

interface UploadReviewItem {
  key: string
  file: File
  title: string
  preview?: DocumentPreview
  previewError?: string
  selected: boolean
  uploaded: boolean
  uploadError?: string
}

interface DocumentUploadModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSuccess?: () => void
}

function getErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

export function DocumentUploadModal({ open, onOpenChange, onSuccess }: DocumentUploadModalProps) {
  const [items, setItems] = React.useState<UploadReviewItem[]>([])
  const [step, setStep] = React.useState<"select" | "review">("select")
  const [categories, setCategories] = React.useState<CategoryItem[]>([])
  const [selectedCategoryId, setSelectedCategoryId] = React.useState<string>("")
  const [isLoading, setIsLoading] = React.useState(false)
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)

  const categoryOptions: Record<string, string> = React.useMemo(() => {
    const map: Record<string, string> = {}
    for (const cat of categories) {
      map[String(cat.id)] = cat.name
    }
    return map
  }, [categories])

  const handleOpenChange = (isOpen: boolean) => {
    if (!isOpen && isLoading) return
    if (!isOpen) {
      setItems([])
      setStep("select")
      if (fileInputRef.current) fileInputRef.current.value = ""
    }
    onOpenChange(isOpen)
  }

  React.useEffect(() => {
    if (!open) return
    let cancelled = false
    categoryService
      .getCategories()
      .then((cats) => {
        if (cancelled) return
        setCategories(cats || [])
        if (cats?.length) {
          setSelectedCategoryId((prev) => prev || String(cats[0].id))
        }
      })
      .catch(() => {
        if (!cancelled) {
          toast.error("Không thể tải danh mục tài liệu")
        }
      })
    return () => {
      cancelled = true
    }
  }, [open])

  const handleFilesChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFiles = Array.from(event.target.files ?? [])
    event.target.value = ""
    if (selectedFiles.length === 0) return

    if (selectedFiles.length > MAX_FILES_PER_BATCH) {
      toast.error(`Mỗi lượt chỉ được chọn tối đa ${MAX_FILES_PER_BATCH} tệp.`)
      return
    }

    const rejected: string[] = []
    const accepted = selectedFiles.filter((file) => {
      const extension = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`
      if (!ALLOWED_EXTENSIONS.has(extension)) {
        rejected.push(`${file.name}: định dạng không được hỗ trợ`)
        return false
      }
      if (file.size > MAX_FILE_SIZE_BYTES) {
        rejected.push(`${file.name}: vượt quá 50 MB`)
        return false
      }
      return true
    })

    if (rejected.length > 0) {
      toast.error("Một số tệp không thể chọn", { description: rejected.join("; ") })
    }

    setItems(
      accepted.map((file, index) => ({
        key: `${file.name}-${file.lastModified}-${index}`,
        file,
        title: file.name.replace(/\.[^/.]+$/, "").trim() || file.name,
        selected: true,
        uploaded: false,
      }))
    )
    setStep("select")
  }

  const handleRemoveFile = (key: string) => {
    setItems((current) => current.filter((item) => item.key !== key))
  }

  const handlePreview = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (items.length === 0 || isLoading) return

    setIsLoading(true)
    const reviewedItems: UploadReviewItem[] = []
    for (const item of items) {
      try {
        const preview = await documentService.previewUpload(item.file)
        reviewedItems.push({
          ...item,
          preview,
          previewError: undefined,
          selected: true,
        })
      } catch (error) {
        reviewedItems.push({
          ...item,
          preview: undefined,
          previewError: getErrorMessage(error, "Không thể trích xuất nội dung tệp."),
          selected: false,
        })
      }
    }
    setItems(reviewedItems)
    setStep("review")
    setIsLoading(false)

    const successfulPreviews = reviewedItems.filter((item) => item.preview).length
    if (successfulPreviews === reviewedItems.length) {
      toast.success(`Đã xem trước ${successfulPreviews} tệp`)
    } else {
      toast.warning(`Xem trước được ${successfulPreviews}/${reviewedItems.length} tệp`, {
        description: "Các tệp lỗi chưa được lưu vào kho.",
      })
    }
  }

  const handleUploadReviewed = async () => {
    if (isLoading) return
    const selectedItems = items.filter((item) => item.selected && item.preview && !item.uploaded)
    if (selectedItems.length === 0) {
      toast.error("Chọn ít nhất một tệp đã xem trước để đưa vào kho.")
      return
    }

    setIsLoading(true)
    let uploadedThisRun = 0
    const updatedItems = [...items]

    for (const item of selectedItems) {
      try {
        await documentService.uploadDocument(
          item.file,
          item.title.trim() || undefined,
          selectedCategoryId || undefined
        )
        const itemIndex = updatedItems.findIndex((candidate) => candidate.key === item.key)
        updatedItems[itemIndex] = { ...item, uploaded: true, uploadError: undefined }
        uploadedThisRun += 1
        setItems([...updatedItems])
      } catch (error) {
        const itemIndex = updatedItems.findIndex((candidate) => candidate.key === item.key)
        updatedItems[itemIndex] = {
          ...item,
          uploadError: getErrorMessage(error, "Không thể tải tệp lên."),
        }
        setItems([...updatedItems])
      }
    }

    setIsLoading(false)
    if (uploadedThisRun > 0) onSuccess?.()

    const remainingSelected = updatedItems.some(
      (item) => item.selected && item.preview && !item.uploaded
    )
    if (remainingSelected) {
      toast.error("Một số tệp chưa được đưa vào kho", {
        description: "Kiểm tra lỗi từng tệp rồi thử lại.",
      })
      return
    }

    const totalUploaded = updatedItems.filter((item) => item.uploaded).length
    toast.success(`Đã đưa ${totalUploaded} tài liệu vào hàng đợi lập chỉ mục`)
    handleOpenChange(false)
  }

  const selectedCount = items.filter(
    (item) => item.selected && item.preview && !item.uploaded
  ).length

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto rounded-2xl sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="font-heading text-lg font-bold text-heading">
            {step === "select" ? "Tải lên tài liệu" : "Duyệt tài liệu trước khi lưu"}
          </DialogTitle>
          <DialogDescription>
            {step === "select"
              ? `Chọn tối đa ${MAX_FILES_PER_BATCH} tệp. Hệ thống trích xuất nội dung để bạn xem trước; chưa đưa vào kho.`
              : "Kiểm tra nội dung đã trích xuất, bỏ chọn tệp không cần, rồi xác nhận đưa các tệp đã chọn vào kho."}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <div className="space-y-1.5">
            <Label htmlFor="category">Danh mục tài liệu</Label>
            <Select
              items={categoryOptions}
              value={selectedCategoryId}
              onValueChange={(value) => setSelectedCategoryId(value || "")}
              disabled={isLoading}
            >
              <SelectTrigger id="category" className="w-full rounded-lg text-xs">
                <SelectValue placeholder="Chọn danh mục">
                  {(value) => categoryOptions[String(value)] || "Chọn danh mục"}
                </SelectValue>
              </SelectTrigger>
              <SelectContent>
                {categories.length > 0 ? (
                  categories.map((category) => (
                    <SelectItem key={String(category.id)} value={String(category.id)}>
                      {category.name}
                    </SelectItem>
                  ))
                ) : (
                  <SelectItem value="" disabled>
                    Chưa có danh mục nào
                  </SelectItem>
                )}
              </SelectContent>
            </Select>
          </div>

          {step === "select" ? (
            <form onSubmit={handlePreview} className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="document-files">Tệp tài liệu</Label>
                <div className="relative flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed border-border bg-surface/50 p-6 text-center transition-colors hover:bg-surface">
                  <input
                    ref={fileInputRef}
                    id="document-files"
                    type="file"
                    multiple
                    accept=".pdf,.txt,.md,.docx,.xlsx,.jpg,.jpeg,.png,.webp"
                    onChange={handleFilesChange}
                    disabled={isLoading}
                    className="absolute inset-0 cursor-pointer opacity-0"
                  />
                  <UploadCloud className="mb-2 h-8 w-8 text-brand-primary" />
                  <p className="text-xs font-semibold text-heading">
                    Kéo thả hoặc nhấp để chọn tối đa {MAX_FILES_PER_BATCH} tệp
                  </p>
                  <p className="mt-1 text-2xs text-muted">
                    PDF, DOCX, XLSX, TXT, MD, JPG, PNG, WEBP · tối đa 50 MB/tệp.
                  </p>
                </div>
              </div>

              {items.length > 0 && (
                <ul className="space-y-2">
                  {items.map((item) => (
                    <li
                      key={item.key}
                      className="flex items-center gap-3 rounded-lg border border-border p-3"
                    >
                      <FileText className="h-4 w-4 shrink-0 text-brand-primary" />
                      <div className="min-w-0 flex-1 space-y-1">
                        <p
                          className="truncate text-xs font-medium text-heading"
                          title={item.file.name}
                        >
                          {item.file.name} · {(item.file.size / 1024 / 1024).toFixed(2)} MB
                        </p>
                        <Input
                          aria-label={`Tên tài liệu cho ${item.file.name}`}
                          value={item.title}
                          onChange={(event) =>
                            setItems((current) =>
                              current.map((candidate) =>
                                candidate.key === item.key
                                  ? { ...candidate, title: event.target.value }
                                  : candidate
                              )
                            )
                          }
                          disabled={isLoading}
                          className="h-8 text-xs"
                        />
                      </div>
                      <button
                        type="button"
                        onClick={() => handleRemoveFile(item.key)}
                        disabled={isLoading}
                        aria-label={`Bỏ tệp ${item.file.name}`}
                        className="shrink-0 text-muted transition-colors hover:text-destructive"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}

              <DialogFooter className="gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => handleOpenChange(false)}
                  disabled={isLoading}
                >
                  Hủy
                </Button>
                <Button
                  type="submit"
                  size="sm"
                  loading={isLoading}
                  loadingText="Đang trích xuất..."
                  disabled={items.length === 0}
                >
                  Xem trước nội dung
                </Button>
              </DialogFooter>
            </form>
          ) : (
            <>
              <div className="space-y-3">
                {items.map((item) => (
                  <article key={item.key} className="space-y-2 rounded-xl border border-border p-3">
                    <div className="flex items-start gap-2">
                      <input
                        type="checkbox"
                        checked={item.selected}
                        disabled={isLoading || !item.preview || item.uploaded}
                        onChange={(event) =>
                          setItems((current) =>
                            current.map((candidate) =>
                              candidate.key === item.key
                                ? { ...candidate, selected: event.target.checked }
                                : candidate
                            )
                          )
                        }
                        aria-label={`Đưa ${item.file.name} vào kho`}
                        className="mt-1 rounded border-border text-brand-primary"
                      />
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-medium break-all text-heading">
                          {item.file.name} · {(item.file.size / 1024 / 1024).toFixed(2)} MB
                        </p>
                        {item.preview && (
                          <p className="mt-0.5 text-2xs text-muted">
                            Đã trích xuất {item.preview.pages.length} trang
                          </p>
                        )}
                        {item.uploaded && (
                          <p className="mt-1 text-xs text-emerald-700">
                            Đã đưa vào hàng đợi lập chỉ mục
                          </p>
                        )}
                      </div>
                    </div>

                    {item.preview && (
                      <>
                        <Input
                          aria-label={`Tên tài liệu cho ${item.file.name}`}
                          value={item.title}
                          onChange={(event) =>
                            setItems((current) =>
                              current.map((candidate) =>
                                candidate.key === item.key
                                  ? { ...candidate, title: event.target.value }
                                  : candidate
                              )
                            )
                          }
                          disabled={isLoading || item.uploaded}
                          className="h-8 text-xs"
                        />
                        <pre className="max-h-40 overflow-y-auto rounded-lg bg-muted/40 p-3 text-xs leading-relaxed whitespace-pre-wrap text-body">
                          {item.preview.text || "Không trích xuất được nội dung văn bản."}
                        </pre>
                      </>
                    )}

                    {item.previewError && (
                      <p className="rounded-lg bg-amber-50 p-2 text-xs text-amber-900">
                        Không thể xem trước; tệp chưa được lưu. {item.previewError}
                      </p>
                    )}
                    {item.uploadError && (
                      <p className="rounded-lg bg-rose-50 p-2 text-xs text-rose-800">
                        Tải lên thất bại: {item.uploadError}
                      </p>
                    )}
                  </article>
                ))}
              </div>

              <p className="text-xs text-muted">
                Tệp chưa chọn hoặc không trích xuất được sẽ không được tải lên.
              </p>

              <DialogFooter className="gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => handleOpenChange(false)}
                  disabled={isLoading}
                >
                  Hủy
                </Button>
                {!items.some((item) => item.uploaded) && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setStep("select")}
                    disabled={isLoading}
                  >
                    Quay lại
                  </Button>
                )}
                <Button
                  type="button"
                  size="sm"
                  onClick={handleUploadReviewed}
                  loading={isLoading}
                  loadingText="Đang tải và lập chỉ mục..."
                  disabled={selectedCount === 0}
                >
                  Tải lên và lập chỉ mục ({selectedCount})
                </Button>
              </DialogFooter>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
