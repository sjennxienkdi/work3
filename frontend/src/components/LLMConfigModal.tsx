import { useEffect, useState } from 'react'
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  PlugZap,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react'
import { testLlmConnection } from '../api'
import type { HealthStatus, LLMConfig, LLMTestResult } from '../types'

interface LLMConfigModalProps {
  open: boolean
  initialConfig: LLMConfig | null
  health: HealthStatus | null
  onClose: () => void
  onSave: (config: LLMConfig) => void
  onClear: () => void
}

const PROVIDER_PRESETS: Array<{
  name: string
  base_url: string
  model: string
}> = [
  { name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { name: 'OpenAI', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  {
    name: '通义千问',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus',
  },
  {
    name: '硅基流动',
    base_url: 'https://api.siliconflow.cn/v1',
    model: 'Qwen/Qwen2.5-72B-Instruct',
  },
  { name: '本地 Ollama', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b' },
]

export function LLMConfigModal({
  open,
  initialConfig,
  health,
  onClose,
  onSave,
  onClear,
}: LLMConfigModalProps) {
  const [apiKey, setApiKey] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [timeoutSec, setTimeoutSec] = useState(20)
  const [totalTimeoutSec, setTotalTimeoutSec] = useState(35)
  const [mockMode, setMockMode] = useState(false)
  const [showKey, setShowKey] = useState(false)

  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<LLMTestResult | null>(null)
  const [validationError, setValidationError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setApiKey(initialConfig?.api_key || '')
    setBaseUrl(
      initialConfig?.base_url || health?.llm_default_base_url || 'https://api.openai.com/v1',
    )
    setModel(initialConfig?.model || health?.llm_default_model || 'gpt-4o-mini')
    setTimeoutSec(initialConfig?.timeout ?? health?.llm_default_timeout ?? 20)
    setTotalTimeoutSec(
      initialConfig?.total_timeout ?? health?.llm_default_total_timeout ?? 35,
    )
    setMockMode(initialConfig?.mock_mode ?? false)
    setShowKey(false)
    setTestResult(null)
    setValidationError(null)
  }, [open, initialConfig, health])

  if (!open) return null

  const buildPayload = (): LLMConfig => ({
    api_key: apiKey.trim() || undefined,
    base_url: baseUrl.trim() || undefined,
    model: model.trim() || undefined,
    timeout: Number.isFinite(timeoutSec) ? Math.min(120, Math.max(1, timeoutSec)) : 20,
    total_timeout: Number.isFinite(totalTimeoutSec)
      ? Math.min(180, Math.max(1, totalTimeoutSec))
      : 35,
    mock_mode: mockMode,
  })

  const validateBeforeSubmit = (): string | null => {
    if (mockMode) return null
    const trimmedUrl = baseUrl.trim()
    if (!trimmedUrl.startsWith('http://') && !trimmedUrl.startsWith('https://')) {
      return 'Base URL 必须以 http:// 或 https:// 开头'
    }
    if (!model.trim()) {
      return '请填写模型名称（Model）'
    }
    if (!apiKey.trim() && !health?.llm_configured) {
      return '请填写 API Key，或开启上方“离线 Mock 演示模式”体验 AI 兜底'
    }
    return null
  }

  const handleTest = async () => {
    const err = validateBeforeSubmit()
    if (err) {
      setValidationError(err)
      setTestResult(null)
      return
    }
    setValidationError(null)
    setTesting(true)
    setTestResult(null)
    try {
      const res = await testLlmConnection(buildPayload())
      setTestResult(res)
    } catch (e) {
      setTestResult({
        ok: false,
        mode: 'live',
        model: model.trim(),
        message: e instanceof Error ? e.message : '连通性测试失败',
      })
    } finally {
      setTesting(false)
    }
  }

  const handleSave = () => {
    const err = validateBeforeSubmit()
    if (err) {
      setValidationError(err)
      return
    }
    setValidationError(null)
    onSave(buildPayload())
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <h3>LLM 语义兜底配置（OpenAI 协议兼容）</h3>
            <p>仅在关键词/正则未命中或条款模糊时调用大模型判断，并自动标注“AI判断，需人工复核”。</p>
          </div>
          <button type="button" className="icon-close" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <div className="llm-modal-body">
          <div className="llm-security-note">
            <ShieldCheck size={16} />
            <span>
              API Key 仅保存在当前浏览器本地 <code>localStorage</code>，审查时实时透传，绝不写入 SQLite 数据库或导出报告。
            </span>
          </div>

          <label className={`mock-switch-card${mockMode ? ' is-active' : ''}`}>
            <input
              type="checkbox"
              checked={mockMode}
              onChange={(e) => {
                setMockMode(e.target.checked)
                setValidationError(null)
                setTestResult(null)
              }}
            />
            <div>
              <div className="mock-switch-title">
                <Bot size={15} />
                启用离线 Mock 演示模式（无需 API Key）
              </div>
              <div className="mock-switch-desc">
                适合无外网或现场快速演示：当条款出现“另行协商/友好沟通/待定”等模糊表述时，自动模拟大模型返回风险判断与原文引用定位。
              </div>
            </div>
          </label>

          <div className={`llm-form-section${mockMode ? ' is-dimmed' : ''}`}>
            <div className="preset-row">
              <span className="preset-label">快捷预设：</span>
              {PROVIDER_PRESETS.map((p) => (
                <button
                  key={p.name}
                  type="button"
                  disabled={mockMode}
                  className="preset-chip"
                  onClick={() => {
                    setBaseUrl(p.base_url)
                    setModel(p.model)
                    setValidationError(null)
                    setTestResult(null)
                  }}
                >
                  {p.name}
                </button>
              ))}
            </div>

            <label className="field-label">
              API Base URL
              <input
                type="text"
                className="text-input"
                disabled={mockMode}
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.deepseek.com/v1"
              />
            </label>

            <label className="field-label">
              API Key
              <div className="password-input-wrap">
                <input
                  type={showKey ? 'text' : 'password'}
                  className="text-input"
                  disabled={mockMode}
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    health?.llm_configured && !health.llm_mock_mode
                      ? '留空则沿用服务端环境变量 LLM_API_KEY'
                      : 'sk-...'
                  }
                  autoComplete="off"
                />
                <button
                  type="button"
                  className="eye-btn"
                  disabled={mockMode}
                  onClick={() => setShowKey((s) => !s)}
                  title={showKey ? '隐藏 API Key' : '显示 API Key'}
                >
                  {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </label>

            <label className="field-label">
              模型名称（Model）
              <input
                type="text"
                className="text-input"
                disabled={mockMode}
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="deepseek-chat / gpt-4o-mini / qwen-plus"
              />
            </label>

            <div className="timeout-grid">
              <label className="field-label">
                单条请求超时（秒）
                <input
                  type="number"
                  min={1}
                  max={120}
                  className="text-input"
                  disabled={mockMode}
                  value={timeoutSec}
                  onChange={(e) => setTimeoutSec(Number(e.target.value))}
                />
              </label>
              <label className="field-label">
                整次审查总超时预算（秒）
                <input
                  type="number"
                  min={1}
                  max={180}
                  className="text-input"
                  disabled={mockMode}
                  value={totalTimeoutSec}
                  onChange={(e) => setTotalTimeoutSec(Number(e.target.value))}
                />
              </label>
            </div>
          </div>

          {validationError && (
            <div className="llm-feedback feedback-error">
              <AlertCircle size={15} />
              <span>{validationError}</span>
            </div>
          )}

          {testResult && (
            <div className={`llm-feedback ${testResult.ok ? 'feedback-ok' : 'feedback-error'}`}>
              {testResult.ok ? <CheckCircle2 size={15} /> : <AlertCircle size={15} />}
              <span>{testResult.message}</span>
            </div>
          )}
        </div>

        <div className="modal-foot modal-foot-between">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => {
              onClear()
              setTestResult(null)
              setValidationError(null)
            }}
          >
            <Trash2 size={14} />
            清空本地配置
          </button>

          <div className="modal-foot-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={testing}
              onClick={() => void handleTest()}
            >
              {testing ? <Loader2 size={14} className="icon-spin" /> : <PlugZap size={14} />}
              {testing ? '正在测试...' : '测试连通性'}
            </button>
            <button type="button" className="btn btn-primary" onClick={handleSave}>
              保存并启用
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
