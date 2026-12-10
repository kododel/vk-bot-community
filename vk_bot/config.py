"""Загрузка настроек бота из окружения и файла .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_API_VERSION = "5.199"
DEFAULT_DB_PATH = "bot.db"
DEFAULT_EVENTS_FILE = "events.json"


class ConfigError(ValueError):
    """Настройки отсутствуют или заполнены неверно."""


def parse_dotenv(text: str) -> dict[str, str]:
    """Разбирает простое подмножество формата .env.

    Поддерживаются строки KEY=VALUE, комментарии, пустые строки,
    необязательный префикс export и значения в одинарных или двойных кавычках.
    Подстановка переменных и многострочные значения не поддерживаются.
    """

    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):
            quote_char = value[0]
            closing = value.find(quote_char, 1)
            if closing >= 0:
                value = value[1:closing]
        else:
            comment_at = value.find(" #")
            if comment_at >= 0:
                value = value[:comment_at].rstrip()
        values[key] = value
    return values


def read_dotenv(path: Path | str) -> dict[str, str]:
    """Читает .env, если файл существует."""

    dotenv_path = Path(path)
    try:
        text = dotenv_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ConfigError(f"Не удалось прочитать файл .env: {exc}") from exc
    return parse_dotenv(text)


@dataclass(frozen=True)
class Config:
    """Проверенные настройки приложения."""

    token: str
    group_id: int
    api_version: str = DEFAULT_API_VERSION
    db_path: Path = Path(DEFAULT_DB_PATH)
    events_file: Path = Path(DEFAULT_EVENTS_FILE)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        dotenv_path: Path | str | None = Path(".env"),
    ) -> "Config":
        """Собирает настройки, отдавая приоритет переменным окружения."""

        values: dict[str, str] = {}
        if dotenv_path is not None:
            values.update(read_dotenv(dotenv_path))

        source = os.environ if env is None else env
        values.update({key: value for key, value in source.items() if value is not None})

        token = values.get("VK_TOKEN", "").strip()
        raw_group_id = values.get("VK_GROUP_ID", "").strip()

        missing: list[str] = []
        if not token:
            missing.append("VK_TOKEN")
        if not raw_group_id:
            missing.append("VK_GROUP_ID")
        if missing:
            raise ConfigError("Не заданы обязательные переменные: " + ", ".join(missing))

        try:
            group_id = int(raw_group_id)
        except ValueError as exc:
            raise ConfigError("VK_GROUP_ID должен быть целым положительным числом") from exc
        if group_id <= 0:
            raise ConfigError("VK_GROUP_ID должен быть целым положительным числом")

        api_version = values.get("VK_API_VERSION", "").strip() or DEFAULT_API_VERSION
        db_path = Path(values.get("DB_PATH", "").strip() or DEFAULT_DB_PATH)
        events_file = Path(values.get("EVENTS_FILE", "").strip() or DEFAULT_EVENTS_FILE)

        return cls(
            token=token,
            group_id=group_id,
            api_version=api_version,
            db_path=db_path,
            events_file=events_file,
        )


def load_config(
    env: Mapping[str, str] | None = None,
    dotenv_path: Path | str | None = Path(".env"),
) -> Config:
    """Удобная обертка над Config.from_env."""

    return Config.from_env(env=env, dotenv_path=dotenv_path)
