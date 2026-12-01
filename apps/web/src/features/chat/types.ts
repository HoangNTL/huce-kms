export interface CitationMetadata {
  doc_number?: string
  issued_date?: string
  is_deprecated?: boolean
  cohorts?: string[]
  academic_years?: string[]
  years?: string[]
  chunk_type?: string
  [key: string]: unknown
}

export interface Citation {
  document_id: number | string
  title: string
  page_number: number
  page_start?: number | null
  page_end?: number | null
  chunk_index: number
  score: number
  context?: string | null
  metadata?: CitationMetadata
  snippet: string
  content?: string | null
}

export interface ChatMessage {
  id: string
  role: "user" | "assistant" | "system"
  content: string
  citations?: Citation[]
  created_at: string
  feedback?: "like" | "dislike"
  status?: "complete" | "stopped" | "error"
}

export interface Conversation {
  id: string
  title: string
  created_at: string
  updated_at: string
  messages?: ChatMessage[]
}

export interface SendMessagePayload {
  conversation_id?: string
  message: string
}
