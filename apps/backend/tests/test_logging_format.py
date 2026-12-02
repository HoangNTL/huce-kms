"""Unit tests for T5b: LOG_FORMAT=json|text structured logging."""

from __future__ import annotations

import json
import logging
import sys

import pytest

from api.core import logging as core_logging
from api.core.logging import JsonLogFormatter, request_id_ctx, setup_logging


def test_json_formatter_outputs_valid_json_unescaped_vietnamese_and_request_id() -> None:
    formatter = JsonLogFormatter()
    token = request_id_ctx.set("req-9a8b")
    try:
        record = logging.LogRecord(
            name="huce_kms.rag.service",
            level=logging.INFO,
            pathname=__file__,
            lineno=10,
            msg=(
                "RAG query completed | provider=%s | retrieval_ms=%.1f | "
                "gen_ms=%.1f | prompt_tokens=%s | completion_tokens=%s | topic=%s"
            ),
            args=("gemini", 120.5, 450.2, 800, 210, "Quy chế đào tạo đại học"),
            exc_info=None,
        )
        raw = formatter.format(record)
    finally:
        request_id_ctx.reset(token)

    # Vietnamese must NOT be ASCII-escaped
    assert "Quy chế đào tạo đại học" in raw
    assert "\\u" not in raw

    parsed = json.loads(raw)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "huce_kms.rag.service"
    assert parsed["request_id"] == "req-9a8b"
    assert "T" in parsed["timestamp"]
    assert "provider=gemini" in parsed["message"]
    assert "prompt_tokens=800" in parsed["message"]
    assert "completion_tokens=210" in parsed["message"]
    assert "exception" not in parsed


def test_json_formatter_serializes_exception_traceback() -> None:
    formatter = JsonLogFormatter()
    try:
        raise ValueError("Lỗi kết nối Qdrant")
    except ValueError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="huce_kms.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=42,
        msg="Xử lý thất bại",
        args=(),
        exc_info=exc_info,
    )
    raw = formatter.format(record)
    parsed = json.loads(raw)

    assert parsed["level"] == "ERROR"
    assert parsed["message"] == "Xử lý thất bại"
    assert "exception" in parsed
    assert "ValueError: Lỗi kết nối Qdrant" in parsed["exception"]
    assert "request_id" not in parsed


def test_setup_logging_json_and_invalid_fallback(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr(core_logging, "LOGS_DIR", logs_dir)
    root_logger = logging.getLogger()
    saved_handlers = list(root_logger.handlers)

    try:
        # 1. LOG_FORMAT=json applies JsonLogFormatter to both console and file handlers
        monkeypatch.setattr(core_logging.settings, "LOG_FORMAT", "json")
        setup_logging()
        assert len(root_logger.handlers) >= 2
        for handler in root_logger.handlers:
            assert isinstance(handler.formatter, JsonLogFormatter)

        logging.getLogger("huce_kms.test").info("Kiểm tra log JSON")
        for h in root_logger.handlers:
            h.flush()
        log_file = logs_dir / "app.log"
        assert log_file.exists()
        file_line = log_file.read_text(encoding="utf-8").strip().splitlines()[-1]
        assert "Kiểm tra log JSON" in file_line
        assert json.loads(file_line)["message"] == "Kiểm tra log JSON"

        # 2. Invalid LOG_FORMAT falls back to text with warning and does not crash
        monkeypatch.setattr(core_logging.settings, "LOG_FORMAT", "xml")
        setup_logging()
        captured = capsys.readouterr()
        for handler in root_logger.handlers:
            assert not isinstance(handler.formatter, JsonLogFormatter)
        assert "Invalid LOG_FORMAT" in captured.err
    finally:
        for h in list(root_logger.handlers):
            h.close()
        root_logger.handlers.clear()
        for h in saved_handlers:
            root_logger.addHandler(h)
