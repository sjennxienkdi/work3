from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from .models import ReviewStatus, RuleDefinition

AI_BADGE_TEXT = "AI判断，需人工复核"


@dataclass
class LLMJudgeResult:
    status: ReviewStatus
    reason: str
    quote: Optional[str] = None
    ai_assisted: bool = True
    badge: Optional[str] = AI_BADGE_TEXT


class LLMFallbackJudge:
    """兼容 OpenAI Chat Completions 协议的异步/同步语义兜底算子，支持总超时预算与平滑降级。"""

    def __init__(self) -> None:
        self.api_key = os.getenv("LLM_API_KEY", "").strip()
        self.base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
        self.timeout = float(os.getenv("LLM_TIMEOUT", "20"))
        self.total_timeout = float(os.getenv("LLM_TOTAL_TIMEOUT", "35"))
        self.mock_mode = os.getenv("LLM_MOCK_MODE", "").lower() in {"1", "true", "yes"}

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key) or self.mock_mode

    def _build_request(self, rule: RuleDefinition, contract_text: str) -> tuple[dict[str, str], dict[str, Any]]:
        excerpt = contract_text[:6000]
        system_prompt = (
            "你是一名严谨的中国法务合同审查助手。用户会给你一条审查规则和合同正文。"
            "因为关键词和正则未能确认结果，需要你进行语义判断。"
            "请严格返回合法 JSON，不要输出 Markdown 代码块或额外解释，格式如下：\n"
            '{"status": "pass" | "risk" | "manual_review", "reason": "简明中文理由", "quote": "合同中作为依据的精确原文子串，如无明确条文留空字符串"}'
        )
        user_prompt = (
            f"审查规则名称：{rule.name}\n"
            f"规则说明：{rule.description}\n\n"
            f"合同正文：\n{excerpt}"
        )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        return headers, payload

    def judge(
        self,
        rule: RuleDefinition,
        contract_text: str,
        timeout: Optional[float] = None,
    ) -> Optional[LLMJudgeResult]:
        """同步调用入口（供非异步脚本或兼容路径使用）。"""
        if self.mock_mode:
            return self._mock_judge(rule, contract_text)

        if not self.api_key:
            return None

        headers, body = self._build_request(rule, contract_text)
        effective_timeout = self.timeout if timeout is None else min(self.timeout, max(0.1, timeout))

        try:
            with httpx.Client(timeout=effective_timeout) as client:
                resp = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                payload = resp.json()
                raw_content = payload["choices"][0]["message"]["content"]
                return self._parse_llm_response(raw_content)
        except Exception as exc:
            return self._degrade_result(f"LLM 兜底调用失败（{type(exc).__name__}），已安全降级为需人工确认。")

    async def ajudge(
        self,
        rule: RuleDefinition,
        contract_text: str,
        timeout: Optional[float] = None,
    ) -> Optional[LLMJudgeResult]:
        """非阻塞异步调用入口，避免在 FastAPI 异步路由中阻塞事件循环。"""
        if self.mock_mode:
            return self._mock_judge(rule, contract_text)

        if not self.api_key:
            return None

        headers, body = self._build_request(rule, contract_text)
        effective_timeout = self.timeout if timeout is None else min(self.timeout, max(0.1, timeout))

        try:
            async with httpx.AsyncClient(timeout=effective_timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                payload = resp.json()
                raw_content = payload["choices"][0]["message"]["content"]
                return self._parse_llm_response(raw_content)
        except Exception as exc:
            return self._degrade_result(f"LLM 兜底调用失败（{type(exc).__name__}），已安全降级为需人工确认。")

    @staticmethod
    def _degrade_result(reason: str) -> LLMJudgeResult:
        return LLMJudgeResult(
            status=ReviewStatus.MANUAL_REVIEW,
            reason=reason,
            quote=None,
            ai_assisted=False,
            badge=None,
        )

    def _parse_llm_response(self, raw_content: str) -> LLMJudgeResult:
        cleaned = raw_content.strip()
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
        if fenced:
            cleaned = fenced.group(1)

        data = json.loads(cleaned)
        raw_status = str(data.get("status", "manual_review")).strip().lower()
        status_map = {
            "pass": ReviewStatus.PASS,
            "risk": ReviewStatus.RISK,
            "manual_review": ReviewStatus.MANUAL_REVIEW,
        }
        status = status_map.get(raw_status, ReviewStatus.MANUAL_REVIEW)
        reason = str(data.get("reason", "AI 完成语义分析，请人工复核。")).strip()
        quote = str(data.get("quote", "")).strip() or None
        return LLMJudgeResult(
            status=status,
            reason=f"[{AI_BADGE_TEXT}] {reason}",
            quote=quote,
            ai_assisted=True,
            badge=AI_BADGE_TEXT,
        )

    def _mock_judge(self, rule: RuleDefinition, contract_text: str) -> LLMJudgeResult:
        """离线演示/测试模式：模拟大模型对隐晦/模糊表述的语义判断。"""
        vague_phrases = [
            "另行友好沟通确定",
            "另行协商确定",
            "另行协商",
            "另行约定",
            "双方后续协商",
            "择期支付",
            "待定",
        ]
        for phrase in vague_phrases:
            if phrase in contract_text:
                return LLMJudgeResult(
                    status=ReviewStatus.RISK,
                    reason=(
                        f"[{AI_BADGE_TEXT}] 合同仅约定“{phrase}”，未就“{rule.name}”形成明确、可执行的权利义务约定，"
                        "存在履约争议风险，建议补充明确条款并人工复核。"
                    ),
                    quote=phrase,
                    ai_assisted=True,
                    badge=AI_BADGE_TEXT,
                )

        return LLMJudgeResult(
            status=ReviewStatus.MANUAL_REVIEW,
            reason=f"[{AI_BADGE_TEXT}] 未在合同中识别到与“{rule.name}”相关的明确表述，建议法务人工复核是否需要补充。",
            quote=None,
            ai_assisted=True,
            badge=AI_BADGE_TEXT,
        )
