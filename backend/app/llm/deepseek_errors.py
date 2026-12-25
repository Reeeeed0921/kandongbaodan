"""Classify DeepSeek transport failures without exposing request or response data.

Only exception *types*, their cause chain, and a numeric HTTP status are read.
SDK exception messages can contain request details, so they must not be copied
into Radar errors, persisted records, or logs.
"""

from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass

try:  # Fake LLM tests can run without the optional HTTP/SDK packages.
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

try:
    from openai import APIConnectionError, APIStatusError, APITimeoutError
except ImportError:  # pragma: no cover
    APIConnectionError = None  # type: ignore[assignment,misc]
    APIStatusError = None  # type: ignore[assignment,misc]
    APITimeoutError = None  # type: ignore[assignment,misc]


@dataclass(frozen=True)
class DeepSeekFailure:
    # Keep the existing R1–R6 reason codes for RadarStore compatibility.
    reason: str
    diagnostic_category: str
    http_status_code: int | None = None
    retryable: bool = True


def _chain(error: BaseException) -> tuple[BaseException, ...]:
    seen: set[int] = set()
    pending = [error]
    result: list[BaseException] = []
    while pending and len(result) < 12:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        result.append(current)
        for nested in (current.__cause__, current.__context__):
            if isinstance(nested, BaseException):
                pending.append(nested)
    return tuple(result)


def classify_deepseek_failure(error: Exception) -> DeepSeekFailure:
    """Return a bounded diagnosis based solely on safe exception metadata."""

    if APIStatusError is not None and isinstance(error, APIStatusError):
        status = error.status_code
        code = status if type(status) is int and 100 <= status <= 599 else None
        if code in {400, 422}:
            return DeepSeekFailure("request_failed", "client_parameters", code, False)
        # Authentication, missing models and most other client errors cannot
        # recover through an immediate retry.  408/429 and server errors can.
        retryable = code is None or code in {408, 429} or code >= 500
        return DeepSeekFailure("request_failed", "http_status", code, retryable)

    if isinstance(error, (TypeError, ValueError)):
        return DeepSeekFailure("request_failed", "client_parameters", retryable=False)

    causes = _chain(error)
    if httpx is not None:
        if any(isinstance(item, httpx.ProxyError) for item in causes):
            return DeepSeekFailure("network", "proxy")
        if any(isinstance(item, (httpx.InvalidURL, httpx.UnsupportedProtocol, httpx.LocalProtocolError)) for item in causes):
            return DeepSeekFailure("request_failed", "client_parameters", retryable=False)
    if any(isinstance(item, socket.gaierror) for item in causes):
        return DeepSeekFailure("network", "dns")
    if any(isinstance(item, ssl.SSLError) for item in causes):
        return DeepSeekFailure("network", "tls")
    if httpx is not None and any(isinstance(item, httpx.ConnectTimeout) for item in causes):
        return DeepSeekFailure("timeout", "connect_timeout")
    if any(isinstance(item, TimeoutError) for item in causes) or (
        httpx is not None and any(isinstance(item, httpx.TimeoutException) for item in causes)
    ) or (APITimeoutError is not None and isinstance(error, APITimeoutError)):
        return DeepSeekFailure("timeout", "timeout")
    if any(isinstance(item, ConnectionError) for item in causes) or (
        httpx is not None and any(isinstance(item, httpx.NetworkError) for item in causes)
    ) or (APIConnectionError is not None and isinstance(error, APIConnectionError)):
        return DeepSeekFailure("network", "network")
    return DeepSeekFailure("request_failed", "request_failed")


__all__ = ["DeepSeekFailure", "classify_deepseek_failure"]
