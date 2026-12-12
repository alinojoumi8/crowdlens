"""
Logger Configuration Module
Provides unified logging management with output to both console and file,
supporting plain-text (default) and optional JSON structured logging (LOG_FORMAT=json).
"""

import json
import os
import sys
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, Optional

_RESERVED_LOG_ATTRS = frozenset({
    "args", "asctime", "created", "exc_info", "exc_text", "filename",
    "funcName", "levelname", "levelno", "lineno", "module", "msecs",
    "message", "msg", "name", "pathname", "process", "processName",
    "relativeCreated", "stack_info", "taskName", "thread", "threadName",
})


def resolve_log_format(log_format: Optional[str] = None) -> str:
    """Resolve active log format ('text' or 'json') from explicit argument or LOG_FORMAT env."""
    raw = (log_format if log_format is not None else os.environ.get("LOG_FORMAT", "text"))
    normalized = str(raw or "text").strip().lower()
    return "json" if normalized == "json" else "text"


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON structured log formatter enriched with request & workflow IDs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "module": record.module,
            "func": record.funcName,
            "line": record.lineno,
            "message": record.getMessage(),
        }

        try:
            from flask import g, has_request_context
            if has_request_context():
                req_id = getattr(g, "request_id", None)
                if req_id:
                    payload["request_id"] = str(req_id)
        except Exception:
            pass

        try:
            from ..services.workflow_execution import current_scope
            scope = current_scope()
            if scope is not None:
                wf_id = getattr(scope, "workflow_id", None)
                if wf_id:
                    payload["workflow_id"] = str(wf_id)
        except Exception:
            pass

        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _RESERVED_LOG_ATTRS and not key.startswith("_")
        }
        if extras:
            payload["extra"] = extras

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def _ensure_utf8_stdout():
    """
    Ensure stdout/stderr use UTF-8 encoding
    Solves Windows console Chinese character encoding issue
    """
    if sys.platform == 'win32':
        # Reconfigure standard output to UTF-8 on Windows
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')


# Log directory
LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'logs')


def _build_formatters(log_format: Optional[str] = None):
    if resolve_log_format(log_format) == "json":
        formatter = JsonLogFormatter()
        return formatter, formatter
    detailed_formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s [%(name)s.%(funcName)s:%(lineno)d] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    simple_formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s: %(message)s',
        datefmt='%H:%M:%S'
    )
    return detailed_formatter, simple_formatter


def configure_logger_format(target_logger: logging.Logger, log_format: Optional[str] = None) -> str:
    """Update existing handlers on a logger to the requested ('text' or 'json') format."""
    resolved = resolve_log_format(log_format)
    detailed_formatter, simple_formatter = _build_formatters(resolved)
    for handler in target_logger.handlers:
        if isinstance(handler, RotatingFileHandler):
            handler.setFormatter(detailed_formatter)
        else:
            handler.setFormatter(simple_formatter)
    return resolved


def setup_logger(
    name: str = 'crowdlens',
    level: int = logging.DEBUG,
    log_format: Optional[str] = None,
) -> logging.Logger:
    """
    Setup logger

    Args:
        name: Logger name
        level: Log level
        log_format: Optional override ('text' or 'json'); defaults to LOG_FORMAT env var.

    Returns:
        Configured logger
    """
    # Ensure log directory exists
    os.makedirs(LOG_DIR, exist_ok=True)

    # Create logger
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # Prevent logs from propagating to root logger to avoid duplicate output
    logger.propagate = False

    # If handlers already exist, don't add duplicates (still honor explicit format update)
    if logger.handlers:
        if log_format is not None:
            configure_logger_format(logger, log_format)
        return logger

    detailed_formatter, simple_formatter = _build_formatters(log_format)

    # 1. File handler - detailed logs (named by date, with rotation)
    log_filename = datetime.now().strftime('%Y-%m-%d') + '.log'
    file_handler = RotatingFileHandler(
        os.path.join(LOG_DIR, log_filename),
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5,
        encoding='utf-8'
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(detailed_formatter)

    # 2. Console handler - concise logs (INFO and above)
    # Ensure UTF-8 encoding on Windows to avoid Chinese character issues
    _ensure_utf8_stdout()
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(simple_formatter)

    # Add handlers
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger


def get_logger(name: str = 'crowdlens') -> logging.Logger:
    """
    Get logger (create if not exists)

    Args:
        name: Logger name

    Returns:
        Logger instance
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        return setup_logger(name)
    return logger


# Create default logger
logger = setup_logger()


# Convenience functions
def debug(msg, *args, **kwargs):
    logger.debug(msg, *args, **kwargs)

def info(msg, *args, **kwargs):
    logger.info(msg, *args, **kwargs)

def warning(msg, *args, **kwargs):
    logger.warning(msg, *args, **kwargs)

def error(msg, *args, **kwargs):
    logger.error(msg, *args, **kwargs)

def critical(msg, *args, **kwargs):
    logger.critical(msg, *args, **kwargs)

