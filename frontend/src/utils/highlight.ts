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

/** 返回字符串的 Unicode 码点数量，与 Python len(str) 完全一致（emoji / 扩展汉字均计为 1）。 */
export function codePointLength(text: string): number {
  return Array.from(text).length
}

/**
 * 基于 Unicode 码点 + 边界点扫描线的无错位高亮切分算法。
 * 1) 使用 Array.from(content) 按 Unicode 码点切分，彻底解决含 emoji / 生僻扩展汉字时
 *    JavaScript UTF-16 码元索引与 Python Unicode 码点索引不一致导致的错位问题；
 * 2) 即使多条规则命中了重叠或嵌套的原文区间，拼接所有 segment.text 仍与原文 100% 一致。
 */
export function buildHighlightedSegments(content: string, items: ReviewItem[]): TextSegment[] {
  if (!content) return []

  const codePoints = Array.from(content)
  const totalLen = codePoints.length

  const flattened: FlattenedHighlight[] = []
  const boundarySet = new Set<number>([0, totalLen])

  for (const item of items) {
    for (const ev of item.evidences) {
      if (ev.start < 0 || ev.end <= ev.start || ev.end > totalLen) {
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
      text: codePoints.slice(start, end).join(''),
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
