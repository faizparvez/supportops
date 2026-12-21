/** Document calls. Mirrors backend/src/supportops/api/documents.py. */

import { apiGet, apiPost } from './client'

export type DocumentStatus = 'queued' | 'processing' | 'indexed' | 'failed'

export interface DocumentSummary {
  id: string
  title: string
  source_type: 'md' | 'pdf'
  size_bytes: number
  status: DocumentStatus
  error: string | null
  chunk_count: number
  created_at: string
  updated_at: string
}

export interface UploadResult {
  id: string
  title: string
  status: DocumentStatus
}

export const fetchDocuments = () => apiGet<DocumentSummary[]>('/documents')

export function uploadDocument(file: File): Promise<UploadResult> {
  const form = new FormData()
  form.append('file', file)
  return apiPost<UploadResult>('/documents', { form })
}
