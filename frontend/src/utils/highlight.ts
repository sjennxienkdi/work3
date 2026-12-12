import type { Evidence, ReviewItem, ReviewStatus } from '../types'

export interface FlattenedHighlight {
  evidenceId: string
  ruleId: string
  ruleName: string
  status: ReviewStatus
  aiAssisted: boolean
  start: number
  end: number
  text: string
}

export interface TextSegment {
  key: string
  start: number
  end: number
  text: string
  highlights: FlattenedHighlight[]
}

/**
 * 基于边界点扫描线的无错位高亮切分算法。
 * 即使多条规则命中了重叠或嵌套的原文区间，也保证：
 * 1) 所有片段拼接后与原文 100% 一致，不丢字不重字；
 * 2) 每个片段保留覆盖它的所有规则元数据，方便优先渲染当前聚焦证据。
 */
export function buildHighlightedSegments(content: string, items: ReviewItem[]): TextSegment[] {
  if (!content) return []

  const flattened: FlattenedHighlight[] = []
  const boundarySet = new Set<number>([0, content.length])

  for (const item of items) {
    for (const ev of item.evidences) {
      if (ev.start < 0 || ev.end <= ev.start || ev.end > content.length) {
        continue
      }
      flattened.push({
        evidenceId: ev.evidence_id,
        ruleId: item.rule_id,
        ruleName: item.rule_name,
        status: item.current_status,
        aiAssisted: item.ai_assisted,
        start: ev.start,
        end: ev.end,
        text: ev.text,
      })
      boundarySet.add(ev.start)
      boundarySet.add(ev.end)
    }
  }

  const boundaries = Array.from(boundarySet).sort((a, b) => a - b)
  const segments: TextSegment[] = []

  for (let i = 0; i < boundaries.length - 1; i++) {
    const start = boundaries[i]
    const end = boundaries[i + 1]
    if (end <= start) continue

    const covering = flattened.filter((h) => h.start <= start && h.end >= end)
    segments.push({
      key: `${start}-${end}`,
      start,
      end,
      text: content.slice(start, end),
      highlights: covering,
    })
  }

  return segments
}

export function pickDominantHighlight(
  highlights: FlattenedHighlight[],
  activeEvidenceId: string | null,
  activeRuleId: string | null,
): FlattenedHighlight | null {
  if (highlights.length === 0) return null

  if (activeEvidenceId) {
    const exact = highlights.find((h) => h.evidenceId === activeEvidenceId)
    if (exact) return exact
  }
  if (activeRuleId) {
    const sameRule = highlights.find((h) => h.ruleId === activeRuleId)
    if (sameRule) return sameRule
  }

  const priority: Record<ReviewStatus, number> = {
    risk: 4,
    manual_review: 3,
    pass: 2,
    not_applicable: 1,
  }
  return [...highlights].sort((a, b) => priority[b.status] - priority[a.status])[0]
}

export function formatOffset(ev: Pick<Evidence, 'start' | 'end'>): string {
  return `[${ev.start}, ${ev.end})`
}
