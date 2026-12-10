"""Минимальный клиент VK API на стандартной библиотеке."""

from __future__ import annotations

import json
import random
import socket
import time
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_API_BASE = "https://api.vk.com/method"
USER_AGENT = "vk-bot-community/1.0"


class VKError(RuntimeError):
    """Базовая ошибка клиента VK."""


class VKAPIError(VKError):
    """VK API вернул ошибку или некорректный ответ."""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"VK API, код {code}: {message}")


class VKNetworkError(VKError):
    """Не удалось выполнить HTTP запрос."""


class VKLongPollError(VKError):
    """Long Poll сообщил о необходимости обновить сессию."""

    def __init__(self, failed: int, ts: str | int | None = None) -> None:
        self.failed = failed
        self.ts = ts
        super().__init__(f"Long Poll вернул failed={failed}")


class VKAPI:
    """Клиент методов VK API и Long Poll."""

    def __init__(
        self,
        token: str,
        api_version: str = "5.199",
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout: float = 30.0,
        attempts: int = 3,
        retry_delay: float = 0.5,
        opener: Callable[..., Any] | None = None,
        sleeper: Callable[[float], None] | None = None,
        random_id_factory: Callable[[], int] | None = None,
    ) -> None:
        if not token:
            raise VKAPIError(-1, "Не задан токен доступа")
        self.token = token
        self.api_version = api_version
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self.attempts = max(1, int(attempts))
        self.retry_delay = max(0.0, float(retry_delay))
        self._opener = opener or urlopen
        self._sleep = sleeper or time.sleep
        self._random_id = random_id_factory or (
            lambda: random.SystemRandom().randint(1, 2_147_483_647)
        )

    def method_url(self, method: str) -> str:
        """Возвращает URL метода VK API."""

        return f"{self.api_base}/{method.lstrip('/')}"

    def method_params(self, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Добавляет к параметрам токен и версию API."""

        result: dict[str, Any] = dict(params or {})
        result["access_token"] = self.token
        result["v"] = self.api_version
        return result

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Вызывает метод VK API через POST и возвращает поле response."""

        data = urlencode(self.method_params(params)).encode("utf-8")
        request = Request(
            self.method_url(method),
            data=data,
            headers={"User-Agent": USER_AGENT},
            method="POST",
        )
        payload = self._request_json(request, timeout=self.timeout)
        if "error" in payload:
            error = payload.get("error") or {}
            code = error.get("error_code", -1)
            message = str(error.get("error_msg", "неизвестная ошибка"))
            try:
                error_code = int(code)
            except (TypeError, ValueError):
                error_code = -1
            raise VKAPIError(error_code, message)
        if "response" not in payload:
            raise VKAPIError(-1, "VK API не вернул поле response")
        return payload["response"]

    def get_long_poll_server(self, group_id: int) -> dict[str, Any]:
        """Запрашивает адрес и ключ Long Poll для сообщества."""

        response = self.call("groups.getLongPollServer", {"group_id": int(group_id)})
        if not isinstance(response, dict):
            raise VKAPIError(-1, "groups.getLongPollServer вернул неверный ответ")
        for field in ("server", "key", "ts"):
            if field not in response:
                raise VKAPIError(-1, f"groups.getLongPollServer не вернул поле {field}")
        return response

    def long_poll_url(
        self,
        server: str,
        key: str,
        ts: str | int,
        wait: int = 25,
    ) -> str:
        """Собирает GET адрес Long Poll с параметрами a_check."""

        params = {
            "act": "a_check",
            "key": key,
            "ts": ts,
            "wait": int(wait),
        }
        separator = "&" if "?" in server else "?"
        return f"{server}{separator}{urlencode(params)}"

    def long_poll(
        self,
        server: str,
        key: str,
        ts: str | int,
        wait: int = 25,
    ) -> tuple[list[dict[str, Any]], str | int]:
        """Делает один запрос к Long Poll и возвращает обновления и новый ts."""

        request = Request(
            self.long_poll_url(server, key, ts, wait),
            headers={"User-Agent": USER_AGENT},
            method="GET",
        )
        payload = self._request_json(
            request,
            timeout=max(self.timeout, float(wait) + 10.0),
        )
        if "failed" in payload:
            try:
                failed = int(payload["failed"])
            except (TypeError, ValueError):
                failed = -1
            raise VKLongPollError(failed, payload.get("ts"))

        raw_updates = payload.get("updates", [])
        if not isinstance(raw_updates, list):
            raise VKAPIError(-1, "Long Poll вернул неверный список updates")
        new_ts = payload.get("ts")
        if new_ts is None:
            raise VKAPIError(-1, "Long Poll не вернул новый ts")
        updates = [item for item in raw_updates if isinstance(item, dict)]
        return updates, new_ts

    def send_message(
        self,
        peer_id: int,
        message: str,
        random_id: int | None = None,
    ) -> Any:
        """Отправляет сообщение пользователю или в беседу."""

        return self.call(
            "messages.send",
            {
                "peer_id": int(peer_id),
                "message": message,
                "random_id": self._random_id() if random_id is None else int(random_id),
            },
        )

    def _request_json(self, request: Request, timeout: float) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                with self._opener(request, timeout=timeout) as response:
                    body = response.read()
                return self._decode_json(body)
            except HTTPError as exc:
                body = exc.read()
                payload = self._try_decode_json(body)
                if isinstance(payload, dict) and "error" in payload:
                    error = payload.get("error") or {}
                    try:
                        code = int(error.get("error_code", -1))
                    except (TypeError, ValueError):
                        code = -1
                    raise VKAPIError(code, str(error.get("error_msg", "ошибка HTTP")))
                last_error = VKNetworkError(f"HTTP {exc.code}")
                if exc.code < 500 or attempt >= self.attempts:
                    raise last_error from exc
            except (URLError, TimeoutError, socket.timeout, OSError) as exc:
                last_error = VKNetworkError(f"Сетевая ошибка: {exc}")
                if attempt >= self.attempts:
                    raise last_error from exc
            except json.JSONDecodeError as exc:
                raise VKAPIError(-1, "VK вернул ответ не в формате JSON") from exc

            if attempt < self.attempts:
                self._sleep(self.retry_delay)

        raise last_error or VKNetworkError("Не удалось выполнить запрос")

    @staticmethod
    def _decode_json(body: bytes) -> dict[str, Any]:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise VKAPIError(-1, "VK вернул ответ не в формате JSON") from exc
        if not isinstance(payload, dict):
            raise VKAPIError(-1, "VK вернул JSON не в формате объекта")
        return payload

    @staticmethod
    def _try_decode_json(body: bytes) -> Any:
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
