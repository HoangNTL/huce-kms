/**
 * Hand-written TypeScript mirror of backend Pydantic schemas in:
 * `apps/backend/src/api/schemas/dashboard.py`
 */

export type ServiceHealthStatus = "healthy" | "degraded" | "down"

export interface ServiceStatus {
  name: string
  status: ServiceHealthStatus | string
  latency_ms?: number | null
  details?: string | null
  error_code?: string | null
  cooldown_until?: string | null
}

export interface DocumentStatusBreakdown {
  uploaded: number
  pending: number
  processing: number
  indexed: number
  failed: number
}

export interface CategoryDocumentCount {
  category_id: string | null
  category_name: string
  count: number
}

export interface ChatStats {
  total_conversations: number
  questions_today: number
  questions_last_7_days: number
}

export interface FeedbackStats {
  likes: number
  dislikes: number
  sample_size: number
  satisfaction_rate: number | null
}

export interface CrawlerStats {
  recent_sessions_7d: number
  in_progress_sessions: number
  failed_sessions: number
  interrupted_sessions: number
  review_queue_pending: number | null
}

export interface DailyQuestionCount {
  date: string
  count: number
}

export interface DashboardStats {
  total_documents: number
  total_chunks: number
  total_users: number
  active_users: number
  total_categories: number
  total_file_size_bytes?: number
  indexed_documents?: number
  services: ServiceStatus[]
  document_status_breakdown?: DocumentStatusBreakdown | null
  documents_by_category?: CategoryDocumentCount[] | null
  chat?: ChatStats | null
  feedback?: FeedbackStats | null
  crawler?: CrawlerStats | null
  questions_per_day_7d?: DailyQuestionCount[] | null
  errors?: string[]
}
