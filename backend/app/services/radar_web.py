"""Bounded DeepSeek Search/Fetch client. No direct requests to discovered sites."""

from __future__ import annotations

import ipaddress
import json
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import requests

from app.config import Settings


class UpstreamError(RuntimeError):
    """Only stable error codes may reach logs; never provider bodies or keys."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class RequestBudget:
    limits: dict[str, int]
    used: dict[str, int] = field(default_factory=dict)

    def take(self, kind: str) -> None:
        if self.used.get(kind, 0) >= self.limits.get(kind, 0):
            raise UpstreamError(f"{kind}_budget_exhausted")
        self.used[kind] = self.used.get(kind, 0) + 1


def public_url(value: str) -> str:
    """Normalize identity without discarding query parameters or changing paths."""
    if not isinstance(value, str) or len(value) > 8192 or any(ord(c) < 33 for c in value):
        raise UpstreamError("invalid_source_url")
    try:
        uri = urlsplit(value)
        host = (uri.hostname or "").encode("idna").decode("ascii").lower()
        port = uri.port
        if uri.scheme not in {"http", "https"} or not host or uri.username is not None or uri.password is not None:
            raise ValueError()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host:
                raise ValueError()
        else:
            if not address.is_global:
                raise ValueError()
        authority = f"[{host}]" if ":" in host else host
        if port is not None and port != (443 if uri.scheme == "https" else 80):
            authority += f":{port}"
        return urlunsplit((uri.scheme, authority, uri.path or "/", uri.query, ""))
    except (ValueError, UnicodeError):
        raise UpstreamError("invalid_source_url") from None


class DeepSeekWeb:
    def __init__(self, config: Settings, budget: RequestBudget):
        self.budget = budget
        self.timeout = config.radar_upstream_timeout_s
        self.endpoints = {"search": config.deepseek_search_endpoint, "fetch": config.deepseek_fetch_endpoint}
        fallback = os.getenv("DEEPSEEK_API_KEY", "").strip()
        self.keys = {
            "search": config.deepseek_search_api_key.get_secret_value() if config.deepseek_search_api_key else fallback,
            "fetch": config.deepseek_fetch_api_key.get_secret_value() if config.deepseek_fetch_api_key else fallback,
        }
        for kind, endpoint in self.endpoints.items():
            public_url(endpoint)
            uri = urlsplit(endpoint)
            if uri.scheme != "https" or uri.query or uri.fragment:
                raise UpstreamError(f"invalid_{kind}_endpoint")
            if not self.keys[kind].strip():
                raise UpstreamError(f"missing_{kind}_api_key")
        self.session = requests.Session()
        self.session.trust_env = False

    def close(self) -> None:
        self.session.close()

    def _post(self, kind: str, payload: dict) -> dict:
        self.budget.take(kind)
        try:
            # Disable redirects so a provider response cannot forward credentials.
            with self.session.post(
                self.endpoints[kind], json=payload,
                headers={"Authorization": f"Bearer {self.keys[kind]}", "Accept": "application/json"},
                timeout=(5, self.timeout), allow_redirects=False, stream=True,
            ) as response:
                if response.status_code != 200:
                    raise UpstreamError(f"{kind}_http_{response.status_code}")
                raw = bytearray()
                for chunk in response.iter_content(16384):
                    raw.extend(chunk)
                    if len(raw) > 2_000_000:
                        raise UpstreamError(f"{kind}_response_too_large")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError()
                return data
        except UpstreamError:
            raise
        except requests.Timeout:
            raise UpstreamError(f"{kind}_timeout") from None
        except requests.RequestException:
            raise UpstreamError(f"{kind}_network_error") from None
        except (ValueError, UnicodeError):
            raise UpstreamError(f"{kind}_invalid_response") from None

    def search(self, query: str, count: int) -> list[dict]:
        if not 1 <= len(query.strip()) <= 128 or not 1 <= count <= 50:
            raise UpstreamError("invalid_search_input")
        data = self._post("search", {"query": query, "count": count, "need_content": False})
        results = data.get("results")
        if not isinstance(results, list):
            raise UpstreamError("search_invalid_response")
        return results[:count]

    def fetch(self, url: str) -> dict:
        data = self._post("fetch", {"url": public_url(url)})
        if not isinstance(data.get("content"), str) or not data["content"].strip():
            raise UpstreamError("fetch_empty_content")
        if not isinstance(data.get("title", ""), str):
            raise UpstreamError("fetch_invalid_response")
        return data
