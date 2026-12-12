from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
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

    def judge(self, rule: RuleDefinition, contract_text: str) -> LLMJudgeResult:
        return LLMJudgeResult(
            status=ReviewStatus.RISK,
            reason=f"[{AI_BADGE_TEXT}] 检测到“另行友好沟通确定”，未明确知识产权归属方。",
            quote="另行友好沟通确定",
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
    for item in items:
        for ev in item["evidences"]:
            sliced = content[ev["start"] : ev["end"]]
            assert sliced == ev["text"], (
                f"偏移错位: rule={item['rule_id']} [{ev['start']}:{ev['end']}] "
                f"expected={ev['text']!r} got={sliced!r}"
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


def test_penalty_threshold_boundary_cases(test_env):
    client, _, _ = test_env

    # 刚好 30% 不算超过 30%，应为通过
    resp_30 = client.post(
        "/review",
        json={"filename": "b30.txt", "content": "若违约，违约金为合同总额的30%。"},
    )
    by_id_30 = {i["rule_id"]: i for i in resp_30.json()["items"]}
    assert by_id_30["rule_penalty_rate"]["current_status"] == "pass"

    # 30.5% 超过 30%，应为风险
    resp_305 = client.post(
        "/review",
        json={"filename": "b305.txt", "content": "违约方支付合同总额30.5%的违约金。"},
    )
    by_id_305 = {i["rule_id"]: i for i in resp_305.json()["items"]}
    assert by_id_305["rule_penalty_rate"]["current_status"] == "risk"

    # 全文未提及违约金，应为需人工确认
    resp_absent = client.post(
        "/review",
        json={"filename": "absent.txt", "content": "甲乙双方友好合作，按时交付。"},
    )
    by_id_absent = {i["rule_id"]: i for i in resp_absent.json()["items"]}
    assert by_id_absent["rule_penalty_rate"]["current_status"] == "manual_review"

    # 多处违约金条款中只要有一处超过 30%，即判风险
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
    # 写入新规则并确保 mtime 变化触发热加载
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

    # 第一次人工修改：risk -> not_applicable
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

    # 第二次人工修改：not_applicable -> risk（验证原值记录为上一次状态而非机审初值）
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

    # 验证直接重开 SQLite 数据库文件仍能读取审计记录
    reopened_db = ReviewDatabase(db_path)
    logs = reopened_db.get_audit_logs(review_id)
    assert len(logs) == 2
    assert logs[0].reviewer == "法务-张敏"
    assert logs[1].reviewer == "法务总监-李明"

    # 导出 Markdown 报告并校验审计段
    md_resp = client.post("/report", json={"review_id": review_id, "format": "markdown"})
    assert md_resp.status_code == 200
    md_text = md_resp.text
    assert "## 三、人工复核审计记录" in md_text
    assert "法务-张敏" in md_text
    assert "法务总监-李明" in md_text
    assert "退回业务重新谈判" in md_text

    # 导出 JSON 报告并校验结构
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
