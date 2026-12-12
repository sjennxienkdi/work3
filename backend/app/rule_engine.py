from __future__ import annotations

import asyncio
import operator as op_module
import re
from pathlib import Path
from typing import Callable, Optional

import yaml

from .llm_fallback import AI_BADGE_TEXT, LLMFallbackJudge, LLMJudgeResult
from .models import Evidence, LLMConfigOverride, ReviewItem, ReviewStatus, RuleDefinition

COMPARATORS: dict[str, Callable[[float, float], bool]] = {
    ">": op_module.gt,
    ">=": op_module.ge,
    "<": op_module.lt,
    "<=": op_module.le,
    "==": op_module.eq,
}

SENTENCE_BOUNDARY_CHARS = {"。", "；", "\n"}


def build_utf16_offset_map(content: str) -> list[int]:
    """构建 Unicode 码点索引 -> UTF-16 码元索引的 O(N) 映射表，确保含 emoji/扩展字符时前后端偏移可互算。"""
    mapping = [0] * (len(content) + 1)
    acc = 0
    for idx, ch in enumerate(content):
        acc += 2 if ord(ch) > 0xFFFF else 1
        mapping[idx + 1] = acc
    return mapping


def build_snippet(content: str, start: int, end: int, radius: int = 24) -> str:
    left = max(0, start - radius)
    right = min(len(content), end + radius)
    prefix = "..." if left > 0 else ""
    suffix = "..." if right < len(content) else ""
    snippet_text = content[left:right].replace("\r\n", " ").replace("\n", " ")
    return f"{prefix}{snippet_text}{suffix}"


def _sentence_slice(content: str, start: int, end: int) -> str:
    left = start
    while left > 0 and content[left - 1] not in SENTENCE_BOUNDARY_CHARS:
        left -= 1
    right = end
    length = len(content)
    while right < length and content[right] not in SENTENCE_BOUNDARY_CHARS:
        right += 1
    return content[left:right]


def _is_excluded_in_sentence(
    content: str,
    start: int,
    end: int,
    exclude_patterns: list[str],
) -> bool:
    if not exclude_patterns:
        return False
    sentence = _sentence_slice(content, start, end)
    return any(re.search(pat, sentence) for pat in exclude_patterns)


class RuleEngine:
    """YAML 配置驱动的合同审查规则引擎，支持 keyword / regex / 排除模式 / 数值阈值 / 精确偏移 / 热加载 / 异步 LLM 兜底。"""

    def __init__(
        self,
        rules_path: Path,
        llm_judge: Optional[LLMFallbackJudge] = None,
    ) -> None:
        self.rules_path = Path(rules_path)
        self._cached_mtime: Optional[float] = None
        self._rules: list[RuleDefinition] = []
        self._llm_judge = llm_judge
        self.load_rules(force=True)

    def load_rules(self, force: bool = False) -> list[RuleDefinition]:
        if not self.rules_path.exists():
            raise FileNotFoundError(f"规则配置文件不存在: {self.rules_path}")

        mtime = self.rules_path.stat().st_mtime
        if not force and self._cached_mtime == mtime:
            return self._rules

        raw = yaml.safe_load(self.rules_path.read_text(encoding="utf-8")) or {}
        raw_rules = raw.get("rules", [])
        if not isinstance(raw_rules, list):
            raise ValueError("rules.yaml 格式错误：顶层 rules 必须为列表")

        parsed: list[RuleDefinition] = []
        for entry in raw_rules:
            rule = RuleDefinition(**entry)
            if rule.enabled:
                parsed.append(rule)

        self._rules = parsed
        self._cached_mtime = mtime
        return self._rules

    def get_rules(self) -> list[RuleDefinition]:
        return list(self.load_rules())

    def _evaluate_local_rules(
        self,
        rules: list[RuleDefinition],
        content: str,
        utf16_map: list[int],
    ) -> list[ReviewItem]:
        results: list[ReviewItem] = []
        for rule in rules:
            if rule.operator == "keyword":
                item = self._evaluate_keyword_rule(rule, content, utf16_map)
            elif rule.operator == "regex":
                item = self._evaluate_regex_rule(rule, content, utf16_map)
            else:
                raise ValueError(f"不支持的规则算子: {rule.operator}")
            results.append(item)
        return results

    @staticmethod
    def _should_trigger_llm(rule: RuleDefinition, item: ReviewItem) -> bool:
        return rule.llm_fallback and (
            len(item.evidences) == 0 or item.current_status == ReviewStatus.MANUAL_REVIEW
        )

    def evaluate(
        self,
        content: str,
        use_llm: bool = False,
        llm_config: Optional[LLMConfigOverride] = None,
    ) -> list[ReviewItem]:
        """同步评估入口。"""
        rules = self.load_rules()
        utf16_map = build_utf16_offset_map(content)
        results = self._evaluate_local_rules(rules, content, utf16_map)

        if not use_llm:
            return results

        base_judge = self._llm_judge or LLMFallbackJudge()
        judge = base_judge.with_override(llm_config)
        for idx, (rule, item) in enumerate(zip(rules, results)):
            if not self._should_trigger_llm(rule, item):
                continue
            if not judge.is_configured:
                item.reason = f"{item.reason}（已开启 LLM 兜底但未配置 API Key，请在前端“LLM 配置”或服务端环境变量中设置）"
                continue
            llm_result = judge.judge(rule, content)
            if llm_result is not None:
                results[idx] = self._merge_llm_result(rule, content, utf16_map, item, llm_result)

        return results

    async def aevaluate(
        self,
        content: str,
        use_llm: bool = False,
        total_llm_timeout: Optional[float] = None,
        llm_config: Optional[LLMConfigOverride] = None,
    ) -> list[ReviewItem]:
        """异步评估入口：所有待 LLM 兜底规则并发执行，并受整次审查总超时预算保护，不阻塞事件循环。"""
        rules = self.load_rules()
        utf16_map = build_utf16_offset_map(content)
        results = self._evaluate_local_rules(rules, content, utf16_map)

        if not use_llm:
            return results

        base_judge = self._llm_judge or LLMFallbackJudge()
        judge = base_judge.with_override(llm_config)
        pending_indices = [
            idx
            for idx, (rule, item) in enumerate(zip(rules, results))
            if self._should_trigger_llm(rule, item)
        ]
        if not pending_indices:
            return results

        if not judge.is_configured:
            for idx in pending_indices:
                results[idx].reason = (
                    f"{results[idx].reason}（已开启 LLM 兜底但未配置 API Key，请在前端“LLM 配置”或服务端环境变量中设置）"
                )
            return results

        budget = judge.total_timeout if total_llm_timeout is None else max(0.1, total_llm_timeout)
        per_call_timeout = min(judge.timeout, budget)

        task_to_index: dict[asyncio.Task[Optional[LLMJudgeResult]], int] = {}
        for idx in pending_indices:
            rule = rules[idx]
            task = asyncio.create_task(
                judge.ajudge(rule, content, timeout=per_call_timeout)
            )
            task_to_index[task] = idx

        done, pending = await asyncio.wait(task_to_index.keys(), timeout=budget)

        for task in done:
            idx = task_to_index[task]
            try:
                llm_result = task.result()
            except Exception as exc:
                llm_result = LLMJudgeResult(
                    status=ReviewStatus.MANUAL_REVIEW,
                    reason=f"LLM 兜底调用异常（{type(exc).__name__}），已安全降级为需人工确认。",
                    quote=None,
                    ai_assisted=False,
                    badge=None,
                )
            if llm_result is not None:
                results[idx] = self._merge_llm_result(
                    rules[idx], content, utf16_map, results[idx], llm_result
                )

        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in pending:
                idx = task_to_index[task]
                timeout_result = LLMJudgeResult(
                    status=ReviewStatus.MANUAL_REVIEW,
                    reason=f"LLM 兜底超过整次审查总超时预算（{budget:g}s），已安全降级为需人工确认。",
                    quote=None,
                    ai_assisted=False,
                    badge=None,
                )
                results[idx] = self._merge_llm_result(
                    rules[idx], content, utf16_map, results[idx], timeout_result
                )

        return results

    def _make_evidence(
        self,
        evidence_id: str,
        content: str,
        utf16_map: list[int],
        start: int,
        end: int,
        matched_by: str,
        numeric_value: Optional[float] = None,
    ) -> Evidence:
        return Evidence(
            evidence_id=evidence_id,
            start=start,
            end=end,
            utf16_start=utf16_map[start],
            utf16_end=utf16_map[end],
            text=content[start:end],
            snippet=build_snippet(content, start, end),
            matched_by=matched_by,
            numeric_value=numeric_value,
        )

    def _evaluate_keyword_rule(
        self,
        rule: RuleDefinition,
        content: str,
        utf16_map: list[int],
    ) -> ReviewItem:
        evidences: list[Evidence] = []
        matched_keywords: set[str] = set()
        seen_spans: set[tuple[int, int]] = set()
        excluded_hits = 0

        for kw in rule.keywords:
            if not kw:
                continue
            for match in re.finditer(re.escape(kw), content):
                span = (match.start(), match.end())
                if span in seen_spans:
                    continue
                if _is_excluded_in_sentence(content, span[0], span[1], rule.exclude_patterns):
                    excluded_hits += 1
                    continue
                seen_spans.add(span)
                matched_keywords.add(kw)
                evidences.append(
                    self._make_evidence(
                        evidence_id=f"{rule.id}_ev_{len(evidences) + 1}",
                        content=content,
                        utf16_map=utf16_map,
                        start=match.start(),
                        end=match.end(),
                        matched_by=f"keyword:{kw}",
                    )
                )

        evidences.sort(key=lambda e: (e.start, e.end))
        for idx, ev in enumerate(evidences, start=1):
            ev.evidence_id = f"{rule.id}_ev_{idx}"

        if rule.match_mode == "all":
            is_matched = bool(rule.keywords) and len(matched_keywords) == len(set(rule.keywords))
        else:
            is_matched = len(evidences) > 0

        status = rule.on_match if is_matched else rule.on_not_match
        if is_matched:
            kw_display = "、".join(sorted(matched_keywords))
            reason = f"命中关键词（{kw_display}），共 {len(evidences)} 处原文证据。"
        elif excluded_hits > 0:
            reason = "检测到相关术语，但所在语句包含模糊或待定表述，无法直接判定通过，需人工复核。"
        else:
            reason = "未在合同正文中匹配到配置的关键词。"

        return ReviewItem(
            rule_id=rule.id,
            rule_name=rule.name,
            rule_description=rule.description,
            operator=rule.operator,
            system_status=status,
            current_status=status,
            reason=reason,
            evidences=evidences,
        )

    def _evaluate_regex_rule(
        self,
        rule: RuleDefinition,
        content: str,
        utf16_map: list[int],
    ) -> ReviewItem:
        patterns = list(rule.patterns)
        if rule.pattern and rule.pattern not in patterns:
            patterns.insert(0, rule.pattern)

        evidences: list[Evidence] = []
        seen_spans: set[tuple[int, int]] = set()
        threshold_cfg = rule.threshold
        threshold_triggered_evidences: list[Evidence] = []
        excluded_hits = 0

        for pat in patterns:
            for match in re.finditer(pat, content):
                span = (match.start(), match.end())
                if span in seen_spans:
                    continue
                if _is_excluded_in_sentence(content, span[0], span[1], rule.exclude_patterns):
                    excluded_hits += 1
                    continue
                seen_spans.add(span)

                numeric_val: Optional[float] = None
                if threshold_cfg:
                    group_idx = int(threshold_cfg.get("group", 1))
                    if group_idx <= (match.lastindex or 0) and match.group(group_idx) is not None:
                        try:
                            numeric_val = float(match.group(group_idx))
                        except ValueError:
                            numeric_val = None

                ev = self._make_evidence(
                    evidence_id=f"{rule.id}_ev_{len(evidences) + 1}",
                    content=content,
                    utf16_map=utf16_map,
                    start=match.start(),
                    end=match.end(),
                    matched_by=f"regex:{pat}",
                    numeric_value=numeric_val,
                )
                evidences.append(ev)

                if threshold_cfg and numeric_val is not None:
                    op_name = str(threshold_cfg.get("op", ">"))
                    limit = float(threshold_cfg["value"])
                    comparator = COMPARATORS.get(op_name)
                    if comparator is None:
                        raise ValueError(f"不支持的阈值比较符: {op_name}")
                    if comparator(numeric_val, limit):
                        threshold_triggered_evidences.append(ev)

        evidences.sort(key=lambda e: (e.start, e.end))
        for idx, ev in enumerate(evidences, start=1):
            ev.evidence_id = f"{rule.id}_ev_{idx}"

        if threshold_cfg:
            op_name = str(threshold_cfg.get("op", ">"))
            limit = threshold_cfg["value"]
            if not evidences:
                status = rule.on_absent or rule.on_not_match
                reason = "未在合同正文中匹配到相关数值条款，请人工核查是否存在遗漏。"
            elif threshold_triggered_evidences:
                vals = ", ".join(
                    f"{ev.numeric_value:g}"
                    for ev in threshold_triggered_evidences
                    if ev.numeric_value is not None
                )
                status = rule.on_match
                reason = f"命中数值 {vals}，满足阈值条件（{op_name} {limit}），触发规则告警。"
            else:
                vals = ", ".join(
                    f"{ev.numeric_value:g}"
                    for ev in evidences
                    if ev.numeric_value is not None
                )
                status = rule.on_not_match
                reason = f"检测到相关条款数值为 {vals}，未超过阈值条件（{op_name} {limit}）。"
        else:
            is_matched = len(evidences) > 0
            status = rule.on_match if is_matched else rule.on_not_match
            if is_matched:
                reason = f"正则规则命中 {len(evidences)} 处明确原文条款。"
            elif excluded_hits > 0 or any(re.search(p, content) for p in rule.exclude_patterns):
                reason = "检测到相关条款存在模糊或待定表述（如“另行协商”），未形成明确约定，需人工复核。"
            else:
                reason = "正则规则未在合同正文中找到明确匹配条款。"

        return ReviewItem(
            rule_id=rule.id,
            rule_name=rule.name,
            rule_description=rule.description,
            operator=rule.operator,
            system_status=status,
            current_status=status,
            reason=reason,
            evidences=evidences,
        )

    def _merge_llm_result(
        self,
        rule: RuleDefinition,
        content: str,
        utf16_map: list[int],
        item: ReviewItem,
        llm_result: LLMJudgeResult,
    ) -> ReviewItem:
        evidences = list(item.evidences)
        if llm_result.quote:
            idx = content.find(llm_result.quote)
            if idx != -1:
                evidences.append(
                    self._make_evidence(
                        evidence_id=f"{rule.id}_ai_ev_1",
                        content=content,
                        utf16_map=utf16_map,
                        start=idx,
                        end=idx + len(llm_result.quote),
                        matched_by="llm_fallback",
                    )
                )

        item.system_status = llm_result.status
        item.current_status = llm_result.status
        item.reason = llm_result.reason
        item.evidences = evidences
        item.ai_assisted = llm_result.ai_assisted
        item.ai_badge = llm_result.badge if llm_result.ai_assisted else None
        if item.ai_assisted and not item.ai_badge:
            item.ai_badge = AI_BADGE_TEXT
        return item
