"use client"

import * as React from "react"
import Link from "next/link"
import { Plus, Search, Trash2, RotateCcw, FolderOpen, AlertCircle, Pencil } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@/components/ui/table"
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import { Empty, EmptyHeader, EmptyTitle, EmptyMedia } from "@/components/ui/empty"
import {
  DocumentStatus,
  DocumentStatusBadge,
  DocumentUploadModal,
  DocumentEditModal,
  DocumentReprocessDialog,
  documentService,
  type DocumentMetadata,
} from "@/features/documents"
import { categoryService, type CategoryItem } from "@/features/categories"
import { DataTablePagination } from "@/components/shared/data-table-pagination"
import { TableSkeleton } from "@/components/shared/table-skeleton"
import { toast } from "@/components/ui/sonner"
import { ROUTES } from "@/constants/routes"
import { formatBytes } from "@/lib/utils"

const DOCUMENT_STATUS_OPTIONS: Record<string, string> = {
  ALL: "Tất cả trạng thái",
  INDEXED: "Đã lập chỉ mục",
  UPLOADED: "Bản nháp",
  PROCESSING: "Đang xử lý",
  FAILED: "Lỗi",
}

export default function AdminDocumentsPage() {
  const [documents, setDocuments] = React.useState<DocumentMetadata[]>([])
  const [categories, setCategories] = React.useState<CategoryItem[]>([])
  const [isUploadOpen, setIsUploadOpen] = React.useState(false)
  const [isLoading, setIsLoading] = React.useState(true)
  const [searchTerm, setSearchTerm] = React.useState("")
  const [debouncedSearchTerm, setDebouncedSearchTerm] = React.useState("")
  const [categoryFilter, setCategoryFilter] = React.useState<string>("ALL")
  const [statusFilter, setStatusFilter] = React.useState<string>("ALL")
  const [currentPage, setCurrentPage] = React.useState(1)
  const [pageSize, setPageSize] = React.useState(10)
  const [totalItems, setTotalItems] = React.useState(0)
  const [refreshKey, setRefreshKey] = React.useState(0)

  // Delete Confirmation Dialog State
  const [deleteTarget, setDeleteTarget] = React.useState<{
    id: string | number
    title: string
  } | null>(null)
  const [isDeleting, setIsDeleting] = React.useState(false)
  const [reprocessTarget, setReprocessTarget] = React.useState<DocumentMetadata | null>(null)

  // Edit Modal State
  const [editTarget, setEditTarget] = React.useState<DocumentMetadata | null>(null)
  const [processingId, setProcessingId] = React.useState<string | null>(null)

  const categoryOptions: Record<string, string> = React.useMemo(() => {
    const map: Record<string, string> = { ALL: "Tất cả danh mục" }
    for (const cat of categories) {
      map[String(cat.id)] = cat.name
    }
    return map
  }, [categories])

  // Load categories once
  React.useEffect(() => {
    let ignore = false
    categoryService
      .getCategories()
      .then((cats) => {
        if (!ignore) setCategories(cats || [])
      })
      .catch(() => {
        if (!ignore) setCategories([])
      })
    return () => {
      ignore = true
    }
  }, [])

  // Debounce search input before triggering API requests
  React.useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearchTerm(searchTerm)
    }, 300)
    return () => clearTimeout(timer)
  }, [searchTerm])

  // Fetch documents from real API
  React.useEffect(() => {
    let ignore = false
    documentService
      .getDocuments({
        page: currentPage,
        pageSize,
        search: debouncedSearchTerm.trim() || undefined,
        category_id: categoryFilter !== "ALL" ? categoryFilter : undefined,
        status: statusFilter !== "ALL" ? statusFilter.toLowerCase() : undefined,
      })
      .then((res) => {
        if (!ignore) {
          setDocuments(res.items)
          setTotalItems(res.total)
          setIsLoading(false)
        }
      })
      .catch((err) => {
        if (!ignore) {
          toast.error("Không thể tải danh sách tài liệu", {
            description: err instanceof Error ? err.message : "Lỗi kết nối máy chủ.",
          })
          setIsLoading(false)
        }
      })
    return () => {
      ignore = true
    }
  }, [currentPage, pageSize, debouncedSearchTerm, categoryFilter, statusFilter, refreshKey])

  // Poll every 5s while any visible document is still processing/pending (paused when tab is hidden)
  const hasInFlightDocs = React.useMemo(
    () =>
      documents.some(
        (d) => d.status === DocumentStatus.PROCESSING || d.status === DocumentStatus.PENDING
      ),
    [documents]
  )

  React.useEffect(() => {
    if (!hasInFlightDocs) return
    const triggerRefresh = () => {
      if (typeof document !== "undefined" && document.hidden) return
      setRefreshKey((k) => k + 1)
    }
    const timer = setInterval(triggerRefresh, 5000)
    const onVisibilityChange = () => {
      if (!document.hidden) {
        setRefreshKey((k) => k + 1)
      }
    }
    document.addEventListener("visibilitychange", onVisibilityChange)
    return () => {
      clearInterval(timer)
      document.removeEventListener("visibilitychange", onVisibilityChange)
    }
  }, [hasInFlightDocs])

  const executeProcessDocument = async (doc: DocumentMetadata, forceOcr = false) => {
    setProcessingId(String(doc.id))
    try {
      await documentService.processDocument(doc.id, forceOcr)
      toast.info("Đang xử lý tài liệu", {
        description: `Tài liệu "${doc.title}" đã được đưa vào hàng đợi lập chỉ mục nền.`,
      })
      setReprocessTarget(null)
      setRefreshKey((k) => k + 1)
    } catch (err) {
      toast.error("Không thể xử lý tài liệu", {
        description: err instanceof Error ? err.message : "Vui lòng thử lại sau.",
      })
    } finally {
      setProcessingId(null)
    }
  }

  const handleProcessDocument = (doc: DocumentMetadata) => {
    if (doc.status === DocumentStatus.INDEXED) {
      setReprocessTarget(doc)
      return
    }
    void executeProcessDocument(doc, false)
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    setIsDeleting(true)
    try {
      await documentService.deleteDocument(deleteTarget.id)
      toast.success("Đã xóa tài liệu khỏi kho tri thức", {
        description: `Tài liệu "${deleteTarget.title}" và toàn bộ vector nhúng đã được gỡ bỏ.`,
      })
      setDeleteTarget(null)
      setRefreshKey((k) => k + 1)
    } catch (err) {
      toast.error("Xóa tài liệu thất bại", {
        description: err instanceof Error ? err.message : "Lỗi kết nối máy chủ.",
      })
    } finally {
      setIsDeleting(false)
    }
  }

  const hasActiveFilters = searchTerm !== "" || categoryFilter !== "ALL" || statusFilter !== "ALL"

  return (
    <div className="space-y-6">
      {/* Page Title: Clean & Focused */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
            Quản lý Tài liệu
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            onClick={() => setIsUploadOpen(true)}
            className="h-8 gap-1.5 rounded-lg bg-brand-primary text-xs font-medium text-white shadow-xs hover:bg-brand-primary-hover"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Tải lên</span>
          </Button>
        </div>
      </div>

      <Card className="gap-0 overflow-hidden rounded-2xl border border-slate-200/80 bg-surface py-0 shadow-xs">
        {/* Filter toolbar: Perfectly compact with p-4 */}
        <div className="border-b border-border/50 p-4">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            {/* Search Input */}
            <div className="relative w-full sm:w-80">
              <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
              <Input
                placeholder="Tìm kiếm tài liệu..."
                value={searchTerm}
                onChange={(e) => {
                  setSearchTerm(e.target.value)
                  setCurrentPage(1)
                }}
                className="rounded-lg pl-9 text-xs"
              />
            </div>

            {/* Filter toolbar */}
            <div className="flex flex-wrap items-center gap-2">
              <Select
                items={categoryOptions}
                value={categoryFilter}
                onValueChange={(val) => {
                  setCategoryFilter(val ?? "ALL")
                  setCurrentPage(1)
                }}
              >
                <SelectTrigger className="h-8 min-w-40 rounded-lg text-xs">
                  <SelectValue placeholder="Tất cả danh mục">
                    {(val) => categoryOptions[String(val)] || "Tất cả danh mục"}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent align="start" className="min-w-56">
                  <SelectItem value="ALL">Tất cả danh mục</SelectItem>
                  {categories.map((cat) => (
                    <SelectItem key={String(cat.id)} value={String(cat.id)}>
                      {cat.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <Select
                items={DOCUMENT_STATUS_OPTIONS}
                value={statusFilter}
                onValueChange={(val) => {
                  setStatusFilter(val ?? "ALL")
                  setCurrentPage(1)
                }}
              >
                <SelectTrigger className="h-8 min-w-36 rounded-lg text-xs">
                  <SelectValue placeholder="Tất cả trạng thái">
                    {(val) => DOCUMENT_STATUS_OPTIONS[String(val)] || "Tất cả trạng thái"}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent align="start" className="min-w-44">
                  <SelectItem value="ALL">Tất cả trạng thái</SelectItem>
                  <SelectItem value="INDEXED">Đã lập chỉ mục</SelectItem>
                  <SelectItem value="UPLOADED">Bản nháp</SelectItem>
                  <SelectItem value="PROCESSING">Đang xử lý</SelectItem>
                  <SelectItem value="FAILED">Lỗi</SelectItem>
                </SelectContent>
              </Select>

              {hasActiveFilters && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setSearchTerm("")
                    setCategoryFilter("ALL")
                    setStatusFilter("ALL")
                    setCurrentPage(1)
                  }}
                  className="h-8 gap-1 rounded-lg text-xs text-muted hover:text-heading"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>Đặt lại</span>
                </Button>
              )}
            </div>
          </div>
        </div>

        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow className="border-b border-border/60 bg-muted/40 hover:bg-muted/40">
                  <TableHead className="w-14 text-center text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    STT
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Tiêu đề
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Tên tệp
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Danh mục
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Kích thước
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Số chunks
                  </TableHead>
                  <TableHead className="text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Trạng thái
                  </TableHead>
                  <TableHead className="pr-5 text-right text-2xs font-semibold tracking-wider text-slate-400 uppercase">
                    Thao tác
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {isLoading ? (
                  <TableSkeleton columns={8} rows={6} />
                ) : documents.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={8} className="py-10 text-center">
                      <Empty className="border-0 p-0">
                        <EmptyMedia
                          variant="icon"
                          className="h-10 w-10 rounded-full bg-slate-100 text-slate-400"
                        >
                          <FolderOpen className="h-5 w-5" />
                        </EmptyMedia>
                        <EmptyHeader>
                          <EmptyTitle className="text-sm font-medium text-slate-600">
                            {hasActiveFilters
                              ? "Không tìm thấy tài liệu phù hợp"
                              : "Chưa có tài liệu"}
                          </EmptyTitle>
                        </EmptyHeader>
                      </Empty>
                    </TableCell>
                  </TableRow>
                ) : (
                  documents.map((doc, idx) => {
                    const stt = (currentPage - 1) * pageSize + idx + 1
                    const categoryName =
                      typeof doc.category === "object" && doc.category?.name
                        ? doc.category.name
                        : typeof doc.category === "string" && doc.category.trim()
                          ? doc.category
                          : null

                    return (
                      <TableRow
                        key={String(doc.id)}
                        className="transition-colors hover:bg-muted/50"
                      >
                        {/* Column STT */}
                        <TableCell className="w-14 text-center text-xs font-medium text-slate-500">
                          {stt}
                        </TableCell>

                        {/* Column tiêu đề */}
                        <TableCell>
                          <Link
                            href={ROUTES.ADMIN.DOCUMENT_DETAIL(String(doc.id))}
                            className="block max-w-sm truncate text-xs font-medium text-heading hover:text-brand-primary hover:underline"
                            title={doc.title}
                          >
                            {doc.title}
                          </Link>
                        </TableCell>

                        {/* Column tên tệp gốc */}
                        <TableCell>
                          <span
                            className="block max-w-xs truncate text-xs text-muted"
                            title={doc.file_name}
                          >
                            {doc.file_name}
                          </span>
                        </TableCell>

                        {/* Column Danh mục */}
                        <TableCell className="text-xs font-medium text-slate-600">
                          {categoryName ? (
                            categoryName
                          ) : (
                            <span className="font-normal text-muted italic">Chưa phân loại</span>
                          )}
                        </TableCell>

                        {/* Column Kích thước */}
                        <TableCell className="text-xs font-normal text-slate-500">
                          {formatBytes(doc.file_size)}
                        </TableCell>

                        {/* Column Số chunks */}
                        <TableCell className="text-xs font-medium text-slate-600">
                          {(doc.status === DocumentStatus.PROCESSING ||
                            doc.status === DocumentStatus.PENDING) &&
                          (doc.chunk_count ?? 0) === 0 ? (
                            <span className="text-muted">—</span>
                          ) : (
                            (doc.chunk_count ?? 0)
                          )}
                        </TableCell>

                        {/* Column Trạng thái */}
                        <TableCell>
                          <div
                            className="inline-flex items-center gap-1.5"
                            title={
                              doc.status === DocumentStatus.FAILED && doc.error_message
                                ? doc.error_message
                                : undefined
                            }
                          >
                            <DocumentStatusBadge status={doc.status} />
                          </div>
                        </TableCell>

                        {/* Column Thao tác: Xử lý lại, Chỉnh sửa, Xóa */}
                        <TableCell className="pr-5 text-right">
                          <div className="flex items-center justify-end gap-1">
                            {(doc.status === DocumentStatus.FAILED ||
                              doc.status === DocumentStatus.INDEXED ||
                              doc.status === DocumentStatus.UPLOADED ||
                              doc.status === DocumentStatus.PENDING) && (
                              <Button
                                variant="ghost"
                                size="icon-sm"
                                onClick={() => handleProcessDocument(doc)}
                                disabled={processingId === String(doc.id)}
                                className="h-7 w-7 rounded-lg text-brand-primary hover:bg-brand-primary/10"
                                title={
                                  doc.status === DocumentStatus.FAILED ||
                                  doc.status === DocumentStatus.INDEXED
                                    ? "Xử lý lại"
                                    : "Lập chỉ mục"
                                }
                                aria-label={
                                  doc.status === DocumentStatus.FAILED ||
                                  doc.status === DocumentStatus.INDEXED
                                    ? "Xử lý lại"
                                    : "Lập chỉ mục"
                                }
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </Button>
                            )}
                            {/* Nút Chỉnh sửa */}
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              onClick={() => setEditTarget(doc)}
                              disabled={doc.status === DocumentStatus.PROCESSING}
                              className="h-7 w-7 rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800 disabled:opacity-40"
                              title={
                                doc.status === DocumentStatus.PROCESSING
                                  ? "Không thể chỉnh sửa khi tài liệu đang xử lý"
                                  : "Chỉnh sửa tài liệu"
                              }
                              aria-label="Chỉnh sửa tài liệu"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </Button>

                            {/* Nút Xóa */}
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              onClick={() => setDeleteTarget({ id: doc.id, title: doc.title })}
                              className="h-7 w-7 rounded-lg text-rose-500 hover:bg-rose-50 hover:text-rose-600"
                              title="Xóa tài liệu"
                              aria-label="Xóa tài liệu"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </div>

          {/* Table Footer with Pagination & Result Count (Automatically hidden when totalItems === 0) */}
          <DataTablePagination
            currentPage={currentPage}
            pageSize={pageSize}
            totalItems={totalItems}
            onPageChange={setCurrentPage}
            onPageSizeChange={(newSize) => {
              setPageSize(newSize)
              setCurrentPage(1)
            }}
            pageSizeOptions={[5, 10, 20]}
          />
        </CardContent>
      </Card>

      {/* Delete Confirmation Dialog */}
      <Dialog open={!!deleteTarget} onOpenChange={(open) => !open && setDeleteTarget(null)}>
        <DialogContent className="rounded-2xl sm:max-w-md">
          <DialogHeader>
            <div className="flex items-center gap-2">
              <AlertCircle className="h-5 w-5 text-rose-600" />
              <DialogTitle className="font-heading text-lg font-bold text-heading">
                Xóa tài liệu
              </DialogTitle>
            </div>
            <DialogDescription className="pt-1 text-xs text-muted">
              Tài liệu <strong className="text-heading">&ldquo;{deleteTarget?.title}&rdquo;</strong>{" "}
              và toàn bộ dữ liệu liên quan sẽ bị xóa vĩnh viễn.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setDeleteTarget(null)}
              disabled={isDeleting}
            >
              Hủy
            </Button>
            <Button
              size="sm"
              variant="destructive"
              onClick={handleConfirmDelete}
              loading={isDeleting}
              loadingText="Đang xóa..."
            >
              Xác nhận
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Document Upload Modal */}
      <DocumentUploadModal
        open={isUploadOpen}
        onOpenChange={setIsUploadOpen}
        onSuccess={() => {
          setRefreshKey((k) => k + 1)
        }}
      />

      {/* Document Edit Modal */}
      <DocumentEditModal
        open={Boolean(editTarget)}
        onOpenChange={(isOpen) => {
          if (!isOpen) setEditTarget(null)
        }}
        document={editTarget}
        categories={categories}
        onSuccess={() => {
          setEditTarget(null)
          setRefreshKey((k) => k + 1)
        }}
      />

      {/* Re-process Confirmation Dialog for INDEXED documents */}
      <DocumentReprocessDialog
        open={Boolean(reprocessTarget)}
        onOpenChange={(isOpen) => {
          if (!isOpen) setReprocessTarget(null)
        }}
        documentTitle={reprocessTarget?.title}
        fileType={reprocessTarget?.file_type}
        isSubmitting={Boolean(reprocessTarget && processingId === String(reprocessTarget.id))}
        onConfirm={(forceOcr) => {
          if (reprocessTarget) void executeProcessDocument(reprocessTarget, forceOcr)
        }}
      />
    </div>
  )
}
