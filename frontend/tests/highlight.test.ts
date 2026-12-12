import assert from 'node:assert/strict'
import test from 'node:test'
import { buildHighlightedSegments, codePointLength } from '../src/utils/highlight.ts'

test('含 emoji 和生僻扩展汉字时，前端按 Unicode 码点切片与后端偏移完全一致', () => {
  // 模拟 Python 返回的原文与 Unicode 码点偏移：
  // 索引 0: '😀', 1: '📌', 2: '合', 3: '同', 4: '𠮷', 5: '：'
  // 索引 6..20: '违约金比例为合同总金额的45%'
  const content = '😀📌合同𠮷：违约金比例为合同总金额的45%，且甲方有权随时单方终止本合同。'
  const hit1 = '违约金比例为合同总金额的45%'
  const hit2 = '随时单方终止'

  const chars = Array.from(content)
  const start1 = chars.join('').indexOf(hit1)
  // 用码点数组计算真实 Python 风格码点偏移
  const cpStart1 = Array.from(content.slice(0, start1)).length
  const cpEnd1 = cpStart1 + Array.from(hit1).length

  const rawStart2 = content.indexOf(hit2)
  const cpStart2 = Array.from(content.slice(0, rawStart2)).length
  const cpEnd2 = cpStart2 + Array.from(hit2).length

  // 确认测试本身确实处于 UTF-16 与码点偏移不一致的场景（前有 3 个非 BMP 字符：😀📌𠮷）
  assert.equal(start1, cpStart1 + 3)
  assert.equal(codePointLength(content), chars.length)

  const items = [
    {
      rule_id: 'rule_penalty_rate',
      rule_name: '违约金比例是否超过30%',
      rule_description: '',
      operator: 'regex',
      system_status: 'risk',
      current_status: 'risk',
      reason: '',
      ai_assisted: false,
      comment: '',
      evidences: [
        {
          evidence_id: 'rule_penalty_rate_ev_1',
          start: cpStart1,
          end: cpEnd1,
          utf16_start: start1,
          utf16_end: start1 + hit1.length,
          text: hit1,
          snippet: '',
          matched_by: 'regex',
        },
      ],
    },
    {
      rule_id: 'rule_unilateral_termination',
      rule_name: '是否存在霸王单方解约条款',
      rule_description: '',
      operator: 'keyword',
      system_status: 'risk',
      current_status: 'risk',
      reason: '',
      ai_assisted: false,
      comment: '',
      evidences: [
        {
          evidence_id: 'rule_unilateral_termination_ev_1',
          start: cpStart2,
          end: cpEnd2,
          utf16_start: rawStart2,
          utf16_end: rawStart2 + hit2.length,
          text: hit2,
          snippet: '',
          matched_by: 'keyword',
        },
      ],
    },
  ]

  const segments = buildHighlightedSegments(content, items as never)

  // 1. 所有片段拼回必须与原文一字不差（不丢字、不重字、不拆碎代理对）
  assert.equal(segments.map((s) => s.text).join(''), content)

  // 2. 两条高亮片段的渲染文本必须与后端命中词完全一致
  const seg1 = segments.find((s) =>
    s.highlights.some((h) => h.evidenceId === 'rule_penalty_rate_ev_1'),
  )
  const seg2 = segments.find((s) =>
    s.highlights.some((h) => h.evidenceId === 'rule_unilateral_termination_ev_1'),
  )
  assert.ok(seg1)
  assert.ok(seg2)
  assert.equal(seg1.text, hit1)
  assert.equal(seg2.text, hit2)
})
