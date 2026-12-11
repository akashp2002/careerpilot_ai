"""Logging setup that keeps API credentials out of log output.

Adzuna takes its key as a URL query parameter, so any log line or error
message that includes a request URL would contain it: httpx logs every
request URL at INFO, and httpx.HTTPStatusError puts the URL in its message.
Those sources are silenced or rewritten where they happen; the formatter
here is the backstop for anything else, masking credential query
parameters and the configured secret values in every formatted line,
tracebacks included.
"""
import logging
import os
import re

_SECRET_QUERY_PARAM = re.compile(r"((?:app_key|api_key|apikey|key|token)=)[^&\s'\"]+", re.IGNORECASE)
_SECRET_ENV_VARS = ("ADZUNA_APP_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "JWT_SECRET_KEY", "UPSTASH_REDIS_REST_TOKEN")
REDACTED = "[REDACTED]"


def redact(text: str) -> str:
    text = _SECRET_QUERY_PARAM.sub(rf"\1{REDACTED}", text)
    for name in _SECRET_ENV_VARS:
        value = os.getenv(name)
        if value and len(value) >= 8:
            text = text.replace(value, REDACTED)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str | None = None) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level or os.getenv("LOG_LEVEL", "INFO"), handlers=[handler], force=True)

    # httpx logs every request URL (with query string) at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # The in-process MCP server logs every tool call at INFO; keep it quiet.
    logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.WARNING)
