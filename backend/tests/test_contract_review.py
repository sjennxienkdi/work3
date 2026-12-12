from __future__ import annotations

import asyncio
import io
import shutil
import time
from pathlib import Path
from typing import Optional

import httpx
import pytest
import yaml
from docx import Document
from fastapi.testclient import TestClient

from app.database import ReviewDatabase
from app.llm_fallback import AI_BADGE_TEXT, LLMFallbackJudge, LLMJudgeResult
from app.main import create_app
from app.models import ReviewStatus, RuleDefinition

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RULES_PATH = PROJECT_ROOT / "backend" / "config" / "rules.yaml"
SAMPLES_DIR = PROJECT_ROOT / "samples"


class FakeLLMJudge(LLMFallbackJudge):
    def __init__(self) -> None:
        super().__init__()
        self.mock_mode = False
        self.api_key = "fake-key-for-test"

    def judge(
        self,
        rule: RuleDefinition,
        contract_text: str,
        timeout: Optional[float] = None,
    ) -> LLMJudgeResult:
        return LLMJudgeResult(
            status=ReviewStatus.RISK,
            reason=f"[{AI_BADGE_TEXT}] 检测到“另行友好沟通确定”，未明确知识产权归属方。",
            quote="另行友好沟通确定",
            ai_assisted=True,
            badge=AI_BADGE_TEXT,
        )

    async def ajudge(
        self,
        rule: RuleDefinition,
        contract_text: str,
        timeout: Optional[float] = None,
    ) -> LLMJudgeResult:
        return self.judge(rule, contract_text, timeout=timeout)


class DelayedAsyncLLMJudge(LLMFallbackJudge):
    """用于验证多条兜底规则并发执行、不阻塞事件循环及总超时预算降级。"""

    def __init__(self, delays: dict[str, float], total_timeout: float = 5.0) -> None:
        super().__init__()
        self.mock_mode = False
        self.api_key = "fake-async-key"
        self.delays = delays
        self.total_timeout = total_timeout
        self.timeout = total_timeout

    async def ajudge(
        self,
        rule: RuleDefinition,
        contract_text: str,
        timeout: Optional[float] = None,
    ) -> LLMJudgeResult:
        delay = self.delays.get(rule.id, 0.2)
        await asyncio.sleep(delay)
        return LLMJudgeResult(
            status=ReviewStatus.RISK,
            reason=f"[{AI_BADGE_TEXT}] 异步语义判定完成（{rule.id}）。",
            quote=None,
            ai_assisted=True,
            badge=AI_BADGE_TEXT,
        )


@pytest.fixture()
def test_env(tmp_path: Path):
    rules_copy = tmp_path / "rules.yaml"
    shutil.copyfile(DEFAULT_RULES_PATH, rules_copy)
    db_path = tmp_path / "test_review.db"
    app = create_app(
        rules_path=rules_copy,
        db_path=db_path,
        samples_dir=SAMPLES_DIR,
    )
    client = TestClient(app)
    return client, rules_copy, db_path


def _assert_evidences_match_offsets(content: str, items: list[dict]) -> None:
    utf16_bytes = content.encode("utf-16-le")
    for item in items:
        for ev in item["evidences"]:
            sliced = content[ev["start"] : ev["end"]]
            assert sliced == ev["text"], (
                f"码点偏移错位: rule={item['rule_id']} [{ev['start']}:{ev['end']}] "
                f"expected={ev['text']!r} got={sliced!r}"
            )
            assert ev["utf16_start"] is not None and ev["utf16_end"] is not None
            utf16_sliced = utf16_bytes[ev["utf16_start"] * 2 : ev["utf16_end"] * 2].decode("utf-16-le")
            assert utf16_sliced == ev["text"], (
                f"UTF-16 偏移错位: rule={item['rule_id']} [{ev['utf16_start']}:{ev['utf16_end']}] "
                f"expected={ev['text']!r} got={utf16_sliced!r}"
            )


def test_sample_pass_all_rules_green(test_env):
    client, _, _ = test_env
    sample_text = (SAMPLES_DIR / "sample_pass.txt").read_text(encoding="utf-8")

    resp = client.post(
        "/review",
        json={"filename": "sample_pass.txt", "content": sample_text, "use_llm": False},
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["summary"]["total"] == 4
    assert data["summary"]["pass_count"] == 4
    assert data["summary"]["risk_count"] == 0
    assert data["summary"]["manual_review_count"] == 0
    _assert_evidences_match_offsets(data["content"], data["items"])


def test_sample_risk_exactly_two_risks_and_precise_offsets(test_env):
    client, _, _ = test_env
    sample_text = (SAMPLES_DIR / "sample_risk.txt").read_text(encoding="utf-8")

    resp = client.post(
        "/review",
        files={"file": ("sample_risk.txt", sample_text.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["summary"]["total"] == 4
    assert data["summary"]["risk_count"] == 2
    assert data["summary"]["pass_count"] == 1
    assert data["summary"]["manual_review_count"] == 1

    by_id = {item["rule_id"]: item for item in data["items"]}
    assert by_id["rule_penalty_rate"]["current_status"] == "risk"
    assert by_id["rule_unilateral_termination"]["current_status"] == "risk"
    assert by_id["rule_payment_term"]["current_status"] == "pass"
    assert by_id["rule_ip_ownership"]["current_status"] == "manual_review"
    _assert_evidences_match_offsets(data["content"], data["items"])


def test_ip_vague_clause_not_marked_pass_and_triggers_llm_fallback(tmp_path: Path, monkeypatch):
    """回归 P1：'知识产权归属由双方另行协商确定' 等模糊条款不得误判为通过，且应触发 LLM 兜底。"""
    rules_copy = tmp_path / "rules.yaml"
    shutil.copyfile(DEFAULT_RULES_PATH, rules_copy)
    db_path = tmp_path / "ip_vague.db"
    monkeypatch.setenv("LLM_MOCK_MODE", "true")

    app = create_app(
        rules_path=rules_copy,
        db_path=db_path,
        samples_dir=SAMPLES_DIR,
    )
    client = TestClient(app)

    vague_cases = [
        "第三条 知识产权归属\n知识产权归属由双方另行协商确定。",
        "项目成果的知识产权归甲方或由双方另行协商确定。",
    ]

    for idx, text in enumerate(vague_cases):
        # 关闭 LLM 时，不得判为 pass，应为 manual_review
        resp_no_llm = client.post(
            "/review",
            json={"filename": f"vague_{idx}.txt", "content": text, "use_llm": False},
        )
        assert resp_no_llm.status_code == 200
        ip_no_llm = {i["rule_id"]: i for i in resp_no_llm.json()["items"]}["rule_ip_ownership"]
        assert ip_no_llm["current_status"] == "manual_review"

        # 开启 LLM Mock 时，应成功触发兜底并标注 AI判断，需人工复核
        resp_llm = client.post(
            "/review",
            json={"filename": f"vague_llm_{idx}.txt", "content": text, "use_llm": True},
        )
        assert resp_llm.status_code == 200
        ip_llm = {i["rule_id"]: i for i in resp_llm.json()["items"]}["rule_ip_ownership"]
        assert ip_llm["ai_assisted"] is True
        assert ip_llm["ai_badge"] == AI_BADGE_TEXT
        assert ip_llm["current_status"] == "risk"
        _assert_evidences_match_offsets(resp_llm.json()["content"], resp_llm.json()["items"])

    # 明确约定归属方的条款仍应判定为 pass
    clear_text = "第一条 某事项另行协商。第三条 本项目交付成果的全部知识产权归委托方独家所有。"
    resp_clear = client.post(
        "/review",
        json={"filename": "clear_ip.txt", "content": clear_text, "use_llm": False},
    )
    ip_clear = {i["rule_id"]: i for i in resp_clear.json()["items"]}["rule_ip_ownership"]
    assert ip_clear["current_status"] == "pass"


def test_emoji_and_extended_unicode_offsets_consistency(test_env):
    """回归 P2：含 emoji 与生僻扩展汉字（非 BMP 字符）时，码点偏移与 UTF-16 偏移均保持精确。"""
    client, _, _ = test_env
    # "📌" (U+1F4CC) 和 "𠮷" (U+20BB7) 在 UTF-16 中各占 2 个码元，在 Python Unicode 中各占 1 个码点
    text = "📌合同条款𠮷：违约金比例为合同总金额的45%，且甲方有权随时单方终止本合同。"
    resp = client.post(
        "/review",
        json={"filename": "emoji_contract.txt", "content": text, "use_llm": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    _assert_evidences_match_offsets(data["content"], data["items"])

    by_id = {i["rule_id"]: i for i in data["items"]}
    penalty_ev = by_id["rule_penalty_rate"]["evidences"][0]
    # 命中点前存在 2 个非 BMP 字符（📌 和 𠮷），因此 UTF-16 偏移比码点偏移恰好大 2
    assert penalty_ev["utf16_start"] == penalty_ev["start"] + 2
    assert penalty_ev["utf16_end"] == penalty_ev["end"] + 2
    assert penalty_ev["text"] == "违约金比例为合同总金额的45%"


def test_docx_table_clauses_extracted_and_reviewed(test_env):
    """回归 P2：DOCX 表格（含合并单元格与内嵌子表格）中的条款必须完整提取并参与审查。"""
    client, _, _ = test_env

    doc = Document()
    doc.add_paragraph("技术服务合同（含表格条款）")
    doc.add_paragraph("第一条 知识产权归甲方所有。")

    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "条款类别"
    table.cell(0, 1).text = "约定内容"
    table.cell(1, 0).text = "付款计划"
    table.cell(1, 1).text = "验收合格后15个工作日内支付全部尾款"
    # 合并单元格测试：第 2 行跨 2 列，不应重复提取两次
    merged = table.cell(2, 0).merge(table.cell(2, 1))
    merged.text = "若乙方违约，应支付合同总额45%的违约金"

    # 在单元格内嵌套一个子表格测试递归提取
    nested = table.cell(1, 1).add_table(rows=1, cols=1)
    nested.cell(0, 0).text = "补充约定：甲方有权随时单方终止本协议"

    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()

    resp = client.post(
        "/review",
        files={
            "file": (
                "table_contract.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert resp.status_code == 200
    data = resp.json()

    assert "15个工作日内支付" in data["content"]
    assert "45%的违约金" in data["content"]
    assert "随时单方终止" in data["content"]
    # 验证合并单元格去重：只出现一次
    assert data["content"].count("45%的违约金") == 1

    by_id = {i["rule_id"]: i for i in data["items"]}
    assert by_id["rule_ip_ownership"]["current_status"] == "pass"
    assert by_id["rule_payment_term"]["current_status"] == "pass"
    assert by_id["rule_penalty_rate"]["current_status"] == "risk"
    assert by_id["rule_unilateral_termination"]["current_status"] == "risk"
    _assert_evidences_match_offsets(data["content"], data["items"])


def test_async_llm_fallback_concurrent_nonblocking_and_total_timeout(tmp_path: Path):
    """回归 P2：异步 LLM 兜底应并发执行、不阻塞同服务其他请求，并严格遵守整次审查总超时预算。"""
    rules_copy = tmp_path / "rules.yaml"
    shutil.copyfile(DEFAULT_RULES_PATH, rules_copy)

    # 1. 验证并发执行 + 期间 /health 不被阻塞
    concurrent_judge = DelayedAsyncLLMJudge(
        delays={
            "rule_penalty_rate": 0.25,
            "rule_ip_ownership": 0.25,
            "rule_payment_term": 0.25,
        },
        total_timeout=3.0,
    )
    app_concurrent = create_app(
        rules_path=rules_copy,
        db_path=tmp_path / "concurrent.db",
        samples_dir=SAMPLES_DIR,
        llm_judge=concurrent_judge,
    )

    async def run_concurrent_check() -> tuple[float, float, dict]:
        transport = httpx.ASGITransport(app=app_concurrent)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            t0 = time.perf_counter()
            review_task = asyncio.create_task(
                client.post(
                    "/review",
                    json={"filename": "plain.txt", "content": "甲乙双方本着平等自愿原则开展合作。", "use_llm": True},
                )
            )
            await asyncio.sleep(0.05)
            h0 = time.perf_counter()
            health_resp = await client.get("/health")
            health_elapsed = time.perf_counter() - h0
            assert health_resp.status_code == 200

            review_resp = await review_task
            total_elapsed = time.perf_counter() - t0
            assert review_resp.status_code == 200
            return total_elapsed, health_elapsed, review_resp.json()

    total_elapsed, health_elapsed, review_data = asyncio.run(run_concurrent_check())
    # 3 条各耗时 0.25s 的兜底若串行需要 >=0.75s，并发应在 0.6s 内完成
    assert total_elapsed < 0.6
    # 审查进行中 /health 必须立即响应，不被阻塞
    assert health_elapsed < 0.15
    ai_items = [i for i in review_data["items"] if i["ai_assisted"]]
    assert len(ai_items) == 3

    # 2. 验证整次审查总超时预算：快速完成的保留 AI 结果，超时任务取消并安全降级
    timeout_judge = DelayedAsyncLLMJudge(
        delays={
            "rule_penalty_rate": 0.05,
            "rule_ip_ownership": 2.0,
            "rule_payment_term": 2.0,
        },
        total_timeout=0.2,
    )
    app_timeout = create_app(
        rules_path=rules_copy,
        db_path=tmp_path / "timeout.db",
        samples_dir=SAMPLES_DIR,
        llm_judge=timeout_judge,
    )

    async def run_timeout_check() -> tuple[float, dict]:
        transport = httpx.ASGITransport(app=app_timeout)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            t0 = time.perf_counter()
            resp = await client.post(
                "/review",
                json={"filename": "slow.txt", "content": "甲乙双方开展普通业务合作。", "use_llm": True},
            )
            elapsed = time.perf_counter() - t0
            assert resp.status_code == 200
            return elapsed, resp.json()

    elapsed, timeout_data = asyncio.run(run_timeout_check())
    assert elapsed < 0.8
    by_id = {i["rule_id"]: i for i in timeout_data["items"]}
    assert by_id["rule_penalty_rate"]["ai_assisted"] is True
    assert by_id["rule_ip_ownership"]["ai_assisted"] is False
    assert by_id["rule_ip_ownership"]["current_status"] == "manual_review"
    assert "总超时预算" in by_id["rule_ip_ownership"]["reason"]


def test_penalty_threshold_boundary_cases(test_env):
    client, _, _ = test_env

    resp_30 = client.post(
        "/review",
        json={"filename": "b30.txt", "content": "若违约，违约金为合同总额的30%。"},
    )
    by_id_30 = {i["rule_id"]: i for i in resp_30.json()["items"]}
    assert by_id_30["rule_penalty_rate"]["current_status"] == "pass"

    resp_305 = client.post(
        "/review",
        json={"filename": "b305.txt", "content": "违约方支付合同总额30.5%的违约金。"},
    )
    by_id_305 = {i["rule_id"]: i for i in resp_305.json()["items"]}
    assert by_id_305["rule_penalty_rate"]["current_status"] == "risk"

    resp_absent = client.post(
        "/review",
        json={"filename": "absent.txt", "content": "甲乙双方友好合作，按时交付。"},
    )
    by_id_absent = {i["rule_id"]: i for i in resp_absent.json()["items"]}
    assert by_id_absent["rule_penalty_rate"]["current_status"] == "manual_review"

    resp_multi = client.post(
        "/review",
        json={
            "filename": "multi.txt",
            "content": "一般违约支付合同总额10%的违约金；严重违约支付合同总额35%的违约金。",
        },
    )
    by_id_multi = {i["rule_id"]: i for i in resp_multi.json()["items"]}
    assert by_id_multi["rule_penalty_rate"]["current_status"] == "risk"


def test_dynamic_add_rule_without_code_change(test_env):
    client, rules_copy, _ = test_env

    raw = yaml.safe_load(rules_copy.read_text(encoding="utf-8"))
    raw["rules"].append(
        {
            "id": "rule_confidentiality",
            "name": "是否包含保密条款",
            "description": "检查合同是否约定保密义务",
            "operator": "keyword",
            "keywords": ["保密义务", "商业秘密"],
            "match_mode": "any",
            "on_match": "pass",
            "on_not_match": "risk",
            "llm_fallback": False,
        }
    )
    rules_copy.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    resp = client.post(
        "/review",
        json={"filename": "nda.txt", "content": "双方对商业秘密负有保密义务。"},
    )
    assert resp.status_code == 200
    items = {i["rule_id"]: i for i in resp.json()["items"]}
    assert "rule_confidentiality" in items
    assert items["rule_confidentiality"]["current_status"] == "pass"
    assert len(items["rule_confidentiality"]["evidences"]) == 2


def test_gbk_file_upload_decoding(test_env):
    client, _, _ = test_env
    text = "本合同明确约定知识产权归甲方所有，付款期限为10日内支付。"
    resp = client.post(
        "/review",
        files={"file": ("gbk_contract.txt", text.encode("gbk"), "text/plain")},
    )
    assert resp.status_code == 200
    assert "知识产权归甲方所有" in resp.json()["content"]


def test_manual_override_audit_persistence_and_report_export(test_env):
    client, _, db_path = test_env
    sample_text = (SAMPLES_DIR / "sample_risk.txt").read_text(encoding="utf-8")
    review = client.post(
        "/review",
        json={"filename": "sample_risk.txt", "content": sample_text},
    ).json()
    review_id = review["review_id"]

    p1 = client.patch(
        f"/reviews/{review_id}/items/rule_penalty_rate",
        json={
            "status": "not_applicable",
            "reviewer": "法务-张敏",
            "comment": "该类定制采购适用特殊约定，不适用30%上限",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["audit_log"]["old_value"] == "risk"
    assert p1.json()["audit_log"]["new_value"] == "not_applicable"

    p2 = client.patch(
        f"/reviews/{review_id}/items/rule_penalty_rate",
        json={
            "status": "risk",
            "reviewer": "法务总监-李明",
            "comment": "复核后仍认为45%过高，退回业务重新谈判",
        },
    )
    assert p2.status_code == 200
    assert p2.json()["audit_log"]["old_value"] == "not_applicable"
    assert p2.json()["audit_log"]["new_value"] == "risk"

    reopened_db = ReviewDatabase(db_path)
    logs = reopened_db.get_audit_logs(review_id)
    assert len(logs) == 2
    assert logs[0].reviewer == "法务-张敏"
    assert logs[1].reviewer == "法务总监-李明"

    md_resp = client.post("/report", json={"review_id": review_id, "format": "markdown"})
    assert md_resp.status_code == 200
    md_text = md_resp.text
    assert "## 三、人工复核审计记录" in md_text
    assert "法务-张敏" in md_text
    assert "法务总监-李明" in md_text
    assert "退回业务重新谈判" in md_text

    json_resp = client.post("/report", json={"review_id": review_id, "format": "json"})
    assert json_resp.status_code == 200
    report_json = json_resp.json()
    assert report_json["report_meta"]["review_id"] == review_id
    assert len(report_json["audit_trail"]) == 2
    assert report_json["audit_trail"][1]["old_value"] == "not_applicable"


def test_llm_fallback_marks_ai_badge_and_verifies_quote_offset(tmp_path: Path):
    rules_copy = tmp_path / "rules.yaml"
    shutil.copyfile(DEFAULT_RULES_PATH, rules_copy)
    db_path = tmp_path / "llm_test.db"

    app = create_app(
        rules_path=rules_copy,
        db_path=db_path,
        samples_dir=SAMPLES_DIR,
        llm_judge=FakeLLMJudge(),
    )
    client = TestClient(app)

    sample_text = (SAMPLES_DIR / "sample_risk.txt").read_text(encoding="utf-8")
    resp = client.post(
        "/review",
        json={"filename": "sample_risk.txt", "content": sample_text, "use_llm": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    by_id = {i["rule_id"]: i for i in data["items"]}

    ip_item = by_id["rule_ip_ownership"]
    assert ip_item["ai_assisted"] is True
    assert ip_item["ai_badge"] == AI_BADGE_TEXT
    assert ip_item["current_status"] == "risk"
    assert len(ip_item["evidences"]) == 1
    ev = ip_item["evidences"][0]
    assert data["content"][ev["start"] : ev["end"]] == "另行友好沟通确定"
    _assert_evidences_match_offsets(data["content"], data["items"])


def test_frontend_llm_config_override_and_connection_test(test_env):
    """验证前端透传 llm_config（JSON 与 multipart 两种方式）及 /llm/test 连通性校验，且绝不落盘/回显 API Key。"""
    client, _, _ = test_env

    # 1. /llm/test 离线 Mock 模式测试
    mock_test = client.post("/llm/test", json={"mock_mode": True})
    assert mock_test.status_code == 200
    assert mock_test.json()["ok"] is True
    assert mock_test.json()["mode"] == "mock"

    # 2. /llm/test 非法 Base URL 应返回 400
    bad_url = client.post(
        "/llm/test",
        json={"api_key": "sk-secret-test", "base_url": "ftp://invalid.example/v1", "mock_mode": False},
    )
    assert bad_url.status_code == 400

    # 3. 通过 JSON 请求透传前端配置的 mock_mode=True，无需服务端环境变量即可触发 AI 兜底
    sample_text = (SAMPLES_DIR / "sample_risk.txt").read_text(encoding="utf-8")
    resp_json = client.post(
        "/review",
        json={
            "filename": "sample_risk.txt",
            "content": sample_text,
            "use_llm": True,
            "llm_config": {"mock_mode": True, "api_key": "sk-never-persist-12345"},
        },
    )
    assert resp_json.status_code == 200
    data = resp_json.json()
    ip_item = {i["rule_id"]: i for i in data["items"]}["rule_ip_ownership"]
    assert ip_item["ai_assisted"] is True
    assert ip_item["ai_badge"] == AI_BADGE_TEXT
    assert "sk-never-persist-12345" not in resp_json.text

    # 导出报告中也绝不包含前端透传的 API Key
    md_report = client.post("/report", json={"review_id": data["review_id"], "format": "markdown"})
    assert md_report.status_code == 200
    assert "sk-never-persist-12345" not in md_report.text

    # 4. 通过 multipart 文件上传透传 llm_config
    resp_file = client.post(
        "/review",
        data={"use_llm": "true", "llm_config": '{"mock_mode": true}'},
        files={"file": ("sample_risk.txt", sample_text.encode("utf-8"), "text/plain")},
    )
    assert resp_file.status_code == 200
    ip_file = {i["rule_id"]: i for i in resp_file.json()["items"]}["rule_ip_ownership"]
    assert ip_file["ai_assisted"] is True

