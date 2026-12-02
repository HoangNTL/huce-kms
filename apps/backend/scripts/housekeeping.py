"""Lightweight operational housekeeping script for HUCE-KMS.

Default mode is DRY-RUN (no files or DB rows are modified). Pass --apply to execute deletions.

Tasks:
  1. Clean expired or revoked rows in `refresh_tokens` older than --token-grace-days (default 7).
  2. Clean ingested crawler artifact directories under `data/crawled/sessions/` and
     `data/crawled/pages/` older than --crawl-days (default 14), strictly protecting
     IN_PROGRESS/INTERRUPTED/PENDING sessions and `data/crawled/crawl-queue/`.
  3. Report (read-only, never deletes) `apps/backend/logs/` total size and rotated file count.

Usage (run from apps/backend):
    uv run python -m scripts.housekeeping
    uv run python -m scripts.housekeeping --apply
    uv run python -m scripts.housekeeping --token-grace-days 7 --crawl-days 14 --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.constants.enums import CrawlSessionStatus
from api.core.config import settings
from api.core.database import async_session_factory
from api.core.logging import LOGS_DIR
from api.models.audit_log import AuditLog
from api.models.crawl_session import CrawlSession, CrawlSessionItem
from api.models.refresh_token import RefreshToken

logger = logging.getLogger("huce_kms.scripts.housekeeping")

DEFAULT_TOKEN_GRACE_DAYS = 7
DEFAULT_CRAWL_DAYS = 14
DEFAULT_AUDIT_DAYS = 0
PROTECTED_SESSION_STATUSES = frozenset(
    {
        CrawlSessionStatus.PENDING,
        CrawlSessionStatus.IN_PROGRESS,
        CrawlSessionStatus.INTERRUPTED,
    }
)


@dataclass
class TargetDirInfo:
    path: str
    kind: str  # "session" | "page"
    file_count: int
    size_bytes: int


@dataclass
class LogsReport:
    logs_dir: str
    exists: bool
    total_files: int = 0
    rotated_files: int = 0
    total_bytes: int = 0


@dataclass
class HousekeepingReport:
    mode: str  # "dry-run" | "apply"
    token_grace_days: int
    crawl_days: int
    audit_days: int = DEFAULT_AUDIT_DAYS
    refresh_tokens_matched: int = 0
    refresh_tokens_deleted: int = 0
    audit_logs_matched: int = 0
    audit_logs_deleted: int = 0
    crawl_dirs_matched: list[TargetDirInfo] = field(default_factory=list)
    crawl_dirs_deleted: int = 0
    crawl_files_reclaimed: int = 0
    crawl_bytes_reclaimed: int = 0
    logs: LogsReport = field(default_factory=lambda: LogsReport(logs_dir="", exists=False))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_safe_child_dir(parent_dir: Path, child_name: str) -> Path | None:
    """Validate that `parent_dir / child_name` is a real, non-symlink direct child under `parent_dir`."""
    if not child_name or child_name in {".", ".."}:
        return None
    if "/" in child_name or "\\" in child_name:
        return None
    if child_name == "crawl-queue":
        return None

    parent_resolved = parent_dir.resolve()
    raw_candidate = parent_dir / child_name
    if raw_candidate.is_symlink() or not raw_candidate.exists() or not raw_candidate.is_dir():
        return None

    resolved_candidate = raw_candidate.resolve()
    if resolved_candidate == parent_resolved:
        return None
    if not resolved_candidate.is_relative_to(parent_resolved):
        return None

    return resolved_candidate


def compute_dir_stats(directory: Path) -> tuple[int, int]:
    """Return (file_count, total_size_bytes) recursively for `directory`."""
    file_count = 0
    total_bytes = 0
    for item in directory.rglob("*"):
        if item.is_file() and not item.is_symlink():
            file_count += 1
            try:
                total_bytes += item.stat().st_size
            except OSError:
                pass
    return file_count, total_bytes


def inspect_logs_dir(logs_dir: Path) -> LogsReport:
    """Inspect logs directory without modifying or deleting any file."""
    resolved = logs_dir.resolve()
    if not resolved.exists() or not resolved.is_dir():
        return LogsReport(logs_dir=str(resolved), exists=False)

    total_files = 0
    rotated_files = 0
    total_bytes = 0
    for entry in resolved.rglob("*"):
        if not entry.is_file() or entry.is_symlink():
            continue
        total_files += 1
        try:
            total_bytes += entry.stat().st_size
        except OSError:
            pass
        # Rotated logs typically look like `app.log.1`, `app.log.2026-11-01`, or `*.gz`
        name = entry.name
        if ".log." in name or name.endswith(".gz"):
            rotated_files += 1

    return LogsReport(
        logs_dir=str(resolved),
        exists=True,
        total_files=total_files,
        rotated_files=rotated_files,
        total_bytes=total_bytes,
    )


async def clean_refresh_tokens(
    session: AsyncSession,
    *,
    token_grace_days: int,
    apply: bool,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Count (and optionally delete) expired or revoked refresh tokens past the grace period.

    Returns (matched_count, deleted_count).
    """
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(days=token_grace_days)

    condition = or_(
        RefreshToken.expires_at < cutoff,
        and_(
            RefreshToken.is_revoked.is_(True),
            RefreshToken.updated_at < cutoff,
        ),
    )

    count_stmt = select(func.count(RefreshToken.id)).where(condition)
    matched = int((await session.execute(count_stmt)).scalar_one() or 0)

    if not apply or matched == 0:
        return matched, 0

    del_stmt = delete(RefreshToken).where(condition)
    result = await session.execute(del_stmt)
    await session.commit()
    deleted = int(getattr(result, "rowcount", matched) or 0)
    return matched, deleted


async def find_cleanable_crawl_dirs(
    session: AsyncSession,
    *,
    crawler_data_dir: Path,
    crawl_days: int,
    now: datetime | None = None,
) -> list[TargetDirInfo]:
    """Identify ingested crawler session/page directories older than `crawl_days` safe to delete.

    Strictly protects:
      - `crawl-queue/` (never touched)
      - Any PENDING, IN_PROGRESS, or INTERRUPTED crawl session and its page artifacts
      - Any page_hash that still has an un-ingested or recent CrawlSessionItem
    """
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(days=crawl_days)

    sessions_stmt = select(
        CrawlSession.id,
        CrawlSession.session_id_str,
        CrawlSession.status,
        CrawlSession.started_at,
        CrawlSession.completed_at,
    )
    session_rows = (await session.execute(sessions_stmt)).all()

    items_stmt = select(
        CrawlSessionItem.session_id,
        CrawlSessionItem.page_hash,
        CrawlSessionItem.is_ingested,
        CrawlSessionItem.ingested_at,
        CrawlSessionItem.updated_at,
    )
    item_rows = (await session.execute(items_stmt)).all()

    items_by_session: dict[Any, list[Any]] = {}
    for item in item_rows:
        items_by_session.setdefault(item.session_id, []).append(item)

    session_status_map: dict[Any, int] = {}
    session_ref_time_map: dict[Any, datetime] = {}
    for sess in session_rows:
        session_status_map[sess.id] = int(sess.status)
        session_ref_time_map[sess.id] = sess.completed_at or sess.started_at

    # 1. Determine protected page hashes (must never be deleted)
    protected_page_hashes: set[str] = set()
    eligible_page_hashes: set[str] = set()

    for item in item_rows:
        page_hash = (item.page_hash or "").strip()
        if not page_hash:
            continue
        parent_status = session_status_map.get(item.session_id)
        item_time = item.ingested_at or item.updated_at or session_ref_time_map.get(item.session_id)
        if (
            parent_status in PROTECTED_SESSION_STATUSES
            or not item.is_ingested
            or item_time is None
            or item_time >= cutoff
        ):
            protected_page_hashes.add(page_hash)
        else:
            eligible_page_hashes.add(page_hash)

    eligible_page_hashes -= protected_page_hashes

    targets: list[TargetDirInfo] = []
    sessions_root = crawler_data_dir / "sessions"
    pages_root = crawler_data_dir / "pages"

    # 2. Eligible session directories: non-active, older than cutoff, and all items ingested
    for sess in session_rows:
        if int(sess.status) in PROTECTED_SESSION_STATUSES:
            continue
        ref_time = sess.completed_at or sess.started_at
        if ref_time is None or ref_time >= cutoff:
            continue
        sess_items = items_by_session.get(sess.id, [])
        if not sess_items or not all(it.is_ingested for it in sess_items):
            continue

        safe_dir = is_safe_child_dir(sessions_root, sess.session_id_str)
        if safe_dir is not None:
            f_count, size_b = compute_dir_stats(safe_dir)
            targets.append(
                TargetDirInfo(
                    path=str(safe_dir),
                    kind="session",
                    file_count=f_count,
                    size_bytes=size_b,
                )
            )

    # 3. Eligible page directories
    for page_hash in sorted(eligible_page_hashes):
        safe_dir = is_safe_child_dir(pages_root, page_hash)
        if safe_dir is not None:
            f_count, size_b = compute_dir_stats(safe_dir)
            targets.append(
                TargetDirInfo(
                    path=str(safe_dir),
                    kind="page",
                    file_count=f_count,
                    size_bytes=size_b,
                )
            )

    return targets


def delete_target_dirs(
    targets: list[TargetDirInfo],
    *,
    crawler_data_dir: Path,
) -> tuple[int, int, int]:
    """Delete validated crawler artifact directories. Returns (dirs_deleted, files, bytes)."""
    allowed_sessions = (crawler_data_dir / "sessions").resolve()
    allowed_pages = (crawler_data_dir / "pages").resolve()

    dirs_deleted = 0
    files_reclaimed = 0
    bytes_reclaimed = 0

    for target in targets:
        target_path = Path(target.path).resolve()
        allowed_parent = allowed_sessions if target.kind == "session" else allowed_pages
        if target_path == allowed_parent or not target_path.is_relative_to(allowed_parent):
            logger.warning("Skipping unsafe delete path outside allowed root: %s", target_path)
            continue
        if target_path.exists() and target_path.is_dir():
            shutil.rmtree(target_path)
            dirs_deleted += 1
            files_reclaimed += target.file_count
            bytes_reclaimed += target.size_bytes

    return dirs_deleted, files_reclaimed, bytes_reclaimed


async def clean_audit_logs(
    session: AsyncSession,
    *,
    audit_days: int,
    apply: bool,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Count (and optionally delete) audit_logs rows older than `audit_days`.

    When `audit_days <= 0`, deletion is disabled and (0, 0) is returned without querying DB.
    """
    if audit_days <= 0:
        return 0, 0

    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(days=audit_days)
    condition = AuditLog.created_at < cutoff

    count_stmt = select(func.count(AuditLog.id)).where(condition)
    matched = int((await session.execute(count_stmt)).scalar_one() or 0)

    if not apply or matched == 0:
        return matched, 0

    del_stmt = delete(AuditLog).where(condition)
    result = await session.execute(del_stmt)
    await session.commit()
    deleted = int(getattr(result, "rowcount", matched) or 0)
    return matched, deleted


async def run_housekeeping(
    session: AsyncSession,
    *,
    apply: bool = False,
    token_grace_days: int = DEFAULT_TOKEN_GRACE_DAYS,
    crawl_days: int = DEFAULT_CRAWL_DAYS,
    audit_days: int = DEFAULT_AUDIT_DAYS,
    crawler_data_dir: Path | None = None,
    logs_dir: Path | None = None,
    now: datetime | None = None,
) -> HousekeepingReport:
    """Execute all housekeeping checks (and deletions only when `apply=True`)."""
    effective_crawler_dir = crawler_data_dir or settings.CRAWLER_DATA_DIR
    effective_logs_dir = logs_dir or LOGS_DIR

    matched_tokens, deleted_tokens = await clean_refresh_tokens(
        session=session,
        token_grace_days=token_grace_days,
        apply=apply,
        now=now,
    )

    matched_audits, deleted_audits = await clean_audit_logs(
        session=session,
        audit_days=audit_days,
        apply=apply,
        now=now,
    )

    crawl_targets = await find_cleanable_crawl_dirs(
        session=session,
        crawler_data_dir=effective_crawler_dir,
        crawl_days=crawl_days,
        now=now,
    )

    dirs_deleted = 0
    files_reclaimed = sum(t.file_count for t in crawl_targets)
    bytes_reclaimed = sum(t.size_bytes for t in crawl_targets)

    if apply and crawl_targets:
        dirs_deleted, files_reclaimed, bytes_reclaimed = delete_target_dirs(
            crawl_targets,
            crawler_data_dir=effective_crawler_dir,
        )

    logs_report = inspect_logs_dir(effective_logs_dir)

    return HousekeepingReport(
        mode="apply" if apply else "dry-run",
        token_grace_days=token_grace_days,
        crawl_days=crawl_days,
        audit_days=audit_days,
        refresh_tokens_matched=matched_tokens,
        refresh_tokens_deleted=deleted_tokens,
        audit_logs_matched=matched_audits,
        audit_logs_deleted=deleted_audits,
        crawl_dirs_matched=crawl_targets,
        crawl_dirs_deleted=dirs_deleted,
        crawl_files_reclaimed=files_reclaimed,
        crawl_bytes_reclaimed=bytes_reclaimed,
        logs=logs_report,
    )


def _fmt_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def format_housekeeping_report(report: HousekeepingReport) -> str:
    mode_banner = "APPLY (DELETIONS EXECUTED)" if report.mode == "apply" else "DRY-RUN (NO CHANGES MADE)"
    action_verb = "Deleted" if report.mode == "apply" else "Would delete"

    lines = [
        f"=== HUCE-KMS Housekeeping [{mode_banner}] ===",
        "",
        f"1. refresh_tokens (grace={report.token_grace_days}d):",
        f"   - Matched expired/revoked tokens : {report.refresh_tokens_matched}",
        f"   - {action_verb:<30}: {report.refresh_tokens_deleted if report.mode == 'apply' else report.refresh_tokens_matched}",
        "",
        f"2. Crawler artifacts (ingested & older than {report.crawl_days}d; crawl-queue protected):",
        f"   - Matched directories            : {len(report.crawl_dirs_matched)}",
        (
            f"   - {action_verb} dirs / files / size : "
            f"{report.crawl_dirs_deleted if report.mode == 'apply' else len(report.crawl_dirs_matched)} dirs / "
            f"{report.crawl_files_reclaimed} files / {_fmt_bytes(report.crawl_bytes_reclaimed)}"
        ),
    ]

    for target in report.crawl_dirs_matched:
        lines.append(
            f"     * [{target.kind}] {target.path} ({target.file_count} files, {_fmt_bytes(target.size_bytes)})"
        )

    lines.extend(
        [
            "",
            "3. Application logs (read-only report, never deleted):",
            f"   - Directory                      : {report.logs.logs_dir}",
            f"   - Exists                         : {report.logs.exists}",
            f"   - Total files / rotated files    : {report.logs.total_files} / {report.logs.rotated_files}",
            f"   - Total size                     : {_fmt_bytes(report.logs.total_bytes)}",
            "",
            f"4. audit_logs (retention={report.audit_days}d; 0 = disabled):",
            f"   - Matched old audit logs         : {report.audit_logs_matched}",
            f"   - {action_verb:<30}: {report.audit_logs_deleted if report.mode == 'apply' else report.audit_logs_matched}",
        ]
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lightweight housekeeping for refresh_tokens, ingested crawl artifacts, audit_logs, and log usage."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Execute deletions. Without --apply, runs in safe --dry-run mode.",
    )
    parser.add_argument(
        "--token-grace-days",
        type=int,
        default=DEFAULT_TOKEN_GRACE_DAYS,
        help=f"Grace period in days before deleting expired/revoked refresh_tokens (default: {DEFAULT_TOKEN_GRACE_DAYS}).",
    )
    parser.add_argument(
        "--crawl-days",
        type=int,
        default=DEFAULT_CRAWL_DAYS,
        help=f"Minimum age in days for ingested crawl artifacts to be cleaned (default: {DEFAULT_CRAWL_DAYS}).",
    )
    parser.add_argument(
        "--audit-days",
        type=int,
        default=DEFAULT_AUDIT_DAYS,
        help=f"Delete audit_logs older than N days when > 0 (default: {DEFAULT_AUDIT_DAYS} = keep all).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output summary in JSON format.",
    )
    return parser


async def run_cli(args: argparse.Namespace) -> int:
    async with async_session_factory() as session:
        report = await run_housekeeping(
            session=session,
            apply=args.apply,
            token_grace_days=args.token_grace_days,
            crawl_days=args.crawl_days,
            audit_days=args.audit_days,
        )

    if args.as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_housekeeping_report(report))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(run_cli(args))


if __name__ == "__main__":
    sys.exit(main())
