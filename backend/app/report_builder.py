from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .models import ReviewRecord, STATUS_LABELS


def _label(status_value: str) -> str:
    return STATUS_LABELS.get(status_value, status_value)


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").strip()


def build_json_report(record: ReviewRecord) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    return {
        "report_meta": {
            "review_id": record.review_id,
            "filename": record.filename,
            "reviewed_at": record.created_at,
            "report_generated_at": generated_at,
            "llm_fallback_enabled": record.use_llm,
        },
        "summary": {
            "total": record.summary.total,
            "pass": record.summary.pass_count,
            "risk": record.summary.risk_count,
            "manual_review": record.summary.manual_review_count,
            "not_applicable": record.summary.not_applicable_count,
        },
        "items": [
            {
                "rule_id": item.rule_id,
                "rule_name": item.rule_name,
                "operator": item.operator,
                "system_status": item.system_status.value,
                "system_status_label": _label(item.system_status.value),
                "final_status": item.current_status.value,
                "final_status_label": _label(item.current_status.value),
                "ai_assisted": item.ai_assisted,
                "ai_badge": item.ai_badge,
                "reason": item.reason,
                "comment": item.comment,
                "updated_by": item.updated_by,
                "updated_at": item.updated_at,
                "evidences": [ev.model_dump() for ev in item.evidences],
            }
            for item in record.items
        ],
        "audit_trail": [
            {
                "id": log.id,
                "operated_at": log.operated_at,
                "reviewer": log.reviewer,
                "rule_id": log.rule_id,
                "rule_name": log.rule_name,
                "field": log.field,
                "old_value": log.old_value,
                "old_value_label": _label(log.old_value) if log.field == "status" else log.old_value,
                "new_value": log.new_value,
                "new_value_label": _label(log.new_value) if log.field == "status" else log.new_value,
                "comment": log.comment,
            }
            for log in record.audit_logs
        ],
    }


def build_markdown_report(record: ReviewRecord) -> str:
    generated_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    lines: list[str] = [
        f"# 合同初审报告 — {record.filename}",
        "",
        "## 一、审查概况",
        "",
        f"- **审查编号**：`{record.review_id}`",
        f"- **合同文件**：{record.filename}",
        f"- **机审时间**：{record.created_at}",
        f"- **报告生成时间**：{generated_at}",
        f"- **LLM 兜底算子**：{'已开启' if record.use_llm else '未开启'}",
        "",
        "| 总规则数 | 通过 | 风险 | 需人工确认 | 不适用 |",
        "| :---: | :---: | :---: | :---: | :---: |",
        (
            f"| {record.summary.total} | {record.summary.pass_count} | "
            f"{record.summary.risk_count} | {record.summary.manual_review_count} | "
            f"{record.summary.not_applicable_count} |"
        ),
        "",
        "## 二、逐条审查结果",
        "",
    ]

    for idx, item in enumerate(record.items, start=1):
        final_label = _label(item.current_status.value)
        sys_label = _label(item.system_status.value)
        ai_tag = f" `{item.ai_badge}`" if item.ai_assisted and item.ai_badge else ""
        lines.append(f"### {idx}. {item.rule_name}（最终结论：{final_label}）{ai_tag}")
        lines.append("")
        lines.append(f"- **规则 ID**：`{item.rule_id}`（算子：`{item.operator}`）")
        lines.append(f"- **系统初判**：{sys_label}")
        lines.append(f"- **最终结论**：{final_label}")
        lines.append(f"- **判定说明**：{item.reason}")
        if item.comment:
            lines.append(f"- **人工备注**：{item.comment}")
        if item.updated_by:
            lines.append(f"- **最后复核人**：{item.updated_by}（{item.updated_at}）")

        if item.evidences:
            lines.append("- **原文命中证据**：")
            for ev in item.evidences:
                lines.append(
                    f"  - 偏移 `[{ev.start}, {ev.end})`：`{_escape_md_cell(ev.text)}` — 上下文：\"{_escape_md_cell(ev.snippet)}\""
                )
        else:
            lines.append("- **原文命中证据**：无直接原文命中")
        lines.append("")

    lines.extend(
        [
            "## 三、人工复核审计记录",
            "",
        ]
    )

    if not record.audit_logs:
        lines.append("> 本次审查尚未发生人工修改记录。")
    else:
        lines.extend(
            [
                "| 序号 | 操作时间 | 操作人 | 规则名称 | 修改项 | 原值 | 新值 | 备注 |",
                "| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
            ]
        )
        for idx, log in enumerate(record.audit_logs, start=1):
            old_disp = _label(log.old_value) if log.field == "status" else log.old_value
            new_disp = _label(log.new_value) if log.field == "status" else log.new_value
            field_disp = "结论状态" if log.field == "status" else "备注"
            lines.append(
                f"| {idx} | {_escape_md_cell(log.operated_at)} | {_escape_md_cell(log.reviewer)} | "
                f"{_escape_md_cell(log.rule_name)} | {field_disp} | {_escape_md_cell(old_disp)} | "
                f"{_escape_md_cell(new_disp)} | {_escape_md_cell(log.comment or '-')} |"
            )

    lines.append("")
    return "\n".join(lines)
