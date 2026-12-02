import json
import logging
import logging.handlers
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api.core.config import settings

# Directory for persistent application log files
LOGS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "logs"

# Request-scoped correlation ID populated by RequestLifecycleMiddleware
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

VALID_LOG_FORMATS = frozenset({"text", "json"})
TEXT_LOG_FORMAT = "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s"
TEXT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class JsonLogFormatter(logging.Formatter):
    """Structured single-line JSON log formatter using Python stdlib json."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        req_id = getattr(record, "request_id", None) or request_id_ctx.get()
        if req_id:
            payload["request_id"] = str(req_id)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False)


def _resolve_log_format(raw_value: str | None) -> tuple[str, bool]:
    """Return (normalized_format, is_fallback_warning_needed)."""
    candidate = (raw_value if raw_value is not None else settings.LOG_FORMAT or "text").strip().lower()
    if candidate in VALID_LOG_FORMATS:
        return candidate, False
    return "text", True


def build_formatter(log_format: str) -> logging.Formatter:
    """Create the appropriate logging.Formatter for the normalized format name."""
    if log_format == "json":
        return JsonLogFormatter()
    return logging.Formatter(fmt=TEXT_LOG_FORMAT, datefmt=TEXT_DATE_FORMAT)


def setup_logging(log_format: str | None = None) -> None:
    """Configure centralized production-ready logging (text or JSON)."""
    # Ensure logs/ directory exists
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_file_path = LOGS_DIR / "app.log"

    app_log_level = logging.DEBUG if settings.DEBUG else logging.INFO
    effective_format, invalid_requested = _resolve_log_format(log_format)
    formatter = build_formatter(effective_format)

    # 1. Console Handler (Standard Output)
    console_handler = logging.StreamHandler()
    console_handler.setLevel(app_log_level)
    console_handler.setFormatter(formatter)

    # Keep root at INFO so third-party packages do not flood DEBUG output; scope DEBUG to huce_kms.*
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()
    root_logger.addHandler(console_handler)
    logging.getLogger("huce_kms").setLevel(app_log_level)

    # 2. Rotating File Handler (Max 10MB per file, keep 5 backups)
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            filename=log_file_path,
            maxBytes=10 * 1024 * 1024,  # 10 MB
            backupCount=5,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    except (PermissionError, OSError):
        # Fallback to console handler if file is locked by another process on Windows
        pass

    if invalid_requested:
        logging.getLogger("huce_kms.logging").warning(
            "Invalid LOG_FORMAT=%r; falling back to 'text'. Supported values: 'text', 'json'.",
            log_format if log_format is not None else settings.LOG_FORMAT,
        )

    # Control SQL query verbosity & suppress noisy third-party transport logs
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.SQL_ECHO else logging.WARNING
    )
    for noisy_logger in (
        "uvicorn.access",
        "asyncpg",
        "urllib3",
        "httpx",
        "httpx2",
        "httpcore",
        "google_genai",
    ):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
