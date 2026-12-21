"""HTTP client for the Official MCP Registry API with retries, backoff, and 429 handling."""

from __future__ import annotations

import email.utils
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping

from mcp_treasure_hunter import DEFAULT_API_VERSION, DEFAULT_BASE_URL, __version__
from mcp_treasure_hunter.models import RegistryPage, RegistryParseError, parse_servers_page


class RegistryClientError(RuntimeError):
    """Raised when a registry request fails after bounded retries or encounters a fatal error."""


@dataclass(frozen=True)
class RawHttpResponse:
    """Minimal HTTP response returned by a transport callable."""

    status_code: int
    body: bytes
    headers: Mapping[str, str]


Transport = Callable[[str, float, Mapping[str, str]], RawHttpResponse]


def _default_transport(url: str, timeout: float, headers: Mapping[str, str]) -> RawHttpResponse:
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return RawHttpResponse(
                status_code=int(resp.getcode()),
                body=resp.read(),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return RawHttpResponse(status_code=int(exc.code), body=body, headers=hdrs)


def _parse_retry_after(headers: Mapping[str, str]) -> float | None:
    """Parse Retry-After header (seconds or HTTP-date) into non-negative seconds."""
    value = None
    for key, val in headers.items():
        if key.lower() == "retry-after":
            value = val.strip()
            break
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


class RegistryClient:
    """Client for GET /v0.1/servers with bounded exponential backoff and jitter."""

    RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        api_version: str = DEFAULT_API_VERSION,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 60.0,
        transport: Transport | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version.strip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._transport = transport or _default_transport
        self._sleep = sleep_fn or time.sleep
        self._jitter = jitter_fn or random.uniform

    def build_servers_url(self, limit: int, cursor: str | None = None) -> str:
        params: dict[str, str] = {
            "limit": str(limit),
            "version": "latest",
        }
        if cursor is not None:
            params["cursor"] = cursor
        query = urllib.parse.urlencode(params)
        return f"{self.base_url}/{self.api_version}/servers?{query}"

    def _compute_backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return min(retry_after, self.backoff_max)
        exp = min(self.backoff_base * (2 ** attempt), self.backoff_max)
        jitter = self._jitter(0.0, min(1.0, exp * 0.25))
        return min(exp + jitter, self.backoff_max)

    def fetch_servers_page(self, limit: int = 100, cursor: str | None = None) -> RegistryPage:
        """Fetch and parse a single page of latest-version server listings."""
        url = self.build_servers_url(limit=limit, cursor=cursor)
        headers = {
            "Accept": "application/json",
            "User-Agent": f"mcp-treasure-hunter/{__version__}",
        }

        last_error: str | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self._transport(url, self.timeout, headers)
            except (TimeoutError, urllib.error.URLError, OSError) as exc:
                last_error = f"Network/timeout error on attempt {attempt + 1}: {exc}"
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    self._sleep(delay)
                    continue
                raise RegistryClientError(last_error) from exc

            status = response.status_code
            if 200 <= status < 300:
                try:
                    text = response.body.decode("utf-8")
                    payload = json.loads(text)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise RegistryClientError(f"Malformed JSON response: {exc}") from exc
                try:
                    return parse_servers_page(payload, api_version=self.api_version)
                except RegistryParseError as exc:
                    raise RegistryClientError(f"Invalid registry payload schema: {exc}") from exc

            if status in self.RETRYABLE_STATUS_CODES:
                retry_after = _parse_retry_after(response.headers) if status == 429 else None
                last_error = f"HTTP {status} from registry on attempt {attempt + 1}"
                if retry_after is not None:
                    last_error += f" (Retry-After={retry_after:.2f}s)"
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt, retry_after=retry_after)
                    self._sleep(delay)
                    continue
                raise RegistryClientError(last_error)

            # Non-retryable HTTP errors (400, 401, 403, 404, 422, etc.)
            snippet = response.body.decode("utf-8", errors="replace")[:300]
            raise RegistryClientError(f"Non-retryable HTTP {status} from registry: {snippet}")

        raise RegistryClientError(last_error or "Request failed after retries")
