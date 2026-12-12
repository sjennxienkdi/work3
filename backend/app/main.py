from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import anyio
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from .database import ReviewDatabase
from .llm_fallback import LLMFallbackJudge
from .models import (
    AuditLogEntry,
    LLMConfigOverride,
    LLMTestResponse,
    ReportRequest,
    ReviewJsonRequest,
    ReviewRecord,
    ReviewStatus,
    RuleDefinition,
    UpdateItemRequest,
    UpdateItemResponse,
)
from .report_builder import build_json_report, build_markdown_report
from .rule_engine import RuleEngine

BACKEND_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent


def _resolve_samples_dir() -> Path:
    env_dir = os.getenv("SAMPLES_DIR")
    if env_dir:
        return Path(env_dir)
    for candidate in (PROJECT_ROOT / "samples", BACKEND_ROOT / "samples"):
        if candidate.exists():
            return candidate
    return PROJECT_ROOT / "samples"


def _extract_table_lines(table: Table) -> list[str]:
    """提取 DOCX 表格中的全部条款文本，支持合并单元格去重及单元格内嵌表格。"""
    lines: list[str] = []
    seen_row_tcs: set[int] = set()

    for row in table.rows:
        row_cells_text: list[str] = []
        nested_lines: list[str] = []
        row_local_tcs: set[int] = set()

        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in row_local_tcs or tc_id in seen_row_tcs:
                continue
            row_local_tcs.add(tc_id)
            seen_row_tcs.add(tc_id)

            para_parts = [p.text.strip() for p in cell.paragraphs if p.text.strip()]
            if para_parts:
                row_cells_text.append(" ".join(para_parts))

            for nested_table in cell.tables:
                nested_lines.extend(_extract_table_lines(nested_table))

        if row_cells_text:
            lines.append(" | ".join(row_cells_text))
        lines.extend(nested_lines)

    return lines


def _extract_docx_text(raw_bytes: bytes) -> str:
    """按文档真实阅读顺序提取 DOCX 正文段落与所有表格内容。"""
    doc = Document(io.BytesIO(raw_bytes))
    blocks: list[str] = []

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            text = Paragraph(child, doc).text.strip()
            if text:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            blocks.extend(_extract_table_lines(Table(child, doc)))

    return "\n".join(blocks)


def _decode_contract_bytes(filename: str, raw_bytes: bytes) -> str:
    lower_name = filename.lower()
    if lower_name.endswith(".docx"):
        try:
            return _extract_docx_text(raw_bytes)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"DOCX 文件解析失败: {exc}") from exc

    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=400, detail="无法识别合同文件文本编码，请上传 UTF-8 或 GBK 编码文本文件。")


def _parse_bool(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


SAMPLE_META: dict[str, dict[str, str]] = {
    "sample_pass": {
        "id": "sample_pass",
        "filename": "sample_pass.txt",
        "title": "样例一：合规开发合同（预期全通过）",
        "description": "违约金 15%、明确知识产权归属、明确 15 个工作日付款期限、无霸王条款。",
    },
    "sample_risk": {
        "id": "sample_risk",
        "filename": "sample_risk.txt",
        "title": "样例二：风险外包协议（预期 2 处风险）",
        "description": "违约金高达 45%（风险1）、甲方随时单方终止免责（风险2）、知识产权表述模糊（需人工确认/可测试LLM兜底）。",
    },
}


def create_app(
    rules_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    samples_dir: Optional[Path] = None,
    llm_judge: Optional[LLMFallbackJudge] = None,
) -> FastAPI:
    resolved_rules = Path(rules_path or os.getenv("RULES_PATH") or (BACKEND_ROOT / "config" / "rules.yaml"))
    resolved_db = Path(db_path or os.getenv("DB_PATH") or (BACKEND_ROOT / "data" / "review.db"))
    resolved_samples = Path(samples_dir or _resolve_samples_dir())

    engine = RuleEngine(rules_path=resolved_rules, llm_judge=llm_judge)
    database = ReviewDatabase(db_path=resolved_db)

    app = FastAPI(
        title="合同初审工具 API (ContractLens)",
        version="1.1.0",
        description="基于配置驱动规则引擎、精准偏移定位、SQLite 审计日志与异步可降级 LLM 兜底的合同初审后端服务。",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def ensure_utf8_json_charset(request: Request, call_next):
        response = await call_next(request)
        ctype = response.headers.get("content-type", "")
        if ctype.lower() == "application/json":
            response.headers["content-type"] = "application/json; charset=utf-8"
        return response

    router = APIRouter()

    @router.get("/health")
    def health() -> dict:
        judge = llm_judge or LLMFallbackJudge()
        return {
            "status": "ok",
            "rules_count": len(engine.get_rules()),
            "llm_configured": judge.is_configured,
            "llm_mock_mode": judge.mock_mode,
            "llm_default_base_url": judge.base_url,
            "llm_default_model": judge.model,
            "llm_default_timeout": judge.timeout,
            "llm_default_total_timeout": judge.total_timeout,
        }

    @router.post("/llm/test", response_model=LLMTestResponse)
    async def test_llm_connection(payload: LLMConfigOverride) -> LLMTestResponse:
        base_judge = llm_judge or LLMFallbackJudge()
        try:
            effective = base_judge.with_override(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await effective.test_connection()

    @router.get("/rules", response_model=list[RuleDefinition])
    def list_rules() -> list[RuleDefinition]:
        return engine.get_rules()

    @router.get("/samples")
    def list_samples() -> list[dict]:
        items: list[dict] = []
        for sample_id, meta in SAMPLE_META.items():
            file_path = resolved_samples / meta["filename"]
            items.append(
                {
                    **meta,
                    "available": file_path.exists(),
                }
            )
        return items

    @router.get("/samples/{sample_id}")
    def get_sample(sample_id: str) -> dict:
        meta = SAMPLE_META.get(sample_id)
        if not meta:
            raise HTTPException(status_code=404, detail=f"未找到样例: {sample_id}")
        file_path = resolved_samples / meta["filename"]
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"样例文件不存在: {file_path.name}")
        content = file_path.read_text(encoding="utf-8")
        return {
            **meta,
            "content": content,
        }

    @router.post("/review", response_model=ReviewRecord)
    async def run_review(request: Request) -> ReviewRecord:
        content_type = request.headers.get("content-type", "").lower()

        filename = "contract.txt"
        contract_text = ""
        use_llm = False
        llm_config: Optional[LLMConfigOverride] = None

        if "multipart/form-data" in content_type:
            form = await request.form()
            use_llm = _parse_bool(form.get("use_llm"), default=False)
            raw_llm_cfg = form.get("llm_config")
            if raw_llm_cfg and isinstance(raw_llm_cfg, str) and raw_llm_cfg.strip():
                try:
                    llm_config = LLMConfigOverride(**json.loads(raw_llm_cfg))
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"llm_config 参数格式无效: {exc}") from exc

            uploaded = form.get("file")
            if isinstance(uploaded, UploadFile):
                filename = uploaded.filename or filename
                raw_bytes = await uploaded.read()
                contract_text = await anyio.to_thread.run_sync(
                    _decode_contract_bytes, filename, raw_bytes
                )
            else:
                filename = str(form.get("filename") or filename)
                contract_text = str(form.get("content") or "")
        else:
            try:
                body = await request.json()
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail="请求体须为 JSON（包含 content 字段）或 multipart/form-data（包含 file 文件）。",
                ) from exc
            parsed = ReviewJsonRequest(**body)
            filename = parsed.filename
            contract_text = parsed.content
            use_llm = parsed.use_llm
            llm_config = parsed.llm_config

        if not contract_text.strip():
            raise HTTPException(status_code=400, detail="合同文本不能为空。")

        # 统一换行符，确保前后端字符偏移量完全一致
        normalized_text = contract_text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            items = await engine.aevaluate(
                normalized_text,
                use_llm=use_llm,
                llm_config=llm_config,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await anyio.to_thread.run_sync(
            database.create_review,
            filename,
            normalized_text,
            items,
            use_llm,
        )

    @router.get("/reviews")
    def list_reviews(limit: int = 20) -> list[dict]:
        return database.list_reviews(limit=limit)

    @router.get("/reviews/{review_id}", response_model=ReviewRecord)
    def get_review(review_id: str) -> ReviewRecord:
        record = database.get_review(review_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到审查记录: {review_id}")
        return record

    @router.patch("/reviews/{review_id}/items/{rule_id}", response_model=UpdateItemResponse)
    def update_review_item(
        review_id: str,
        rule_id: str,
        payload: UpdateItemRequest,
    ) -> UpdateItemResponse:
        try:
            item, audit_log, summary = database.update_item_status(
                review_id=review_id,
                rule_id=rule_id,
                new_status=ReviewStatus(payload.status),
                reviewer=payload.reviewer,
                comment=payload.comment,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return UpdateItemResponse(item=item, audit_log=audit_log, summary=summary)

    @router.get("/reviews/{review_id}/audit", response_model=list[AuditLogEntry])
    def get_review_audit(review_id: str) -> list[AuditLogEntry]:
        record = database.get_review(review_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到审查记录: {review_id}")
        return record.audit_logs

    @router.post("/report")
    def export_report(payload: ReportRequest) -> Response:
        record = database.get_review(payload.review_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到审查记录: {payload.review_id}")

        stem = Path(record.filename).stem or "contract"
        if payload.format == "json":
            report_data = build_json_report(record)
            encoded_name = quote(f"{stem}_review_report.json")
            return JSONResponse(
                content=report_data,
                headers={
                    "Content-Disposition": f"attachment; filename=\"review_report.json\"; filename*=UTF-8''{encoded_name}"
                },
            )

        markdown_text = build_markdown_report(record)
        encoded_name = quote(f"{stem}_review_report.md")
        return Response(
            content=markdown_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename=\"review_report.md\"; filename*=UTF-8''{encoded_name}"
            },
        )

    # 同时挂载根路径（满足 POST /review 和 POST /report 题目规范）及 /api 前缀（方便前端代理）
    app.include_router(router)
    app.include_router(router, prefix="/api")
    return app


app = create_app()
