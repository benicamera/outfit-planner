"""Fetches a URL for an outbound adapter, within a time limit and a size limit."""

from __future__ import annotations

import http.client
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import IO

from outfit_planner.application.ports import SourceUnavailable


def fetch(
    url: str,
    source: str,
    timeout_s: float,
    max_bytes: int,
    reason: Callable[[bytes], str | None] = lambda body: None,
) -> bytes:
    """The body of a GET of `url`. Fetches in a daemon thread, so a server that keeps sending
    slowly cannot hold the caller past `timeout_s`: the socket timeout only bounds each read.

    Raises `SourceUnavailable`, with `source` named in its message, when the server cannot be
    reached, does not answer in time, sends more than `max_bytes` or refuses. A refusal says
    what `reason` reads from its body, or else the HTTP reason phrase."""
    outcome: list[bytes | SourceUnavailable] = []

    def run() -> None:
        try:
            outcome.append(_fetch(url, source, timeout_s, max_bytes, reason))
        except SourceUnavailable as error:
            outcome.append(error)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout_s)
    if not outcome:
        raise SourceUnavailable(f"{source} did not answer within {timeout_s:g} s")
    if isinstance(outcome[0], SourceUnavailable):
        raise outcome[0]
    return outcome[0]


def _fetch(
    url: str, source: str, timeout_s: float, max_bytes: int, reason: Callable[[bytes], str | None]
) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as response:
            body = _read_limited(response, max_bytes)
    except urllib.error.HTTPError as error:
        refusal = _refusal(error, max_bytes, reason)
        raise SourceUnavailable(f"{source} answered {error.code}: {refusal}") from error
    except urllib.error.URLError as error:
        raise SourceUnavailable(f"{source} is unreachable: {error.reason}") from error
    except (OSError, http.client.HTTPException) as error:
        raise SourceUnavailable(f"{source} is unreachable: {error}") from error
    if body is None:
        raise SourceUnavailable(f"{source} sent more than {max_bytes} bytes")
    return body


def _refusal(
    error: urllib.error.HTTPError, max_bytes: int, reason: Callable[[bytes], str | None]
) -> str:
    try:
        body = _read_limited(error, max_bytes)
    except (OSError, http.client.HTTPException):
        body = None
    return (None if body is None else reason(body)) or str(error.reason)


def _read_limited(response: IO[bytes], max_bytes: int) -> bytes | None:
    """The body, or None when it is longer than `max_bytes`."""
    body = response.read(max_bytes + 1)
    return None if len(body) > max_bytes else body
