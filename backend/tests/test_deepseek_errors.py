"""Offline DeepSeek diagnostics; no credentials and no HTTP requests."""

from __future__ import annotations

import socket
import ssl

import httpx
import pytest
from openai import APIConnectionError, APIStatusError, APITimeoutError

from app.llm.deepseek_errors import classify_deepseek_failure


_REQUEST = httpx.Request("POST", "https://api.deepseek.com/chat/completions")


def _connection_with_cause(cause: Exception) -> APIConnectionError:
    outer = APIConnectionError(message="private request detail", request=_REQUEST)
    outer.__cause__ = cause
    return outer


@pytest.mark.parametrize(
    ("failure", "reason", "category"),
    [
        (_connection_with_cause(socket.gaierror("private DNS detail")), "network", "dns"),
        (_connection_with_cause(httpx.ProxyError("private proxy detail")), "network", "proxy"),
        (_connection_with_cause(ssl.SSLError("private TLS detail")), "network", "tls"),
        (_connection_with_cause(httpx.ConnectTimeout("private timeout detail")), "timeout", "connect_timeout"),
        (APITimeoutError(_REQUEST), "timeout", "timeout"),
        (_connection_with_cause(httpx.ConnectError("private connection detail")), "network", "network"),
        (TypeError("private parameter detail"), "request_failed", "client_parameters"),
        (httpx.InvalidURL("private URL detail"), "request_failed", "client_parameters"),
    ],
)
def test_safe_transport_diagnosis(failure: Exception, reason: str, category: str) -> None:
    diagnosis = classify_deepseek_failure(failure)
    assert diagnosis.reason == reason
    assert diagnosis.diagnostic_category == category
    assert diagnosis.http_status_code is None
    assert "private" not in repr(diagnosis)


@pytest.mark.parametrize(
    ("status", "category", "retryable"),
    [(400, "client_parameters", False), (422, "client_parameters", False),
     (401, "http_status", False), (404, "http_status", False),
     (429, "http_status", True), (503, "http_status", True)],
)
def test_http_diagnosis_reads_only_numeric_status(
    status: int, category: str, retryable: bool
) -> None:
    response = httpx.Response(status, request=_REQUEST, text="private response body")
    error = APIStatusError("private SDK message", response=response, body={"secret": "private"})

    diagnosis = classify_deepseek_failure(error)

    assert diagnosis.reason == "request_failed"
    assert diagnosis.diagnostic_category == category
    assert diagnosis.http_status_code == status
    assert diagnosis.retryable is retryable
    assert "private" not in repr(diagnosis)
