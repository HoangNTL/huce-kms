"use client"

import Link from "next/link"
import { ArrowRight, FolderOpen, Plus } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { DocumentStatus, DocumentStatusBadge, type DocumentMetadata } from "@/features/documents"
import { ROUTES } from "@/constants/routes"
import { formatVnFullDate } from "../lib/date-utils"
import { SectionErrorState } from "./section-error-card"

interface RecentDocumentsCardProps {
  documents: DocumentMetadata[]
  isLoading: boolean
  hasError: boolean
  onRetry: () => void
  onUploadClick: () => void
}

export function RecentDocumentsCard({
  documents,
  isLoading,
  hasError,
  onRetry,
  onUploadClick,
}: RecentDocumentsCardProps) {
  return (
    <Card className="rounded-xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between px-5 pt-4 pb-3">
        <CardTitle className="font-heading text-sm font-bold text-heading">
          Tài liệu mới nhất
        </CardTitle>
        <Link
          href={ROUTES.ADMIN.DOCUMENTS}
          className="flex items-center gap-1 text-xs font-semibold text-brand-primary hover:underline"
        >
          <span>Xem tất cả</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </CardHeader>
      <CardContent className="px-5 pb-4 text-xs">
        {isLoading ? (
          <div className="divide-y divide-border/70">
            {Array.from({ length: 5 }).map((_, idx) => (
              <div key={idx} className="flex items-center justify-between py-2.5">
                <div className="space-y-1">
                  <Skeleton className="h-3.5 w-48" />
                  <Skeleton className="h-3 w-32" />
                </div>
                <Skeleton className="h-4 w-20 rounded" />
              </div>
            ))}
          </div>
        ) : hasError ? (
          <SectionErrorState
            message="Không thể tải danh sách tài liệu mới nhất."
            onRetry={onRetry}
          />
        ) : documents.length > 0 ? (
          <div className="divide-y divide-border/70">
            {documents.map((doc) => {
              const chunks = doc.chunk_count ?? 0
              const categoryName =
                typeof doc.category === "object" && doc.category !== null
                  ? doc.category.name
                  : doc.category || "Chưa phân loại"
              const uploadedDate = doc.created_at ? formatVnFullDate(doc.created_at) : null
              const isIndexed = doc.status === DocumentStatus.INDEXED

              return (
                <div
                  key={doc.id}
                  className="-mx-2 flex items-center justify-between gap-3 rounded-lg px-2 py-2.5 transition-colors first:pt-1 last:pb-1 hover:bg-muted/30"
                >
                  <div className="min-w-0">
                    <Link
                      href={ROUTES.ADMIN.DOCUMENT_DETAIL(String(doc.id))}
                      className="block truncate font-semibold text-heading transition-colors hover:text-brand-primary"
                      title={doc.title}
                    >
                      {doc.title}
                    </Link>
                    <p className="truncate text-2xs text-muted-foreground">
                      {chunks} đoạn •{" "}
                      <span className="font-medium text-heading/85">{categoryName}</span>
                      {uploadedDate ? (
                        <span title={`Tải lên ngày ${uploadedDate}`}>
                          {" "}
                          • {uploadedDate}
                        </span>
                      ) : null}
                    </p>
                  </div>

                  <div className="shrink-0">
                    {isIndexed ? (
                      <span className="inline-flex items-center gap-1.5 text-2xs font-medium text-emerald-700 dark:text-emerald-400">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
                        <span>Đã lập chỉ mục</span>
                      </span>
                    ) : (
                      <DocumentStatusBadge status={doc.status} />
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        ) : (
          <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border py-8 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-muted/40 text-muted">
              <FolderOpen className="h-5 w-5" />
            </div>
            <h4 className="mt-2 text-xs font-semibold text-heading">
              Chưa có tài liệu
            </h4>
            <Button
              size="sm"
              variant="outline"
              onClick={onUploadClick}
              className="mt-3 h-8 gap-1.5 border-brand-primary/30 text-xs font-medium text-brand-primary hover:bg-brand-primary-subtle"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Tải lên</span>
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
