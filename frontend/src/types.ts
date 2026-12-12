export type ReviewStatus = 'pass' | 'risk' | 'manual_review' | 'not_applicable'

export type ManualDecision = 'pass' | 'risk' | 'not_applicable'

export interface Evidence {
  evidence_id: string
  start: number
  end: number
  utf16_start?: number | null
  utf16_end?: number | null
  text: string
  snippet: string
  matched_by: string
  numeric_value?: number | null
}

export interface ReviewItem {
  rule_id: string
  rule_name: string
  rule_description: string
  operator: string
  system_status: ReviewStatus
  current_status: ReviewStatus
  reason: string
  evidences: Evidence[]
  ai_assisted: boolean
  ai_badge?: string | null
  comment: string
  updated_by?: string | null
  updated_at?: string | null
}

export interface AuditLogEntry {
  id: number
  review_id: string
  rule_id: string
  rule_name: string
  reviewer: string
  operated_at: string
  field: string
  old_value: string
  new_value: string
  comment: string
}

export interface ReviewSummary {
  total: number
  pass_count: number
  risk_count: number
  manual_review_count: number
  not_applicable_count: number
}

export interface ReviewRecord {
  review_id: string
  filename: string
  content: string
  created_at: string
  use_llm: boolean
  summary: ReviewSummary
  items: ReviewItem[]
  audit_logs: AuditLogEntry[]
}

export interface RuleDefinition {
  id: string
  name: string
  description: string
  operator: 'keyword' | 'regex'
  keywords: string[]
  match_mode: 'any' | 'all'
  pattern?: string | null
  patterns: string[]
  threshold?: {
    group?: number
    op: string
    value: number
  } | null
  on_match: ReviewStatus
  on_not_match: ReviewStatus
  on_absent?: ReviewStatus | null
  llm_fallback: boolean
}

export interface SampleMeta {
  id: string
  filename: string
  title: string
  description: string
  available: boolean
  content?: string
}

export interface HealthStatus {
  status: string
  rules_count: number
  llm_configured: boolean
  llm_mock_mode: boolean
  llm_default_base_url?: string
  llm_default_model?: string
  llm_default_timeout?: number
  llm_default_total_timeout?: number
}

export interface LLMConfig {
  api_key?: string
  base_url?: string
  model?: string
  timeout?: number
  total_timeout?: number
  mock_mode?: boolean
}

export interface LLMTestResult {
  ok: boolean
  mode: 'live' | 'mock' | 'unconfigured'
  model: string
  latency_ms?: number | null
  message: string
}

export const STATUS_LABEL: Record<ReviewStatus, string> = {
  pass: '通过',
  risk: '风险',
  manual_review: '需人工确认',
  not_applicable: '不适用',
}
