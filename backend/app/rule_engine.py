from __future__ import annotations

import operator as op_module
import re
from pathlib import Path
from typing import Callable, Optional

import yaml

from .llm_fallback import AI_BADGE_TEXT, LLMFallbackJudge
from .models import Evidence, ReviewItem, ReviewStatus, RuleDefinition

COMPARATORS: dict[str, Callable[[float, float], bool]] = {
    ">": op_module.gt,
    ">=": op_module.ge,
    "<": op_module.lt,
    "<=": op_module.le,
    "==": op_module.eq,
}


def build_snippet(content: str, start: int, end: int, radius: int = 24) -> str:
    left = max(0, start - radius)
    right = min(len(content), end + radius)
    prefix = "..." if left > 0 else ""
    suffix = "..." if right < len(content) else ""
    snippet_text = content[left:right].replace("\r\n", " ").replace("\n", " ")
    return f"{prefix}{snippet_text}{suffix}"


class RuleEngine:
    """YAML 配置驱动的合同审查规则引擎，支持 keyword / regex / 数值阈值 / 精确偏移 / 热加载 / LLM 兜底。"""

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

    def evaluate(self, content: str, use_llm: bool = False) -> list[ReviewItem]:
        rules = self.load_rules()
        results: list[ReviewItem] = []
        judge = self._llm_judge or LLMFallbackJudge()

        for rule in rules:
            if rule.operator == "keyword":
                item = self._evaluate_keyword_rule(rule, content)
            elif rule.operator == "regex":
                item = self._evaluate_regex_rule(rule, content)
            else:
                raise ValueError(f"不支持的规则算子: {rule.operator}")

            # 关键词/正则完全未命中且允许 LLM 兜底时，触发大模型语义判断
            if use_llm and rule.llm_fallback and len(item.evidences) == 0:
                item = self._apply_llm_fallback(rule, content, item, judge)

            results.append(item)

        return results

    def _evaluate_keyword_rule(self, rule: RuleDefinition, content: str) -> ReviewItem:
        evidences: list[Evidence] = []
        matched_keywords: set[str] = set()
        seen_spans: set[tuple[int, int]] = set()

        for kw in rule.keywords:
            if not kw:
                continue
            for match in re.finditer(re.escape(kw), content):
                span = (match.start(), match.end())
                if span in seen_spans:
                    continue
                seen_spans.add(span)
                matched_keywords.add(kw)
                evidences.append(
                    Evidence(
                        evidence_id=f"{rule.id}_ev_{len(evidences) + 1}",
                        start=match.start(),
                        end=match.end(),
                        text=match.group(0),
                        snippet=build_snippet(content, match.start(), match.end()),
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

    def _evaluate_regex_rule(self, rule: RuleDefinition, content: str) -> ReviewItem:
        patterns = list(rule.patterns)
        if rule.pattern and rule.pattern not in patterns:
            patterns.insert(0, rule.pattern)

        evidences: list[Evidence] = []
        seen_spans: set[tuple[int, int]] = set()
        threshold_cfg = rule.threshold
        threshold_triggered_evidences: list[Evidence] = []

        for pat in patterns:
            for match in re.finditer(pat, content):
                span = (match.start(), match.end())
                if span in seen_spans:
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

                ev = Evidence(
                    evidence_id=f"{rule.id}_ev_{len(evidences) + 1}",
                    start=match.start(),
                    end=match.end(),
                    text=match.group(0),
                    snippet=build_snippet(content, match.start(), match.end()),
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
                vals = ", ".join(f"{ev.numeric_value:g}" for ev in threshold_triggered_evidences if ev.numeric_value is not None)
                status = rule.on_match
                reason = f"命中数值 {vals}，满足阈值条件（{op_name} {limit}），触发规则告警。"
            else:
                vals = ", ".join(f"{ev.numeric_value:g}" for ev in evidences if ev.numeric_value is not None)
                status = rule.on_not_match
                reason = f"检测到相关条款数值为 {vals}，未超过阈值条件（{op_name} {limit}）。"
        else:
            is_matched = len(evidences) > 0
            status = rule.on_match if is_matched else rule.on_not_match
            if is_matched:
                reason = f"正则规则命中 {len(evidences)} 处原文条款。"
            else:
                reason = "正则规则未在合同正文中找到匹配条款。"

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

    def _apply_llm_fallback(
        self,
        rule: RuleDefinition,
        content: str,
        item: ReviewItem,
        judge: LLMFallbackJudge,
    ) -> ReviewItem:
        if not judge.is_configured:
            item.reason = f"{item.reason}（已开启 LLM 兜底但未配置 LLM_API_KEY，已安全降级为规则默认结论）"
            return item

        llm_result = judge.judge(rule, content)
        if llm_result is None:
            return item

        evidences = list(item.evidences)
        if llm_result.quote:
            idx = content.find(llm_result.quote)
            if idx != -1:
                evidences.append(
                    Evidence(
                        evidence_id=f"{rule.id}_ai_ev_1",
                        start=idx,
                        end=idx + len(llm_result.quote),
                        text=llm_result.quote,
                        snippet=build_snippet(content, idx, idx + len(llm_result.quote)),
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
