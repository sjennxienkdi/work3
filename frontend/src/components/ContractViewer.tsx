import { useEffect, useMemo, useRef } from 'react'
import { FileText, LocateFixed } from 'lucide-react'
import type { ReviewItem } from '../types'
import { STATUS_LABEL } from '../types'
import {
  buildHighlightedSegments,
  codePointLength,
  formatOffset,
  pickDominantHighlight,
} from '../utils/highlight'

interface ContractViewerProps {
  filename: string
  reviewId: string
  content: string
  items: ReviewItem[]
  activeEvidenceId: string | null
  activeRuleId: string | null
  flashToken: number
  onSelectHighlight: (ruleId: string, evidenceId: string) => void
}

export function ContractViewer({
  filename,
  reviewId,
  content,
  items,
  activeEvidenceId,
  activeRuleId,
  flashToken,
  onSelectHighlight,
}: ContractViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const anchorRefs = useRef<Map<string, HTMLElement>>(new Map())

  const segments = useMemo(
    () => buildHighlightedSegments(content, items),
    [content, items],
  )

  useEffect(() => {
    if (!activeEvidenceId) return
    const target = anchorRefs.current.get(activeEvidenceId)
    if (!target) return

    target.scrollIntoView({ behavior: 'smooth', block: 'center' })
    target.classList.remove('mark-flash')
    // 强制重排以重新触发脉动动画
    void target.offsetWidth
    target.classList.add('mark-flash')
  }, [activeEvidenceId, flashToken])

  anchorRefs.current.clear()
  const registeredAnchors = new Set<string>()

  const totalEvidences = items.reduce((sum, item) => sum + item.evidences.length, 0)
  const charCount = useMemo(() => codePointLength(content), [content])

  return (
    <section className="panel viewer-panel">
      <div className="panel-header">
        <div className="panel-title-group">
          <FileText size={18} className="icon-accent" />
          <div>
            <h2 className="panel-title">{filename}</h2>
            <p className="panel-subtitle">
              审查编号 <code>{reviewId}</code> · 正文 {charCount} 字 · 原文证据 {totalEvidences} 处
            </p>
          </div>
        </div>
        <div className="legend-row">
          <span className="legend-chip legend-risk">风险高亮</span>
          <span className="legend-chip legend-pass">通过高亮</span>
          <span className="legend-chip legend-manual">人工/AI复核</span>
        </div>
      </div>

      <div className="viewer-tip">
        <LocateFixed size={14} />
        <span>点击右侧任意原文证据，此处将按精确字符偏移平滑滚动定位；点击高亮片段也可反向定位规则。</span>
      </div>

      <div className="contract-scroll" ref={containerRef}>
        <article className="contract-paper">
          {segments.map((seg) => {
            if (seg.highlights.length === 0) {
              return <span key={seg.key}>{seg.text}</span>
            }

            const dominant = pickDominantHighlight(
              seg.highlights,
              activeEvidenceId,
              activeRuleId,
            )!
            const isActive =
              (activeEvidenceId !== null &&
                seg.highlights.some((h) => h.evidenceId === activeEvidenceId)) ||
              (activeEvidenceId === null &&
                activeRuleId !== null &&
                seg.highlights.some((h) => h.ruleId === activeRuleId))

            const newAnchors = seg.highlights
              .map((h) => h.evidenceId)
              .filter((id) => !registeredAnchors.has(id))
            newAnchors.forEach((id) => registeredAnchors.add(id))

            const tooltip = seg.highlights
              .map(
                (h) =>
                  `${h.ruleName}（${STATUS_LABEL[h.status]}） ${formatOffset(h)}${
                    h.aiAssisted ? ' [AI判断，需人工复核]' : ''
                  }`,
              )
              .join(' | ')

            return (
              <mark
                key={seg.key}
                ref={(el) => {
                  if (!el) return
                  newAnchors.forEach((id) => anchorRefs.current.set(id, el))
                }}
                className={`evidence-mark mark-${dominant.status}${
                  dominant.aiAssisted ? ' mark-ai' : ''
                }${isActive ? ' mark-active' : ''}`}
                title={tooltip}
                onClick={() => onSelectHighlight(dominant.ruleId, dominant.evidenceId)}
              >
                {seg.text}
              </mark>
            )
          })}
        </article>
      </div>
    </section>
  )
}
