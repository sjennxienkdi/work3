import type {
  AuditLogEntry,
  HealthStatus,
  LLMConfig,
  LLMTestResult,
  ManualDecision,
  ReviewItem,
  ReviewRecord,
  ReviewSummary,
  RuleDefinition,
  SampleMeta,
} from './types'

const API_BASE = import.meta.env.VITE_API_BASE || '/api'

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `请求失败 (${res.status})`
    try {
      const err = await res.json()
      if (err?.detail) {
        message = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail)
      }
    } catch {
      // ignore parse error
    }
    throw new Error(message)
  }
  return (await res.json()) as T
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE}/health`)
  return handleResponse<HealthStatus>(res)
}

export async function fetchRules(): Promise<RuleDefinition[]> {
  const res = await fetch(`${API_BASE}/rules`)
  return handleResponse<RuleDefinition[]>(res)
}

export async function fetchSamples(): Promise<SampleMeta[]> {
  const res = await fetch(`${API_BASE}/samples`)
  return handleResponse<SampleMeta[]>(res)
}

export async function fetchSampleDetail(sampleId: string): Promise<SampleMeta & { content: string }> {
  const res = await fetch(`${API_BASE}/samples/${encodeURIComponent(sampleId)}`)
  return handleResponse<SampleMeta & { content: string }>(res)
}

export async function testLlmConnection(llmConfig: LLMConfig): Promise<LLMTestResult> {
  const res = await fetch(`${API_BASE}/llm/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(llmConfig),
  })
  return handleResponse<LLMTestResult>(res)
}

export async function submitFileReview(
  file: File,
  useLlm: boolean,
  llmConfig?: LLMConfig | null,
): Promise<ReviewRecord> {
  const form = new FormData()
  form.append('file', file)
  form.append('use_llm', String(useLlm))
  if (useLlm && llmConfig) {
    form.append('llm_config', JSON.stringify(llmConfig))
  }

  const res = await fetch(`${API_BASE}/review`, {
    method: 'POST',
    body: form,
  })
  return handleResponse<ReviewRecord>(res)
}

export async function submitTextReview(
  filename: string,
  content: string,
  useLlm: boolean,
  llmConfig?: LLMConfig | null,
): Promise<ReviewRecord> {
  const payload: Record<string, unknown> = {
    filename,
    content,
    use_llm: useLlm,
  }
  if (useLlm && llmConfig) {
    payload.llm_config = llmConfig
  }

  const res = await fetch(`${API_BASE}/review`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<ReviewRecord>(res)
}

export async function updateReviewItem(
  reviewId: string,
  ruleId: string,
  payload: {
    status: ManualDecision
    reviewer: string
    comment: string
  },
): Promise<{
  item: ReviewItem
  audit_log: AuditLogEntry | null
  summary: ReviewSummary
}> {
  const res = await fetch(
    `${API_BASE}/reviews/${encodeURIComponent(reviewId)}/items/${encodeURIComponent(ruleId)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return handleResponse(res)
}

export async function exportReport(
  reviewId: string,
  format: 'markdown' | 'json',
): Promise<{ content: string; filename: string; mimeType: string }> {
  const res = await fetch(`${API_BASE}/report`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ review_id: reviewId, format }),
  })
  if (!res.ok) {
    throw new Error(`导出报告失败 (${res.status})`)
  }
  const ext = format === 'markdown' ? 'md' : 'json'
  const mimeType = format === 'markdown' ? 'text/markdown;charset=utf-8' : 'application/json;charset=utf-8'
  const content = format === 'json' ? JSON.stringify(await res.json(), null, 2) : await res.text()
  return {
    content,
    filename: `contract_review_${reviewId}.${ext}`,
    mimeType,
  }
}
