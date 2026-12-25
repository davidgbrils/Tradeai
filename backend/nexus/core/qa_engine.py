"""QA Engine for runtime health assertions and persisted qa_reports."""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from nexus.config import get_settings
from nexus.db.models import Base, QAReportModel
from nexus.db.repositories import list_qa_reports, save_qa_report
from nexus.db.session import SessionLocal, check_db_health, get_engine

REQUIRED_TABLES: frozenset[str] = frozenset(Base.metadata.tables.keys())


class QAEngine:
    """Executes deterministic DB/runtime checks and persists QA reports."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def run_runtime_health_checks(self, *, persist: bool = True) -> dict[str, Any]:
        settings = get_settings()
        engine = self._engine if self._engine is not None else get_engine()
        findings: list[dict[str, Any]] = []

        def record_check(name: str, passed: bool, detail: str) -> None:
            findings.append({"check": name, "passed": passed, "detail": detail})

        # 1. SQLite WAL / FK / quick_check
        try:
            db_health = check_db_health(engine)
            record_check(
                "sqlite_integrity",
                bool(db_health["ok"]),
                f"integrity={db_health['integrity']}",
            )
            record_check(
                "sqlite_wal_mode",
                db_health["journal_mode"] == "wal",
                f"journal_mode={db_health['journal_mode']}",
            )
            record_check(
                "sqlite_foreign_keys",
                bool(db_health["foreign_keys"]),
                f"foreign_keys={db_health['foreign_keys']}",
            )
        except Exception as exc:
            record_check("sqlite_integrity", False, f"error={exc}")

        # 2. All 33 tables present
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table';")
                ).fetchall()
            present = {str(row[0]) for row in rows}
            missing = sorted(REQUIRED_TABLES - present)
            record_check(
                "schema_required_tables",
                len(missing) == 0,
                f"present={len(REQUIRED_TABLES) - len(missing)}/{len(REQUIRED_TABLES)}"
                + (f" missing={missing}" if missing else ""),
            )
        except Exception as exc:
            record_check("schema_required_tables", False, f"error={exc}")

        # 3. Safety locks default check
        record_check(
            "live_modes_locked",
            settings.is_cent_locked and settings.is_standard_locked,
            f"cent_locked={settings.is_cent_locked}, standard_locked={settings.is_standard_locked}",
        )

        # 4. Data directory writability
        try:
            settings.ensure_data_dirs()
            writable = os.access(settings.resolved_db_path.parent, os.W_OK)
            record_check("data_dir_writable", writable, str(settings.resolved_db_path.parent))
        except Exception as exc:
            record_check("data_dir_writable", False, f"error={exc}")

        checks_total = len(findings)
        checks_passed = sum(1 for item in findings if item["passed"])
        checks_failed = checks_total - checks_passed
        status = "PASS" if checks_failed == 0 else "FAIL"
        summary = f"Runtime health checks: {checks_passed}/{checks_total} passed."

        result: dict[str, Any] = {
            "suite_name": "runtime_health",
            "status": status,
            "checks_total": checks_total,
            "checks_passed": checks_passed,
            "checks_failed": checks_failed,
            "findings": findings,
            "summary": summary,
        }

        if persist:
            db = SessionLocal()
            try:
                report = save_qa_report(
                    db,
                    suite_name="runtime_health",
                    status=status,
                    checks_total=checks_total,
                    checks_passed=checks_passed,
                    checks_failed=checks_failed,
                    findings=findings,
                    summary=summary,
                )
                result["report_id"] = report.report_id
                result["created_at"] = report.created_at.isoformat()
            finally:
                db.close()

        return result

    def save_report(
        self,
        db: Session,
        *,
        suite_name: str,
        status: str,
        findings: list[dict[str, Any]],
        summary: str,
    ) -> QAReportModel:
        total = len(findings)
        passed = sum(1 for item in findings if item.get("passed"))
        failed = total - passed
        return save_qa_report(
            db,
            suite_name=suite_name,
            status=status,
            checks_total=total,
            checks_passed=passed,
            checks_failed=failed,
            findings=findings,
            summary=summary,
        )

    def get_reports(
        self,
        db: Session,
        *,
        suite_name: str | None = None,
        limit: int = 50,
    ) -> list[QAReportModel]:
        return list_qa_reports(db, suite_name=suite_name, limit=limit)
