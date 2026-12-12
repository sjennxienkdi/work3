import { ArrowRight, Clock, History, User } from 'lucide-react'
import type { AuditLogEntry, ReviewStatus } from '../types'
import { STATUS_LABEL } from '../types'

interface AuditLogPanelProps {
  logs: AuditLogEntry[]
}

function formatValue(field: string, value: string): string {
  if (field !== 'status') return value
  return STATUS_LABEL[value as ReviewStatus] || value
}

export function AuditLogPanel({ logs }: AuditLogPanelProps) {
  if (logs.length === 0) {
    return (
      <div className="audit-empty">
        <History size={28} />
        <p>尚无人工修改记录</p>
        <span>
          在左侧“逐条审查清单”中点击任意规则的“通过 / 风险 / 不适用”按钮后，系统将自动把操作人、时间、原值与新值写入 SQLite 审计表，并在导出报告中附带完整审计段。
        </span>
      </div>
    )
  }

  return (
    <div className="audit-list">
      {[...logs].reverse().map((log) => (
        <div key={log.id} className="audit-card">
          <div className="audit-card-head">
            <span className="audit-rule-name">{log.rule_name}</span>
            <span className="audit-time">
              <Clock size={12} />
              {log.operated_at.replace('T', ' ')}
            </span>
          </div>

          <div className="audit-change-row">
            <span className="audit-reviewer">
              <User size={13} />
              {log.reviewer}
            </span>
            <span className="audit-field-label">
              {log.field === 'status' ? '修改结论' : '修改备注'}：
            </span>
            <span className="audit-pill audit-old">
              {formatValue(log.field, log.old_value)}
            </span>
            <ArrowRight size={13} className="audit-arrow" />
            <span className="audit-pill audit-new">
              {formatValue(log.field, log.new_value)}
            </span>
          </div>

          {log.comment && <div className="audit-comment">备注：{log.comment}</div>}
        </div>
      ))}
    </div>
  )
}
