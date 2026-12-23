"""A local stand-in for the Black Forest Labs API, shaped after its OpenAPI schema
(https://api.bfl.ai/openapi.json) and docs.bfl.ai.

`POST /v1/<path of a model>` checks the `x-key` header, records the JSON body and answers
`{"id", "polling_url"}`. `GET /v1/get_result?id=...` walks through `statuses`, one per poll,
and repeats the last; a `Ready` answer carries `result.sample`, a URL on this server that
serves `image` without asking for a key, like BFL's signed delivery URLs. `GET /v1/credits`
answers `{"credits": ...}` for the key and 403 for any other, as BFL does.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = "bfl_test_key"
TASK_ID = "task-123"
JPEG = b"\xff\xd8\xff\xe0fake jpeg bytes\xff\xd9"


@dataclass
class Reply:
    status: int
    body: bytes
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict[str, str])


def reply(status: int, body: object, **headers: str) -> Reply:
    return Reply(status, json.dumps(body).encode(), headers=headers)


def redirect(location: str) -> Reply:
    return Reply(302, b"", headers={"Location": location})


@dataclass
class FakeBfl:
    base_url: str = ""
    statuses: list[str] = field(default_factory=lambda: ["Pending", "Ready"])
    submit_reply: Reply | None = None
    """Replaces the normal submit answer, e.g. a 402 or 422."""
    poll_replies: list[Reply] = field(default_factory=list[Reply])
    """Answers used, in order, before the scripted statuses: e.g. a 429 or a 503."""
    download_replies: list[Reply] = field(default_factory=list[Reply])
    """Answers used, in order, before the image is served: e.g. a 503."""
    poll_extra: dict[str, object] = field(default_factory=dict[str, object])
    """Fields added to every poll answer, e.g. an error message."""
    submit_extra: dict[str, object] = field(default_factory=dict[str, object])
    """Fields added to the submit answer, e.g. its cost."""
    polling_url: str | None = None
    sample_url: str | None = None
    image: bytes = JPEG
    image_type: str = "image/jpeg"
    submitted: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    submit_paths: list[str] = field(default_factory=list[str])
    poll_keys: list[str | None] = field(default_factory=list[str | None])
    download_keys: list[str | None] = field(default_factory=list[str | None])
    elsewhere_keys: list[str | None] = field(default_factory=list[str | None])
    """Keys sent to `/elsewhere/`, a path that stands in for a host that is not BFL's."""
    polls: int = 0
    credits: float = 1234.5
    credits_reply: Reply | None = None
    """Replaces the answer to a credits request with the key, e.g. a 503."""
    credit_requests: int = 0

    def ready_answer(self) -> dict[str, object]:
        return {
            "id": TASK_ID,
            "status": "Ready",
            "result": {
                "sample": f"{self.base_url}/delivery/{TASK_ID}/sample.jpeg"
                if self.sample_url is None
                else self.sample_url,
                "prompt": "…",
                "seed": 1234567890,
            },
        }


@contextmanager
def running() -> Generator[FakeBfl]:
    fake = FakeBfl()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            fake.submit_paths.append(self.path)
            if self.headers.get("x-key") != API_KEY:
                return self._send(reply(401, {"detail": "Not authenticated"}))
            length = int(self.headers.get("Content-Length", "0"))
            fake.submitted.append(json.loads(self.rfile.read(length)))
            if fake.submit_reply is not None:
                return self._send(fake.submit_reply)
            polling_url = fake.polling_url or f"{fake.base_url}/v1/get_result?id={TASK_ID}"
            self._send(reply(200, {"id": TASK_ID, "polling_url": polling_url} | fake.submit_extra))

        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path)
            if path.path == "/v1/get_result":
                fake.poll_keys.append(self.headers.get("x-key"))
                fake.polls += 1
                if fake.poll_replies:
                    return self._send(fake.poll_replies.pop(0))
                if urllib.parse.parse_qs(path.query).get("id") != [TASK_ID]:
                    return self._send(reply(200, {"id": None, "status": "Task not found"}))
                status = fake.statuses.pop(0) if len(fake.statuses) > 1 else fake.statuses[0]
                answer = (
                    fake.ready_answer() if status == "Ready" else {"id": TASK_ID, "status": status}
                )
                return self._send(reply(200, answer | fake.poll_extra))
            if path.path == "/v1/credits":
                fake.credit_requests += 1
                if self.headers.get("x-key") != API_KEY:
                    return self._send(reply(403, {"detail": "Not authenticated"}))
                return self._send(fake.credits_reply or reply(200, {"credits": fake.credits}))
            if path.path.startswith("/elsewhere/"):
                fake.elsewhere_keys.append(self.headers.get("x-key"))
                return self._send(reply(200, fake.ready_answer()))
            if path.path.startswith("/delivery/"):
                fake.download_keys.append(self.headers.get("x-key"))
                if fake.download_replies:
                    return self._send(fake.download_replies.pop(0))
                return self._send(Reply(200, fake.image, fake.image_type))
            self._send(reply(404, {"detail": "Not Found"}))

        def _send(self, answer: Reply) -> None:
            self.send_response(answer.status)
            self.send_header("Content-Type", answer.content_type)
            self.send_header("Content-Length", str(len(answer.body)))
            for name, value in answer.headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(answer.body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.base_url = f"http://127.0.0.1:{httpd.server_port}"
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()
