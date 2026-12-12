import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Crosshair,
  HelpCircle,
  MessageSquareText,
  MinusCircle,
  Save,
} from 'lucide-react'
import type { ManualDecision, ReviewItem, ReviewStatus } from '../types'
import { STATUS_LABEL } from '../types'
import { formatOffset } from '../utils/highlight'

interface RuleCardListProps {
  items: ReviewItem[]
  activeRuleId: string | null
  activeEvidenceId: string | null
  savingRuleId: string | null
  onSelectEvidence: (ruleId: string, evidenceId: string) => void
  onSelectRule: (ruleId: string) => void
  onDecide: (ruleId: string, status: ManualDecision, comment: string) => Promise<void>
}

const DECISION_OPTIONS: Array<{
  value: ManualDecision
  label: string
  className: string
}> = [
  { value: 'pass', label: '通过', className: 'decision-pass' },
  { value: 'risk', label: '风险', className: 'decision-risk' },
  { value: 'not_applicable', label: '不适用', className: 'decision-na' },
]

function StatusIcon({ status }: { status: ReviewStatus }) {
  switch (status) {
    case 'pass':
      return <CheckCircle2 size={15} />
    case 'risk':
      return <AlertTriangle size={15} />
    case 'manual_review':
      return <HelpCircle size={15} />
    case 'not_applicable':
      return <MinusCircle size={15} />
  }
}

export function RuleCardList({
  items,
  activeRuleId,
  activeEvidenceId,
  savingRuleId,
  onSelectEvidence,
  onSelectRule,
  onDecide,
}: RuleCardListProps) {
  const [draftComments, setDraftComments] = useState<Record<string, string>>({})

  useEffect(() => {
    const next: Record<string, string> = {}
    for (const item of items) {
      next[item.rule_id] = item.comment || ''
    }
    setDraftComments(next)
  }, [items])

  if (items.length === 0) {
    return (
      <div className="empty-filter-state">
        当前筛选条件下没有规则条目，可点击上方“全部规则”查看完整清单。
      </div>
    )
  }

  return (
    <div className="rule-list">
      {items.map((item, idx) => {
        const isSelected = activeRuleId === item.rule_id
        const isSaving = savingRuleId === item.rule_id
        const draftComment = draftComments[item.rule_id] ?? item.comment ?? ''
        const commentDirty = draftComment.trim() !== (item.comment || '').trim()
        const isOverridden = item.system_status !== item.current_status

        return (
          <div
            key={item.rule_id}
            className={`rule-card status-border-${item.current_status}${
              isSelected ? ' rule-card-active' : ''
            }`}
            onClick={() => onSelectRule(item.rule_id)}
          >
            <div className="rule-card-head">
              <div className="rule-title-wrap">
                <span className="rule-index">#{idx + 1}</span>
                <h3 className="rule-name">{item.rule_name}</h3>
                <span className="operator-tag">{item.operator}</span>
              </div>
              <span className={`status-badge badge-${item.current_status}`}>
                <StatusIcon status={item.current_status} />
                {STATUS_LABEL[item.current_status]}
              </span>
            </div>

            <div className="rule-meta-badges">
              {item.ai_assisted && (
                <span className="ai-badge">
                  <Bot size={13} />
                  {item.ai_badge || 'AI判断，需人工复核'}
                </span>
              )}
              {isOverridden && (
                <span className="override-badge">
                  机审：{STATUS_LABEL[item.system_status]} → 人工终判：{STATUS_LABEL[item.current_status]}
                </span>
              )}
              {item.updated_by && (
                <span className="reviewer-meta">
                  复核人：{item.updated_by}
                </span>
              )}
            </div>

            <p className="rule-reason">{item.reason}</p>

            {item.evidences.length > 0 ? (
              <div className="evidence-box">
                <div className="evidence-box-label">
                  命中原文证据（点击定位左栏原文）
                </div>
                {item.evidences.map((ev) => {
                  const evActive = activeEvidenceId === ev.evidence_id
                  return (
                    <button
                      key={ev.evidence_id}
                      type="button"
                      className={`evidence-item${evActive ? ' evidence-item-active' : ''}`}
                      onClick={(e) => {
                        e.stopPropagation()
                        onSelectEvidence(item.rule_id, ev.evidence_id)
                      }}
                    >
                      <div className="evidence-item-top">
                        <span className="evidence-hit-text">“{ev.text}”</span>
                        <span className="evidence-offset">
                          <Crosshair size={12} />
                          偏移 {formatOffset(ev)}
                        </span>
                      </div>
                      <div className="evidence-snippet">{ev.snippet}</div>
                    </button>
                  )
                })}
              </div>
            ) : (
              <div className="evidence-empty">无直接原文命中片段</div>
            )}

            <div className="manual-controls" onClick={(e) => e.stopPropagation()}>
              <div className="manual-row">
                <span className="manual-label">人工标注：</span>
                <div className="decision-group">
                  {DECISION_OPTIONS.map((opt) => {
                    const checked = item.current_status === opt.value
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        disabled={isSaving}
                        className={`decision-btn ${opt.className}${
                          checked ? ' is-selected' : ''
                        }`}
                        onClick={() => onDecide(item.rule_id, opt.value, draftComment)}
                      >
                        {opt.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="comment-row">
                <MessageSquareText size={14} className="comment-icon" />
                <input
                  type="text"
                  className="comment-input"
                  placeholder="可选：填写人工复核意见（将写入审计日志与审查报告）"
                  value={draftComment}
                  onChange={(e) =>
                    setDraftComments((prev) => ({
                      ...prev,
                      [item.rule_id]: e.target.value,
                    }))
                  }
                />
                {commentDirty && item.current_status !== 'manual_review' && (
                  <button
                    type="button"
                    className="save-comment-btn"
                    disabled={isSaving}
                    onClick={() =>
                      onDecide(
                        item.rule_id,
                        item.current_status as ManualDecision,
                        draftComment,
                      )
                    }
                  >
                    <Save size={13} />
                    保存备注
                  </button>
                )}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}
