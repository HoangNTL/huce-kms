"use client"

import Link from "next/link"
import { ArrowRight, FileText, FolderOpen, Plus } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { DocumentStatusBadge, type DocumentMetadata } from "@/features/documents"
import { ROUTES } from "@/constants/routes"
import { formatBytes } from "@/lib/utils"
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
    <Card className="rounded-2xl border border-border bg-surface shadow-xs py-0 gap-0">
      <CardHeader className="flex flex-row items-center justify-between px-5 pt-4 pb-3">
        <div>
          <CardTitle className="font-heading text-sm font-bold text-heading">
            Tài liệu Tri thức Mới nhất
          </CardTitle>
          <CardDescription className="text-xs text-muted">
            Các văn bản, quyết định và quy chế vừa nạp vào cơ sở dữ liệu
          </CardDescription>
        </div>
        <Link
          href={ROUTES.ADMIN.DOCUMENTS}
          className="flex items-center gap-1 text-xs font-semibold text-brand-primary hover:underline"
        >
          <span>Xem tất cả</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </CardHeader>
      <CardContent className="space-y-2.5 px-5 pb-4 text-xs">
        {isLoading ? (
          <div className="space-y-2.5">
            {Array.from({ length: 4 }).map((_, idx) => (
              <div
                key={idx}
                className="flex items-center justify-between rounded-xl border border-border/80 p-3"
              >
                <div className="flex items-center gap-3">
                  <Skeleton className="h-9 w-9 rounded-lg" />
                  <div className="space-y-1.5">
                    <Skeleton className="h-4 w-44" />
                    <Skeleton className="h-3 w-28" />
                  </div>
                </div>
                <Skeleton className="h-6 w-20 rounded-full" />
              </div>
            ))}
          </div>
        ) : hasError ? (
          <SectionErrorState
            message="Không thể tải danh sách tài liệu mới nhất."
            onRetry={onRetry}
          />
        ) : documents.length > 0 ? (
          documents.map((doc) => {
            const chunks = doc.chunk_count ?? 0
            return (
              <div
                key={doc.id}
                className="flex items-center justify-between rounded-xl border border-border/80 bg-surface/50 p-3 transition-colors hover:bg-surface-hover/70"
              >
                <div className="flex items-center gap-3 overflow-hidden">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-indigo-100 bg-indigo-50 text-indigo-600 dark:border-indigo-900 dark:bg-indigo-950/50 dark:text-indigo-400">
                    <FileText className="h-4.5 w-4.5" />
                  </div>
                  <div className="overflow-hidden">
                    <Link
                      href={ROUTES.ADMIN.DOCUMENT_DETAIL(String(doc.id))}
                      className="block truncate font-semibold text-heading transition-colors hover:text-brand-primary"
                      title={doc.title}
                    >
                      {doc.title}
                    </Link>
                    <p className="text-2xs text-muted">
                      {chunks} chunks • {formatBytes(doc.file_size)} •{" "}
                      <span className="font-medium text-heading/80">
                        {typeof doc.category === "object" && doc.category !== null
                          ? doc.category.name
                          : doc.category || "Quy chế chung"}
                      </span>
                    </p>
                  </div>
                </div>

                <div className="shrink-0 pl-2">
                  <DocumentStatusBadge status={doc.status} />
                </div>
              </div>
            )
          })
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
