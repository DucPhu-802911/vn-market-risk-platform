"""Structured JSON logging (one JSON object per line) for the AI services.

Every agent/RAG event carries `event`, `request_id`, latency and token counts, so `docker logs` / Render
logs can be grepped or shipped to any log store. Secrets never reach these records: callers log tool
names, argument shapes, counts and timings, not API keys or raw prompts.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from typing import Any

_LOGGER_NAME = "vnmr.ai"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, ensure_ascii=False, default=str)


def get_logger() -> logging.Logger:
    logger = logging.getLogger(_LOGGER_NAME)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(os.getenv("AI_LOG_LEVEL", "INFO").upper())
        logger.propagate = False
    return logger


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def log_event(event: str, **fields: Any) -> None:
    get_logger().info(event, extra={"fields": {"event": event, **fields}})
