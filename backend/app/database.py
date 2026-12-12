from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional
from uuid import uuid4

from .models import (
    AuditLogEntry,
    Evidence,
    ReviewItem,
    ReviewRecord,
    ReviewStatus,
    ReviewSummary,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def compute_summary(items: list[ReviewItem]) -> ReviewSummary:
    counts = {
        ReviewStatus.PASS: 0,
        ReviewStatus.RISK: 0,
        ReviewStatus.MANUAL_REVIEW: 0,
        ReviewStatus.NOT_APPLICABLE: 0,
    }
    for item in items:
        counts[item.current_status] = counts.get(item.current_status, 0) + 1
    return ReviewSummary(
        total=len(items),
        pass_count=counts[ReviewStatus.PASS],
        risk_count=counts[ReviewStatus.RISK],
        manual_review_count=counts[ReviewStatus.MANUAL_REVIEW],
        not_applicable_count=counts[ReviewStatus.NOT_APPLICABLE],
    )


class ReviewDatabase:
    """SQLite 存储层：持久化审查快照、逐条规则状态以及完整的人工修改审计日志。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS reviews (
                    review_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    content TEXT NOT NULL,
                    use_llm INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS review_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    review_id TEXT NOT NULL,
                    sort_order INTEGER NOT NULL,
                    rule_id TEXT NOT NULL,
                    rule_name TEXT NOT NULL,
                    rule_description TEXT NOT NULL DEFAULT '',
                    operator TEXT NOT NULL,
                    system_status TEXT NOT NULL,
                    current_status TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    evidences_json TEXT NOT NULL DEFAULT '[]',
                    ai_assisted INTEGER NOT NULL DEFAULT 0,
                    ai_badge TEXT,
                    comment TEXT NOT NULL DEFAULT '',
                    updated_by TEXT,
                    updated_at TEXT,
                    UNIQUE(review_id, rule_id),
                    FOREIGN KEY (review_id) REFERENCES reviews(review_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    review_id TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    rule_name TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    operated_at TEXT NOT NULL,
                    field TEXT NOT NULL DEFAULT 'status',
                    old_value TEXT NOT NULL,
                    new_value TEXT NOT NULL,
                    comment TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (review_id) REFERENCES reviews(review_id) ON DELETE CASCADE
                );
                """
            )

    def create_review(
        self,
        filename: str,
        content: str,
        items: list[ReviewItem],
        use_llm: bool = False,
    ) -> ReviewRecord:
        review_id = uuid4().hex[:12]
        created_at = utc_now_iso()

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO reviews (review_id, filename, content, use_llm, created_at) VALUES (?, ?, ?, ?, ?)",
                (review_id, filename, content, int(use_llm), created_at),
            )
            for idx, item in enumerate(items):
                conn.execute(
                    """
                    INSERT INTO review_items (
                        review_id, sort_order, rule_id, rule_name, rule_description,
                        operator, system_status, current_status, reason, evidences_json,
                        ai_assisted, ai_badge, comment, updated_by, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review_id,
                        idx,
                        item.rule_id,
                        item.rule_name,
                        item.rule_description,
                        item.operator,
                        item.system_status.value,
                        item.current_status.value,
                        item.reason,
                        json.dumps([ev.model_dump() for ev in item.evidences], ensure_ascii=False),
                        int(item.ai_assisted),
                        item.ai_badge,
                        item.comment,
                        item.updated_by,
                        item.updated_at,
                    ),
                )

        return ReviewRecord(
            review_id=review_id,
            filename=filename,
            content=content,
            created_at=created_at,
            use_llm=use_llm,
            summary=compute_summary(items),
            items=items,
            audit_logs=[],
        )

    def get_review(self, review_id: str) -> Optional[ReviewRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reviews WHERE review_id = ?",
                (review_id,),
            ).fetchone()
            if row is None:
                return None

            item_rows = conn.execute(
                "SELECT * FROM review_items WHERE review_id = ? ORDER BY sort_order ASC",
                (review_id,),
            ).fetchall()
            audit_rows = conn.execute(
                "SELECT * FROM audit_logs WHERE review_id = ? ORDER BY id ASC",
                (review_id,),
            ).fetchall()

        items = [self._row_to_item(r) for r in item_rows]
        audits = [self._row_to_audit(r) for r in audit_rows]
        return ReviewRecord(
            review_id=row["review_id"],
            filename=row["filename"],
            content=row["content"],
            created_at=row["created_at"],
            use_llm=bool(row["use_llm"]),
            summary=compute_summary(items),
            items=items,
            audit_logs=audits,
        )

    def list_reviews(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.review_id, r.filename, r.created_at, r.use_llm,
                       (SELECT COUNT(*) FROM audit_logs a WHERE a.review_id = r.review_id) AS audit_count
                FROM reviews r
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_item_status(
        self,
        review_id: str,
        rule_id: str,
        new_status: ReviewStatus,
        reviewer: str,
        comment: str = "",
    ) -> tuple[ReviewItem, Optional[AuditLogEntry], ReviewSummary]:
        operated_at = utc_now_iso()
        clean_reviewer = reviewer.strip()
        clean_comment = comment.strip()

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM review_items WHERE review_id = ? AND rule_id = ?",
                (review_id, rule_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"未找到审查记录 {review_id} 中的规则 {rule_id}")

            old_status = row["current_status"]
            old_comment = row["comment"]

            conn.execute(
                """
                UPDATE review_items
                SET current_status = ?, comment = ?, updated_by = ?, updated_at = ?
                WHERE review_id = ? AND rule_id = ?
                """,
                (
                    new_status.value,
                    clean_comment,
                    clean_reviewer,
                    operated_at,
                    review_id,
                    rule_id,
                ),
            )

            audit_entry: Optional[AuditLogEntry] = None
            if old_status != new_status.value or old_comment != clean_comment:
                field_name = "status" if old_status != new_status.value else "comment"
                old_val = old_status if field_name == "status" else (old_comment or "(空)")
                new_val = new_status.value if field_name == "status" else (clean_comment or "(空)")
                cur = conn.execute(
                    """
                    INSERT INTO audit_logs (
                        review_id, rule_id, rule_name, reviewer, operated_at,
                        field, old_value, new_value, comment
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review_id,
                        rule_id,
                        row["rule_name"],
                        clean_reviewer,
                        operated_at,
                        field_name,
                        old_val,
                        new_val,
                        clean_comment,
                    ),
                )
                audit_entry = AuditLogEntry(
                    id=int(cur.lastrowid),
                    review_id=review_id,
                    rule_id=rule_id,
                    rule_name=row["rule_name"],
                    reviewer=clean_reviewer,
                    operated_at=operated_at,
                    field=field_name,
                    old_value=old_val,
                    new_value=new_val,
                    comment=clean_comment,
                )

            updated_row = conn.execute(
                "SELECT * FROM review_items WHERE review_id = ? AND rule_id = ?",
                (review_id, rule_id),
            ).fetchone()
            all_rows = conn.execute(
                "SELECT * FROM review_items WHERE review_id = ? ORDER BY sort_order ASC",
                (review_id,),
            ).fetchall()

        updated_item = self._row_to_item(updated_row)
        summary = compute_summary([self._row_to_item(r) for r in all_rows])
        return updated_item, audit_entry, summary

    def get_audit_logs(self, review_id: str) -> list[AuditLogEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE review_id = ? ORDER BY id ASC",
                (review_id,),
            ).fetchall()
        return [self._row_to_audit(r) for r in rows]

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> ReviewItem:
        evidences_raw = json.loads(row["evidences_json"] or "[]")
        return ReviewItem(
            rule_id=row["rule_id"],
            rule_name=row["rule_name"],
            rule_description=row["rule_description"],
            operator=row["operator"],
            system_status=ReviewStatus(row["system_status"]),
            current_status=ReviewStatus(row["current_status"]),
            reason=row["reason"],
            evidences=[Evidence(**ev) for ev in evidences_raw],
            ai_assisted=bool(row["ai_assisted"]),
            ai_badge=row["ai_badge"],
            comment=row["comment"] or "",
            updated_by=row["updated_by"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_audit(row: sqlite3.Row) -> AuditLogEntry:
        return AuditLogEntry(
            id=int(row["id"]),
            review_id=row["review_id"],
            rule_id=row["rule_id"],
            rule_name=row["rule_name"],
            reviewer=row["reviewer"],
            operated_at=row["operated_at"],
            field=row["field"],
            old_value=row["old_value"],
            new_value=row["new_value"],
            comment=row["comment"] or "",
        )
