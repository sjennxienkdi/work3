import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent } from 'react'
import {
  Bot,
  Check,
  ClipboardEdit,
  Copy,
  Download,
  FileCode2,
  FileSpreadsheet,
  History,
  ListChecks,
  RefreshCw,
  Scale,
  Settings,
  ShieldAlert,
  Sparkles,
  Upload,
  UserCheck,
  X,
} from 'lucide-react'
import {
  exportReport,
  fetchHealth,
  fetchRules,
  fetchSampleDetail,
  submitFileReview,
  submitTextReview,
  updateReviewItem,
} from './api'
import { AuditLogPanel } from './components/AuditLogPanel'
import { ContractViewer } from './components/ContractViewer'
import { LLMConfigModal } from './components/LLMConfigModal'
import { RuleCardList } from './components/RuleCardList'
import type {
  HealthStatus,
  LLMConfig,
  ManualDecision,
  ReviewRecord,
  ReviewStatus,
  RuleDefinition,
} from './types'
import { STATUS_LABEL } from './types'

const LLM_STORAGE_KEY = 'contractlens_llm_config_v1'

function loadStoredLlmConfig(): LLMConfig | null {
  try {
    const raw = window.localStorage.getItem(LLM_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as LLMConfig
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

type StatusFilter = 'all' | ReviewStatus
type RightTab = 'rules' | 'audit'

interface ReportModalState {
  open: boolean
  format: 'markdown' | 'json'
  filename: string
  mimeType: string
  content: string
}

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null)
  const [rules, setRules] = useState<RuleDefinition[]>([])
  const [reviewer, setReviewer] = useState<string>('法务-张三')
  const [llmConfig, setLlmConfig] = useState<LLMConfig | null>(() => loadStoredLlmConfig())
  const [useLlm, setUseLlm] = useState<boolean>(() => {
    const saved = loadStoredLlmConfig()
    return Boolean(saved?.mock_mode || saved?.api_key)
  })
  const [llmModalOpen, setLlmModalOpen] = useState<boolean>(false)

  const [review, setReview] = useState<ReviewRecord | null>(null)
  const [loading, setLoading] = useState<boolean>(false)
  const [loadingLabel, setLoadingLabel] = useState<string>('')
  const [savingRuleId, setSavingRuleId] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [toastMsg, setToastMsg] = useState<string | null>(null)

  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [rightTab, setRightTab] = useState<RightTab>('rules')
  const [activeRuleId, setActiveRuleId] = useState<string | null>(null)
  const [activeEvidenceId, setActiveEvidenceId] = useState<string | null>(null)
  const [flashToken, setFlashToken] = useState<number>(0)
  const [dragOver, setDragOver] = useState<boolean>(false)

  const [rulesModalOpen, setRulesModalOpen] = useState<boolean>(false)
  const [pasteModalOpen, setPasteModalOpen] = useState<boolean>(false)
  const [pasteFilename, setPasteFilename] = useState<string>('手动粘贴合同.txt')
  const [pasteText, setPasteText] = useState<string>('')

  const [reportModal, setReportModal] = useState<ReportModalState>({
    open: false,
    format: 'markdown',
    filename: '',
    mimeType: 'text/markdown',
    content: '',
  })
  const [copiedReport, setCopiedReport] = useState<boolean>(false)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const showToast = useCallback((msg: string) => {
    setToastMsg(msg)
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current)
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToastMsg(null)
    }, 3200)
  }, [])

  const loadMeta = useCallback(async () => {
    try {
      const [h, r] = await Promise.all([fetchHealth(), fetchRules()])
      setHealth(h)
      setRules(r)
    } catch {
      // 后端尚未启动时保持优雅降级提示
    }
  }, [])

  useEffect(() => {
    void loadMeta()
  }, [loadMeta])

  const applyNewReview = useCallback((rec: ReviewRecord) => {
    setReview(rec)
    setStatusFilter('all')
    setRightTab('rules')
    const firstHighlightRule =
      rec.items.find((i) => i.current_status === 'risk' && i.evidences.length > 0) ||
      rec.items.find((i) => i.evidences.length > 0)
    if (firstHighlightRule && firstHighlightRule.evidences[0]) {
      setActiveRuleId(firstHighlightRule.rule_id)
      setActiveEvidenceId(firstHighlightRule.evidences[0].evidence_id)
    } else {
      setActiveRuleId(rec.items[0]?.rule_id ?? null)
      setActiveEvidenceId(null)
    }
  }, [])

  const handleFileReview = useCallback(
    async (file: File) => {
      setErrorMsg(null)
      setLoading(true)
      setLoadingLabel(`正在审查《${file.name}》...`)
      try {
        const rec = await submitFileReview(file, useLlm, llmConfig)
        applyNewReview(rec)
        void loadMeta()
        showToast(`审查完成：共检查 ${rec.summary.total} 条规则，发现 ${rec.summary.risk_count} 处风险`)
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : '合同审查失败')
      } finally {
        setLoading(false)
        setLoadingLabel('')
      }
    },
    [applyNewReview, llmConfig, loadMeta, showToast, useLlm],
  )

  const handleFileInputChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) {
      void handleFileReview(file)
    }
    e.target.value = ''
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragOver(false)
    const file = e.dataTransfer.files?.[0]
    if (file) {
      void handleFileReview(file)
    }
  }

  const handleLoadSample = async (sampleId: 'sample_pass' | 'sample_risk') => {
    setErrorMsg(null)
    setLoading(true)
    setLoadingLabel(sampleId === 'sample_pass' ? '正在载入合规样例并审查...' : '正在载入风险样例并审查...')
    try {
      const sample = await fetchSampleDetail(sampleId)
      const rec = await submitTextReview(sample.filename, sample.content, useLlm, llmConfig)
      applyNewReview(rec)
      void loadMeta()
      showToast(`已审查 ${sample.filename}（风险 ${rec.summary.risk_count} / 通过 ${rec.summary.pass_count}）`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载样例失败，请确认后端服务已启动')
    } finally {
      setLoading(false)
      setLoadingLabel('')
    }
  }

  const handleSubmitPaste = async () => {
    if (!pasteText.trim()) {
      setErrorMsg('请先粘贴合同文本内容')
      return
    }
    setPasteModalOpen(false)
    setErrorMsg(null)
    setLoading(true)
    setLoadingLabel('正在执行合同规则审查...')
    try {
      const rec = await submitTextReview(
        pasteFilename.trim() || '粘贴合同.txt',
        pasteText,
        useLlm,
        llmConfig,
      )
      applyNewReview(rec)
      void loadMeta()
      showToast(`审查完成：共检查 ${rec.summary.total} 条规则`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '审查失败')
    } finally {
      setLoading(false)
      setLoadingLabel('')
    }
  }

  const handleRerunCurrent = async () => {
    if (!review) return
    setErrorMsg(null)
    setLoading(true)
    setLoadingLabel('正在按最新规则与配置重新审查...')
    try {
      const rec = await submitTextReview(review.filename, review.content, useLlm, llmConfig)
      applyNewReview(rec)
      void loadMeta()
      showToast(`已按最新规则清单（${rec.summary.total} 条）重新审查`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '重新审查失败')
    } finally {
      setLoading(false)
      setLoadingLabel('')
    }
  }

  const isMockActive = Boolean(
    llmConfig?.mock_mode || (!llmConfig && health?.llm_mock_mode),
  )
  const isLlmReady = Boolean(
    llmConfig?.mock_mode || llmConfig?.api_key || health?.llm_configured,
  )

  const handleSaveLlmConfig = (next: LLMConfig) => {
    setLlmConfig(next)
    setUseLlm(true)
    setLlmModalOpen(false)
    try {
      window.localStorage.setItem(LLM_STORAGE_KEY, JSON.stringify(next))
    } catch {
      // ignore storage quota errors
    }
    const modeDesc = next.mock_mode
      ? '离线 Mock 演示模式'
      : `${next.model || '自定义模型'}`
    showToast(`LLM 配置已保存并启用（${modeDesc}），载入合同或点击“按当前规则重审”即可生效`)
  }

  const handleClearLlmConfig = () => {
    setLlmConfig(null)
    setLlmModalOpen(false)
    try {
      window.localStorage.removeItem(LLM_STORAGE_KEY)
    } catch {
      // ignore
    }
    if (!health?.llm_configured) {
      setUseLlm(false)
    }
    showToast('已清空浏览器本地 LLM 配置，恢复沿用服务端默认配置')
  }

  const handleDecide = async (
    ruleId: string,
    status: ManualDecision,
    comment: string,
  ) => {
    if (!review) return
    const cleanReviewer = reviewer.trim() || '匿名法务'
    setSavingRuleId(ruleId)
    setErrorMsg(null)
    try {
      const res = await updateReviewItem(review.review_id, ruleId, {
        status,
        reviewer: cleanReviewer,
        comment,
      })
      setReview((prev) => {
        if (!prev) return prev
        return {
          ...prev,
          summary: res.summary,
          items: prev.items.map((item) =>
            item.rule_id === ruleId ? res.item : item,
          ),
          audit_logs: res.audit_log
            ? [...prev.audit_logs, res.audit_log]
            : prev.audit_logs,
        }
      })
      showToast(
        `已由「${cleanReviewer}」标注为「${STATUS_LABEL[status]}」并写入审计日志`,
      )
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存人工标注失败')
    } finally {
      setSavingRuleId(null)
    }
  }

  const handleSelectEvidence = (ruleId: string, evidenceId: string) => {
    setActiveRuleId(ruleId)
    setActiveEvidenceId(evidenceId)
    setFlashToken((t) => t + 1)
  }

  const handleSelectRule = (ruleId: string) => {
    setActiveRuleId(ruleId)
    const target = review?.items.find((i) => i.rule_id === ruleId)
    if (target && target.evidences.length > 0) {
      setActiveEvidenceId(target.evidences[0].evidence_id)
      setFlashToken((t) => t + 1)
    } else {
      setActiveEvidenceId(null)
    }
  }

  const handleOpenReport = async (format: 'markdown' | 'json') => {
    if (!review) return
    setErrorMsg(null)
    try {
      const data = await exportReport(review.review_id, format)
      setCopiedReport(false)
      setReportModal({
        open: true,
        format,
        filename: data.filename,
        mimeType: data.mimeType,
        content: data.content,
      })
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '导出报告失败')
    }
  }

  const triggerDownload = (content: string, filename: string, mimeType: string) => {
    const blob = new Blob([content], { type: mimeType })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    showToast(`已下载报告：${filename}`)
  }

  const handleCopyReport = async () => {
    try {
      await navigator.clipboard.writeText(reportModal.content)
      setCopiedReport(true)
      setTimeout(() => setCopiedReport(false), 2000)
    } catch {
      showToast('复制失败，请直接点击下载按钮')
    }
  }

  const filteredItems = useMemo(() => {
    if (!review) return []
    if (statusFilter === 'all') return review.items
    return review.items.filter((i) => i.current_status === statusFilter)
  }, [review, statusFilter])

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-logo">
            <Scale size={20} />
          </div>
          <div>
            <h1 className="brand-title">ContractLens · 合同初审工作台</h1>
            <p className="brand-sub">YAML 配置驱动规则引擎 · 精确偏移定位 · SQLite 审计追踪</p>
          </div>
        </div>

        <div className="topbar-controls">
          <label className="reviewer-box" title="每次人工修改结论都会将该审核人写入审计日志">
            <UserCheck size={15} />
            <span>审核人</span>
            <input
              type="text"
              value={reviewer}
              onChange={(e) => setReviewer(e.target.value)}
              placeholder="输入审核人姓名"
            />
          </label>

          <div className="llm-control-group">
            <label
              className={`llm-toggle${useLlm ? ' is-on' : ''}`}
              title={
                isMockActive
                  ? '离线 Mock 演示模式已就绪：规则未命中时触发 AI 语义兜底'
                  : isLlmReady
                    ? `LLM 已就绪（${llmConfig?.model || health?.llm_default_model || '默认模型'}）：规则未命中时调用大模型`
                    : '尚未配置 LLM，勾选或点击右侧“配置”填写 API Key / 开启 Mock 演示'
              }
            >
              <input
                type="checkbox"
                checked={useLlm}
                onChange={(e) => {
                  const checked = e.target.checked
                  setUseLlm(checked)
                  if (checked && !isLlmReady) {
                    setLlmModalOpen(true)
                  }
                }}
              />
              <Bot size={15} />
              <span>LLM 兜底</span>
              <span
                className={`llm-dot ${
                  isMockActive ? 'dot-mock' : isLlmReady ? 'dot-ready' : 'dot-off'
                }`}
              />
            </label>
            <button
              type="button"
              className={`llm-config-btn${llmConfig ? ' has-local' : ''}`}
              title="在浏览器中配置 LLM API Key、Base URL、模型或离线 Mock 演示模式"
              onClick={() => setLlmModalOpen(true)}
            >
              <Settings size={14} />
              <span>
                {llmConfig?.mock_mode
                  ? 'Mock'
                  : llmConfig?.model
                    ? llmConfig.model
                    : '配置'}
              </span>
            </button>
          </div>

          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => {
              void loadMeta()
              setRulesModalOpen(true)
            }}
          >
            <ListChecks size={15} />
            规则清单 ({rules.length || health?.rules_count || 0})
          </button>

          <div className="export-group">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!review}
              onClick={() => void handleOpenReport('markdown')}
            >
              <Download size={15} />
              导出 Markdown
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!review}
              onClick={() => void handleOpenReport('json')}
            >
              <FileCode2 size={15} />
              导出 JSON
            </button>
          </div>
        </div>
      </header>

      <div
        className={`action-bar${dragOver ? ' is-dragover' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragOver(true)
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleDrop}
      >
        <div className="upload-actions">
          <input
            ref={fileInputRef}
            type="file"
            accept=".txt,.md,.docx"
            hidden
            onChange={handleFileInputChange}
          />
          <button
            type="button"
            className="btn btn-upload"
            disabled={loading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={15} />
            上传合同文件（.txt / .md / .docx）
          </button>

          <button
            type="button"
            className="btn btn-sample-pass"
            disabled={loading}
            onClick={() => void handleLoadSample('sample_pass')}
          >
            <Sparkles size={15} />
            载入样例 1：合规合同（全通过）
          </button>

          <button
            type="button"
            className="btn btn-sample-risk"
            disabled={loading}
            onClick={() => void handleLoadSample('sample_risk')}
          >
            <ShieldAlert size={15} />
            载入样例 2：风险合同（2处风险）
          </button>

          <button
            type="button"
            className="btn btn-ghost"
            disabled={loading}
            onClick={() => setPasteModalOpen(true)}
          >
            <ClipboardEdit size={15} />
            粘贴文本
          </button>
        </div>

        <div className="action-bar-right">
          {review && (
            <button
              type="button"
              className="btn btn-ghost"
              disabled={loading}
              title="修改 rules.yaml 或切换 LLM 兜底开关后，可一键重跑当前合同"
              onClick={() => void handleRerunCurrent()}
            >
              <RefreshCw size={14} />
              按当前规则重审
            </button>
          )}
          <span className="drag-hint">支持直接拖拽合同文件到此处</span>
        </div>
      </div>

      {errorMsg && (
        <div className="alert-banner alert-error">
          <span>{errorMsg}</span>
          <button type="button" onClick={() => setErrorMsg(null)}>
            <X size={15} />
          </button>
        </div>
      )}

      {toastMsg && (
        <div className="toast-banner">
          <Check size={15} />
          <span>{toastMsg}</span>
        </div>
      )}

      <main className="workspace">
        {loading ? (
          <div className="empty-workspace">
            <div className="spinner" />
            <h2>{loadingLabel || '正在执行合同规则引擎检查...'}</h2>
            <p>正在解析条款、计算精确字符偏移量并持久化审查记录</p>
          </div>
        ) : !review ? (
          <div className="empty-workspace">
            <div className="empty-hero-icon">
              <FileSpreadsheet size={38} />
            </div>
            <h2>上传一份合同，3 秒完成逐条合规初审</h2>
            <p className="empty-desc">
              系统将对照 <code>backend/config/rules.yaml</code> 中的规则清单逐条匹配关键词与正则阈值，
              精确高亮原文证据偏移位置，并全程记录人工复核的审计轨迹。
            </p>
            <div className="empty-cta-row">
              <button
                type="button"
                className="btn btn-sample-risk btn-lg"
                onClick={() => void handleLoadSample('sample_risk')}
              >
                <ShieldAlert size={17} />
                体验样例 2：风险合同（含 2 处风险）
              </button>
              <button
                type="button"
                className="btn btn-sample-pass btn-lg"
                onClick={() => void handleLoadSample('sample_pass')}
              >
                <Sparkles size={17} />
                体验样例 1：合规合同（全通过）
              </button>
              <button
                type="button"
                className="btn btn-upload btn-lg"
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload size={17} />
                上传本地合同文件
              </button>
            </div>
          </div>
        ) : (
          <div className="split-layout">
            <ContractViewer
              filename={review.filename}
              reviewId={review.review_id}
              content={review.content}
              items={review.items}
              activeEvidenceId={activeEvidenceId}
              activeRuleId={activeRuleId}
              flashToken={flashToken}
              onSelectHighlight={(ruleId, evId) => {
                setRightTab('rules')
                setStatusFilter('all')
                handleSelectEvidence(ruleId, evId)
              }}
            />

            <section className="panel review-panel">
              <div className="summary-grid">
                <button
                  type="button"
                  className={`stat-card stat-all${statusFilter === 'all' ? ' is-active' : ''}`}
                  onClick={() => {
                    setRightTab('rules')
                    setStatusFilter('all')
                  }}
                >
                  <span className="stat-num">{review.summary.total}</span>
                  <span className="stat-label">全部规则</span>
                </button>
                <button
                  type="button"
                  className={`stat-card stat-risk${statusFilter === 'risk' ? ' is-active' : ''}`}
                  onClick={() => {
                    setRightTab('rules')
                    setStatusFilter('risk')
                  }}
                >
                  <span className="stat-num">{review.summary.risk_count}</span>
                  <span className="stat-label">风险</span>
                </button>
                <button
                  type="button"
                  className={`stat-card stat-manual${
                    statusFilter === 'manual_review' ? ' is-active' : ''
                  }`}
                  onClick={() => {
                    setRightTab('rules')
                    setStatusFilter('manual_review')
                  }}
                >
                  <span className="stat-num">{review.summary.manual_review_count}</span>
                  <span className="stat-label">需人工确认</span>
                </button>
                <button
                  type="button"
                  className={`stat-card stat-pass${statusFilter === 'pass' ? ' is-active' : ''}`}
                  onClick={() => {
                    setRightTab('rules')
                    setStatusFilter('pass')
                  }}
                >
                  <span className="stat-num">{review.summary.pass_count}</span>
                  <span className="stat-label">通过</span>
                </button>
                <button
                  type="button"
                  className={`stat-card stat-na${
                    statusFilter === 'not_applicable' ? ' is-active' : ''
                  }`}
                  onClick={() => {
                    setRightTab('rules')
                    setStatusFilter('not_applicable')
                  }}
                >
                  <span className="stat-num">{review.summary.not_applicable_count}</span>
                  <span className="stat-label">不适用</span>
                </button>
              </div>

              <div className="right-tabs">
                <button
                  type="button"
                  className={`tab-btn${rightTab === 'rules' ? ' is-active' : ''}`}
                  onClick={() => setRightTab('rules')}
                >
                  <ListChecks size={15} />
                  逐条审查清单 ({filteredItems.length})
                </button>
                <button
                  type="button"
                  className={`tab-btn${rightTab === 'audit' ? ' is-active' : ''}`}
                  onClick={() => setRightTab('audit')}
                >
                  <History size={15} />
                  人工审计日志 ({review.audit_logs.length})
                </button>
              </div>

              <div className="right-scroll">
                {rightTab === 'rules' ? (
                  <RuleCardList
                    items={filteredItems}
                    activeRuleId={activeRuleId}
                    activeEvidenceId={activeEvidenceId}
                    savingRuleId={savingRuleId}
                    onSelectEvidence={handleSelectEvidence}
                    onSelectRule={handleSelectRule}
                    onDecide={handleDecide}
                  />
                ) : (
                  <AuditLogPanel logs={review.audit_logs} />
                )}
              </div>
            </section>
          </div>
        )}
      </main>

      {reportModal.open && (
        <div className="modal-backdrop" onClick={() => setReportModal((p) => ({ ...p, open: false }))}>
          <div className="modal-card modal-wide" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <div>
                <h3>审查报告预览（{reportModal.format.toUpperCase()}）</h3>
                <p>已包含审查概况、逐条证据偏移及完整人工复核审计记录</p>
              </div>
              <button
                type="button"
                className="icon-close"
                onClick={() => setReportModal((p) => ({ ...p, open: false }))}
              >
                <X size={18} />
              </button>
            </div>
            <pre className="report-preview">{reportModal.content}</pre>
            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => void handleCopyReport()}>
                {copiedReport ? <Check size={15} /> : <Copy size={15} />}
                {copiedReport ? '已复制到剪贴板' : '复制内容'}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() =>
                  triggerDownload(
                    reportModal.content,
                    reportModal.filename,
                    reportModal.mimeType,
                  )
                }
              >
                <Download size={15} />
                下载 {reportModal.filename}
              </button>
            </div>
          </div>
        </div>
      )}

      {rulesModalOpen && (
        <div className="modal-backdrop" onClick={() => setRulesModalOpen(false)}>
          <div className="modal-card modal-wide" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <div>
                <h3>当前生效的审查规则清单（YAML 配置驱动 · 支持热加载）</h3>
                <p>
                  修改 <code>backend/config/rules.yaml</code> 新增规则后无需改代码或重启后端，点击刷新即可生效。
                </p>
              </div>
              <button
                type="button"
                className="icon-close"
                onClick={() => setRulesModalOpen(false)}
              >
                <X size={18} />
              </button>
            </div>
            <div className="rules-modal-body">
              {rules.map((r, i) => (
                <div key={r.id} className="rule-config-item">
                  <div className="rule-config-head">
                    <strong>
                      {i + 1}. {r.name}
                    </strong>
                    <div className="rule-config-tags">
                      <span className="operator-tag">{r.operator}</span>
                      {r.threshold && (
                        <span className="threshold-tag">
                          阈值 {r.threshold.op} {r.threshold.value}
                        </span>
                      )}
                      {r.llm_fallback && <span className="ai-mini-tag">支持 LLM 兜底</span>}
                    </div>
                  </div>
                  <p>{r.description}</p>
                  <div className="rule-config-meta">
                    ID: <code>{r.id}</code> · 命中→{STATUS_LABEL[r.on_match]} · 未命中→
                    {STATUS_LABEL[r.on_not_match]}
                    {r.on_absent ? ` · 未提及→${STATUS_LABEL[r.on_absent]}` : ''}
                  </div>
                </div>
              ))}
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  void loadMeta()
                  showToast('已从 rules.yaml 重新加载规则清单')
                }}
              >
                <RefreshCw size={15} />
                刷新规则配置
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setRulesModalOpen(false)}
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      {pasteModalOpen && (
        <div className="modal-backdrop" onClick={() => setPasteModalOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <div>
                <h3>直接粘贴合同文本进行初审</h3>
                <p>适用于快速测试自定义合同段落或验证新增 YAML 规则</p>
              </div>
              <button
                type="button"
                className="icon-close"
                onClick={() => setPasteModalOpen(false)}
              >
                <X size={18} />
              </button>
            </div>
            <div className="paste-body">
              <label className="field-label">
                合同名称
                <input
                  type="text"
                  className="text-input"
                  value={pasteFilename}
                  onChange={(e) => setPasteFilename(e.target.value)}
                />
              </label>
              <label className="field-label">
                合同正文
                <textarea
                  className="text-area"
                  rows={11}
                  placeholder="在此粘贴合同全文或关键条款..."
                  value={pasteText}
                  onChange={(e) => setPasteText(e.target.value)}
                />
              </label>
            </div>
            <div className="modal-foot">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setPasteModalOpen(false)}
              >
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleSubmitPaste()}
              >
                开始审查
              </button>
            </div>
          </div>
        </div>
      )}
      <LLMConfigModal
        open={llmModalOpen}
        initialConfig={llmConfig}
        health={health}
        onClose={() => setLlmModalOpen(false)}
        onSave={handleSaveLlmConfig}
        onClear={handleClearLlmConfig}
      />
    </div>
  )
}
