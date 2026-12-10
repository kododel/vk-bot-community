"""Локальный HTTP сервер, который имитирует VK API и Long Poll."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse


class FakeVKServer:
    """Небольшой сервер для офлайн тестов.

    Поддерживает POST /method/<method> и GET /lp. Все запросы записываются,
    поэтому тесты могут проверить параметры без обращения к VK.
    """

    def __init__(self) -> None:
        self.method_requests: list[tuple[str, dict[str, str]]] = []
        self.long_poll_requests: list[dict[str, str]] = []
        self.method_responses: dict[str, dict[str, Any]] = {}
        self.long_poll_payload: dict[str, Any] = {"ts": 11, "updates": []}
        self.fail_method_times: dict[str, int] = {}
        self.fail_status = 500

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self._httpd.owner = self
        self._thread = threading.Thread(
            target=lambda: self._httpd.serve_forever(poll_interval=0.01),
            daemon=True,
        )

    @property
    def api_base(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/method"

    @property
    def long_poll_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/lp"

    def start(self) -> "FakeVKServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)

    def __enter__(self) -> "FakeVKServer":
        return self.start()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()

    def request_methods(self) -> list[str]:
        return [name for name, _ in self.method_requests]

    def last_method_params(self, method: str) -> dict[str, str]:
        for name, params in reversed(self.method_requests):
            if name == method:
                return params
        raise AssertionError(f"Метод {method} не вызывался")

    def payload_for(self, method: str) -> dict[str, Any]:
        if method in self.method_responses:
            return self.method_responses[method]
        if method == "groups.getLongPollServer":
            return {
                "response": {
                    "server": self.long_poll_url,
                    "key": "test-key",
                    "ts": 10,
                }
            }
        if method == "messages.send":
            return {"response": 1}
        return {"response": {}}


class _FakeHandler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer
    owner: FakeVKServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        owner = self.server.owner
        parsed = urlparse(self.path)
        method = parsed.path.rsplit("/", 1)[-1]
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        params = {key: values[-1] for key, values in parse_qs(body).items()}
        owner.method_requests.append((method, params))

        remaining_failures = owner.fail_method_times.get(method, 0)
        if remaining_failures > 0:
            owner.fail_method_times[method] = remaining_failures - 1
            self.send_response(owner.fail_status)
            self.end_headers()
            return

        payload = owner.payload_for(method)
        self._send_json(payload)

    def do_GET(self) -> None:
        owner = self.server.owner
        parsed = urlparse(self.path)
        params = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
        owner.long_poll_requests.append(params)
        self._send_json(owner.long_poll_payload)

    def _send_json(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
