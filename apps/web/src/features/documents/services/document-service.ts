import { apiClient } from "@/lib/api-client"
import {
  DocumentStatus,
  type DocumentMetadata,
  type DocumentDetail,
  type DocumentPreview,
} from "../types"
import type { PaginatedResponse, PaginationParams } from "@/types/api"

export const documentService = {
  async getDocuments(params?: PaginationParams): Promise<PaginatedResponse<DocumentMetadata>> {
    const page = Number(params?.page || 1)
    const pageSize = Number(params?.pageSize || 10)
    const skip = (page - 1) * pageSize
    const queryParams: Record<string, string | number | undefined> = {
      skip,
      limit: pageSize,
      q: params?.search ? String(params.search) : undefined,
      category_id: params?.category_id ? String(params.category_id) : undefined,
      status:
        params?.status != null && params.status !== "ALL"
          ? typeof params.status === "number"
            ? params.status
            : String(params.status).toLowerCase()
          : undefined,
    }

    interface BackendPaginatedResponse {
      items: Array<Record<string, unknown>>
      pagination?: {
        total: number
        total_pages: number
      }
    }

    const res = await apiClient.get<BackendPaginatedResponse>("/documents/", {
      params: queryParams,
    })

    // Normalize PaginatedData from backend
    const items: DocumentMetadata[] = (res?.items || []).map((doc) => {
      const categoryObj = doc.category as { name?: string } | undefined
      return {
        id: String(doc.id || ""),
        title: String(doc.title || ""),
        file_name: String(doc.file_name || ""),
        file_path: doc.file_path ? String(doc.file_path) : undefined,
        file_size: Number(doc.file_size || 0),
        file_type: String(doc.file_type || ""),
        file_hash: doc.file_hash ? String(doc.file_hash) : undefined,
        chunk_count: Number(doc.chunk_count ?? 0),
        total_pages: Number(doc.total_pages ?? 0),
        category: categoryObj?.name
          ? categoryObj.name
          : typeof doc.category === "string"
            ? doc.category
            : undefined,
        category_id: doc.category_id ? String(doc.category_id) : undefined,
        status:
          typeof doc.status === "number" ? (doc.status as DocumentStatus) : DocumentStatus.UPLOADED,
        status_name: doc.status_name ? String(doc.status_name) : undefined,
        status_label: doc.status_label ? String(doc.status_label) : undefined,
        download_url: doc.download_url ? String(doc.download_url) : undefined,
        error_message: doc.error_message ? String(doc.error_message) : null,
        created_at: String(doc.created_at || ""),
        updated_at: doc.updated_at ? String(doc.updated_at) : undefined,
      }
    })

    const total = res?.pagination?.total ?? items.length
    const totalPages = res?.pagination?.total_pages ?? Math.max(1, Math.ceil(total / pageSize))

    return {
      items,
      total,
      page,
      pageSize,
      totalPages,
    }
  },

  async getDocument(id: string | number): Promise<DocumentDetail> {
    interface BackendDocumentDetail extends Record<string, unknown> {
      category?: { name?: string } | string
      chunks?: Array<Record<string, unknown>>
    }

    const doc = await apiClient.get<BackendDocumentDetail>(`/documents/${id}`)
    const categoryObj = doc.category as { name?: string } | undefined

    return {
      id: String(doc.id || id),
      title: String(doc.title || ""),
      file_name: String(doc.file_name || ""),
      file_path: doc.file_path ? String(doc.file_path) : undefined,
      file_size: Number(doc.file_size || 0),
      file_type: String(doc.file_type || ""),
      file_hash: doc.file_hash ? String(doc.file_hash) : undefined,
      chunk_count: Number(doc.chunk_count ?? 0),
      total_pages: Number(doc.total_pages ?? 0),
      category: categoryObj?.name
        ? categoryObj.name
        : typeof doc.category === "string"
          ? doc.category
          : undefined,
      category_id: doc.category_id ? String(doc.category_id) : undefined,
      status:
        typeof doc.status === "number" ? (doc.status as DocumentStatus) : DocumentStatus.UPLOADED,
      status_name: doc.status_name ? String(doc.status_name) : undefined,
      status_label: doc.status_label ? String(doc.status_label) : undefined,
      download_url: doc.download_url ? String(doc.download_url) : undefined,
      error_message: doc.error_message ? String(doc.error_message) : null,
      created_at: String(doc.created_at || ""),
      updated_at: doc.updated_at ? String(doc.updated_at) : undefined,
      source_url: doc.source_url ? String(doc.source_url) : undefined,
      source_type: typeof doc.source_type === "number" ? doc.source_type : undefined,
      source_type_name: doc.source_type_name ? String(doc.source_type_name) : undefined,
      chunks: (doc.chunks || []).map((c) => ({
        id: String(c.id || ""),
        document_id: String(c.document_id ?? id),
        chunk_index: Number(c.chunk_index ?? 0),
        token_count: Number(c.token_count ?? 0),
        page_number: Number(c.page_start ?? c.page_number ?? 1),
        page_start: Number(c.page_start ?? c.page_number ?? 1),
        page_end: Number(c.page_end ?? c.page_start ?? c.page_number ?? 1),
        context: c.context ? String(c.context) : null,
        metadata: (c.metadata && typeof c.metadata === "object" ? c.metadata : {}) as Record<
          string,
          unknown
        >,
        content_hash: c.content_hash ? String(c.content_hash) : null,
        content: String(c.content || ""),
        created_at: c.created_at ? String(c.created_at) : undefined,
      })),
      related_documents: Array.isArray(doc.related_documents)
        ? (doc.related_documents as Record<string, unknown>[]).map((rd) => ({
            id: String(rd.id || ""),
            title: String(rd.title || ""),
            file_name: String(rd.file_name || ""),
            file_size: Number(rd.file_size || 0),
            file_type: String(rd.file_type || ""),
            status:
              typeof rd.status === "number"
                ? (rd.status as DocumentStatus)
                : DocumentStatus.UPLOADED,
            download_url: rd.download_url ? String(rd.download_url) : undefined,
            chunk_count: Number(rd.chunk_count ?? 0),
            total_pages: Number(rd.total_pages ?? 0),
            created_at: String(rd.created_at || ""),
          }))
        : [],
      assets: Array.isArray(doc.assets)
        ? (doc.assets as Record<string, unknown>[]).map((a) => ({
            file_name: String(a.file_name || ""),
            file_type: String(a.file_type || ""),
            download_url: String(a.download_url || ""),
          }))
        : [],
    }
  },

  async uploadDocument(
    file: File,
    title?: string,
    categoryId?: number | string
  ): Promise<DocumentMetadata> {
    const formData = new FormData()
    formData.append("file", file)
    if (title) formData.append("title", title)
    if (categoryId) formData.append("category_id", String(categoryId))

    return apiClient.post<DocumentMetadata>("/documents/upload", formData)
  },

  async previewUpload(file: File): Promise<DocumentPreview> {
    const formData = new FormData()
    formData.append("file", file)
    return apiClient.post<DocumentPreview>("/documents/preview-upload", formData)
  },

  async deleteDocument(id: string | number): Promise<{ message: string }> {
    return apiClient.delete<{ message: string }>(`/documents/${id}`)
  },

  async deleteDocumentAsset(id: string | number, fileName: string): Promise<{ file_name: string }> {
    return apiClient.delete<{ file_name: string }>(
      `/documents/${id}/assets/${encodeURIComponent(fileName)}`
    )
  },

  async updateDocument(
    id: string | number,
    data: { title?: string; category_id?: string | null }
  ): Promise<DocumentMetadata> {
    return apiClient.patch<DocumentMetadata>(`/documents/${id}`, data)
  },

  async getDocumentDownloadUrl(id: string | number): Promise<{ download_url: string }> {
    return apiClient.get<{ download_url: string }>(`/documents/${id}/download-url`)
  },

  async processDocument(id: string | number, forceOcr = false): Promise<DocumentDetail> {
    const query = forceOcr ? "?force_ocr=true" : ""
    return apiClient.post<DocumentDetail>(`/documents/${id}/process${query}`)
  },
}
