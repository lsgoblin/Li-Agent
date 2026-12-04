"""重试分类与 Retry-After 边界的单元测试。"""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import Mock

from openai import APIConnectionError

from agent_ai.retry import retry_delay


class _StatusError(Exception):
    def __init__(self, status, headers=None):
        super().__init__(str(status))
        self.status_code = status
        if headers is not None:
            self.response = SimpleNamespace(headers=headers)


def test_classification_retries_transient_and_rejects_auth():
    assert retry_delay(TimeoutError(), 1, 0) == 0
    assert retry_delay(APIConnectionError(request=Mock()), 1, 0) == 0
    for status in (408, 429, 500, 502, 599):
        assert retry_delay(_StatusError(status), 1, 0) == 0
    for status in (400, 401, 403, 404, 409, 499, 600):
        assert retry_delay(_StatusError(status), 1, 0) is None
    assert retry_delay(RuntimeError("plain"), 1, 0) is None


def test_backoff_doubles_and_is_clamped():
    assert retry_delay(TimeoutError(), 1, 1.0) == 1.0
    assert retry_delay(TimeoutError(), 2, 1.0) == 2.0
    assert retry_delay(TimeoutError(), 3, 1.0) == 4.0
    assert retry_delay(TimeoutError(), 10, 1.0) == 30.0


def test_retry_after_seconds_overrides_and_clamps():
    assert retry_delay(_StatusError(429, {"retry-after": "5"}), 1, 1.0) == 5.0
    assert retry_delay(_StatusError(429, {"retry-after": "0.5"}), 1, 1.0) == 1.0
    assert retry_delay(_StatusError(429, {"retry-after": "120"}), 1, 1.0) == 30.0
    assert retry_delay(_StatusError(429, {"retry-after": "-5"}), 1, 1.0) == 1.0
    assert retry_delay(_StatusError(429, {"retry-after": "nan"}), 1, 1.0) == 1.0
    assert retry_delay(_StatusError(429, {"retry-after": "inf"}), 1, 1.0) == 1.0


def test_retry_after_http_date_and_invalid_values():
    until = datetime.now(timezone.utc) + timedelta(seconds=10)
    header = format_datetime(until, usegmt=True)
    assert 8.0 <= retry_delay(_StatusError(503, {"retry-after": header}), 1, 1.0) <= 10.5

    past = format_datetime(datetime.now(timezone.utc) - timedelta(seconds=30), usegmt=True)
    assert retry_delay(_StatusError(503, {"retry-after": past}), 1, 1.0) == 1.0
    assert retry_delay(_StatusError(503, {"retry-after": "garbage"}), 1, 1.0) == 1.0
    assert retry_delay(_StatusError(503), 1, 1.0) == 1.0
