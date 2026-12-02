"""Audit logging helper with metadata sanitization and savepoint isolation."""

from __future__ import annotations

import inspect
import logging
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.database import async_session_factory
from api.core.rate_limit import get_client_ip
from api.models.audit_log import AuditLog

logger = logging.getLogger("huce_kms.audit")

SENSITIVE_KEY_FRAGMENTS: tuple[str, ...] = (
    "password",
    "passwd",
    "token",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "file_bytes",
    "raw_content",
    "document_content",
)
MAX_STRING_LENGTH = 300
MAX_LIST_ITEMS = 20
MAX_DEPTH = 4


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().strip()
    return any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        if len(value) > MAX_STRING_LENGTH:
            return value[:MAX_STRING_LENGTH] + "..."
        return value
    if depth >= MAX_DEPTH:
        return str(value)[:MAX_STRING_LENGTH]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                continue
            cleaned[key_str] = _sanitize_value(v, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        items = list(value)[:MAX_LIST_ITEMS]
        return [_sanitize_value(item, depth=depth + 1) for item in items]
    return str(value)[:MAX_STRING_LENGTH]


def sanitize_audit_metadata(extra: dict[str, Any] | None) -> dict[str, Any] | None:
    """Strip sensitive keys and truncate long values before persisting to audit_logs.metadata."""
    if extra is None:
        return None
    sanitized = _sanitize_value(extra, depth=0)
    return sanitized if isinstance(sanitized, dict) else None


def extract_request_audit_context(request: Request | None) -> tuple[str | None, str | None]:
    """Extract (client_ip, request_id) from a FastAPI Request when available."""
    if request is None:
        return None, None
    ip: str | None = None
    try:
        ip = get_client_ip(request)
    except Exception:  # noqa: BLE001
        ip = request.client.host if request.client else None
    request_id = getattr(request.state, "request_id", None) or request.headers.get("X-Request-ID")
    if request_id is not None:
        request_id = str(request_id)[:64]
    if ip is not None:
        ip = str(ip)[:45]
    return ip, request_id


async def write_audit_log(
    session: AsyncSession | None,
    *,
    action: str,
    user_id: UUID | None = None,
    target_type: str | None = None,
    target_id: str | UUID | None = None,
    extra: dict[str, Any] | None = None,
    ip: str | None = None,
    request_id: str | None = None,
    request: Request | None = None,
) -> AuditLog | None:
    """Persist an AuditLog entry safely without ever failing the caller's main operation.

    When `session` is provided, writes inside a nested SAVEPOINT (`session.begin_nested()`)
    so any DB error during audit logging rolls back only the audit insert and leaves the
    surrounding business transaction intact.
    When `session` is None (e.g. failed login paths where the main request raises), opens an
    isolated session and commits independently.
    """
    req_ip, req_id = extract_request_audit_context(request)
    effective_ip = ip if ip is not None else req_ip
    effective_request_id = request_id if request_id is not None else req_id
    sanitized_extra = sanitize_audit_metadata(extra)
    target_id_str = str(target_id)[:128] if target_id is not None else None

    entry = AuditLog(
        user_id=user_id,
        action=action[:100],
        target_type=target_type[:64] if target_type else None,
        target_id=target_id_str,
        extra=sanitized_extra,
        ip=effective_ip[:45] if effective_ip else None,
        request_id=effective_request_id[:64] if effective_request_id else None,
    )

    try:
        if session is not None:
            nested_ctx = session.begin_nested()
            if inspect.iscoroutine(nested_ctx):
                nested_ctx.close()
                session.add(entry)
                await session.flush()
            else:
                async with nested_ctx:
                    session.add(entry)
                    await session.flush()
            return entry

        async with async_session_factory() as isolated_session:
            isolated_session.add(entry)
            await isolated_session.commit()
            return entry
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to write audit log (action=%s, target=%s:%s): %s",
            action,
            target_type,
            target_id_str,
            exc,
        )
        return None
