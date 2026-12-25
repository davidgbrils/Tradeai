"""Structured JSON logging (structlog) and redacted SQLite audit logger."""

from __future__ import annotations

import logging
from typing import Any

import structlog

from nexus.db.repositories import create_audit_log
from nexus.db.session import SessionLocal
from nexus.security.secrets import redact_dict

_logging_configured = False


def configure_logging(level: str = "INFO") -> None:
    """Configure structlog JSON rendering once for backend runtime."""
    global _logging_configured
    if _logging_configured:
        return
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", level=numeric_level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    _logging_configured = True


def get_logger(name: str = "nexus") -> Any:
    configure_logging()
    return structlog.get_logger(name)


class AuditLogger:
    """Persists security-relevant actions to SQLite audit_logs with secret redaction."""

    def __init__(self, logger_name: str = "nexus.audit") -> None:
        self._logger = get_logger(logger_name)

    def log(
        self,
        *,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        severity: str = "INFO",
        outcome: str = "OK",
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        safe_details = redact_dict(details or {})
        entry: dict[str, Any] = {
            "actor": actor,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "severity": severity.upper(),
            "outcome": outcome,
            "details": safe_details,
            "ip_address": ip_address,
        }
        self._logger.info("audit_event", **entry)

        if persist:
            db = SessionLocal()
            try:
                record = create_audit_log(
                    db,
                    actor=actor,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    severity=severity,
                    outcome=outcome,
                    details=safe_details,
                    ip_address=ip_address,
                )
                entry["audit_id"] = record.audit_id
                entry["created_at"] = record.created_at.isoformat()
            finally:
                db.close()
        return entry
