from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class ReviewStatus(str, Enum):
    PASS = "pass"
    RISK = "risk"
    MANUAL_REVIEW = "manual_review"
    NOT_APPLICABLE = "not_applicable"


STATUS_LABELS: dict[str, str] = {
    ReviewStatus.PASS.value: "通过",
    ReviewStatus.RISK.value: "风险",
    ReviewStatus.MANUAL_REVIEW.value: "需人工确认",
    ReviewStatus.NOT_APPLICABLE.value: "不适用",
}


class Evidence(BaseModel):
    evidence_id: str
    start: int = Field(..., ge=0, description="命中文本在原文中的起始 Unicode 码点偏移量（含）")
    end: int = Field(..., ge=0, description="命中文本在原文中的结束 Unicode 码点偏移量（不含）")
    utf16_start: Optional[int] = Field(
        default=None, ge=0, description="命中文本在原文中的起始 UTF-16 码元偏移量（含，兼容 JS slice）"
    )
    utf16_end: Optional[int] = Field(
        default=None, ge=0, description="命中文本在原文中的结束 UTF-16 码元偏移量（不含，兼容 JS slice）"
    )
    text: str = Field(..., description="命中的原文片段")
    snippet: str = Field(..., description="带前后上下文的摘要片段")
    matched_by: str = Field(..., description="触发命中的关键词、正则或AI引用")
    numeric_value: Optional[float] = Field(default=None, description="正则阈值提取到的数值")


class RuleDefinition(BaseModel):
    id: str
    name: str
    description: str = ""
    operator: Literal["keyword", "regex"]
    keywords: list[str] = Field(default_factory=list)
    match_mode: Literal["any", "all"] = "any"
    pattern: Optional[str] = None
    patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    threshold: Optional[dict[str, Any]] = None
    on_match: ReviewStatus = ReviewStatus.RISK
    on_not_match: ReviewStatus = ReviewStatus.PASS
    on_absent: Optional[ReviewStatus] = None
    llm_fallback: bool = False
    enabled: bool = True


class ReviewItem(BaseModel):
    rule_id: str
    rule_name: str
    rule_description: str = ""
    operator: str
    system_status: ReviewStatus
    current_status: ReviewStatus
    reason: str
    evidences: list[Evidence] = Field(default_factory=list)
    ai_assisted: bool = False
    ai_badge: Optional[str] = None
    comment: str = ""
    updated_by: Optional[str] = None
    updated_at: Optional[str] = None


class AuditLogEntry(BaseModel):
    id: int
    review_id: str
    rule_id: str
    rule_name: str
    reviewer: str
    operated_at: str
    field: str = "status"
    old_value: str
    new_value: str
    comment: str = ""


class ReviewSummary(BaseModel):
    total: int
    pass_count: int
    risk_count: int
    manual_review_count: int
    not_applicable_count: int


class ReviewRecord(BaseModel):
    review_id: str
    filename: str
    content: str
    created_at: str
    use_llm: bool = False
    summary: ReviewSummary
    items: list[ReviewItem]
    audit_logs: list[AuditLogEntry] = Field(default_factory=list)


class LLMConfigOverride(BaseModel):
    api_key: Optional[str] = Field(default=None, max_length=256)
    base_url: Optional[str] = Field(default=None, max_length=512)
    model: Optional[str] = Field(default=None, max_length=128)
    timeout: Optional[float] = Field(default=None, ge=1, le=120)
    total_timeout: Optional[float] = Field(default=None, ge=1, le=180)
    mock_mode: Optional[bool] = None


class LLMTestResponse(BaseModel):
    ok: bool
    mode: Literal["live", "mock", "unconfigured"]
    model: str = ""
    latency_ms: Optional[int] = None
    message: str


class ReviewJsonRequest(BaseModel):
    filename: str = "contract.txt"
    content: str = Field(..., min_length=1, description="合同纯文本内容")
    use_llm: bool = False
    llm_config: Optional[LLMConfigOverride] = None


class UpdateItemRequest(BaseModel):
    status: Literal["pass", "risk", "not_applicable"]
    reviewer: str = Field(..., min_length=1, max_length=64)
    comment: str = Field(default="", max_length=500)


class UpdateItemResponse(BaseModel):
    item: ReviewItem
    audit_log: Optional[AuditLogEntry] = None
    summary: ReviewSummary


class ReportRequest(BaseModel):
    review_id: str
    format: Literal["markdown", "json"] = "markdown"
