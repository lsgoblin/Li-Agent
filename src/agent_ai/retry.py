"""Retry classification; never retries authentication or partially consumed responses."""
from math import isfinite
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from openai import APIConnectionError


def retry_delay(error, attempt, base_delay=1.0):
    if getattr(error, "partial_stream", False):
        return None
    status = getattr(error, "status_code", None)
    if not (isinstance(error, (APIConnectionError, TimeoutError)) or
            type(status) is int and (status in (408, 429) or 500 <= status < 600)):
        return None
    delay = base_delay * 2 ** (attempt - 1)
    headers = getattr(getattr(error, "response", None), "headers", {})
    try:
        server_delay = float(headers.get("retry-after", "0"))
        if isfinite(server_delay):
            delay = max(delay, server_delay)
    except (ValueError, TypeError):
        try:
            until = parsedate_to_datetime(headers.get("retry-after", ""))
            delay = max(delay, (until - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return min(30.0, max(0.0, delay))
