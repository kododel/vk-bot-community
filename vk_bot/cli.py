"""Командная строка бота сообщества."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import Config, ConfigError, load_config
from .handlers import (
    CatalogError,
    EventCatalog,
    collect_reminders,
    handle_update,
)
from .store import Store, StoreError
from .vk import VKAPI, VKError, VKLongPollError

LONG_POLL_WAIT = 25


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vk_bot",
        description="Бот сообщества ВКонтакте: афиша, подписки и напоминания.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    poll_parser = subparsers.add_parser(
        "poll",
        help="получать события Long Poll и отвечать на команды",
    )
    poll_parser.add_argument(
        "--once",
        action="store_true",
        help="выполнить один цикл Long Poll и завершиться",
    )
    poll_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="показать ответы, ничего не отправлять и не писать в базу",
    )

    remind_parser = subparsers.add_parser(
        "remind",
        help="отправить напоминания, до которых осталось меньше суток",
    )
    remind_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="показать напоминания, ничего не отправлять и не писать в базу",
    )
    return parser


def process_updates(
    updates: Sequence[dict[str, Any]],
    api: VKAPI,
    catalog: EventCatalog,
    store: Store,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
) -> int:
    """Обрабатывает обновления и отправляет ответы. Возвращает число ответов."""

    replies = 0
    for update in updates:
        reply = handle_update(update, catalog, store, dry_run=dry_run, now=now)
        if reply is None:
            continue
        replies += 1
        if dry_run:
            print(f"[dry-run] peer_id={reply.peer_id}")
            print(reply.text)
            print()
        else:
            api.send_message(reply.peer_id, reply.text)
    return replies


def _new_long_poll_session(
    api: VKAPI,
    config: Config,
) -> tuple[str, str, str | int]:
    session = api.get_long_poll_server(config.group_id)
    return str(session["server"]), str(session["key"]), session["ts"]


def _poll_with_refresh(
    api: VKAPI,
    config: Config,
    server: str,
    key: str,
    ts: str | int,
    wait: int,
) -> tuple[list[dict[str, Any]], str | int, str, str]:
    try:
        updates, new_ts = api.long_poll(server, key, ts, wait=wait)
        return updates, new_ts, server, key
    except VKLongPollError as exc:
        if exc.failed not in (1, 2, 3):
            raise
        server, key, ts = _new_long_poll_session(api, config)
        updates, new_ts = api.long_poll(server, key, ts, wait=wait)
        return updates, new_ts, server, key


def run_poll_once(
    config: Config,
    catalog: EventCatalog,
    store: Store,
    api: VKAPI,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
    wait: int = LONG_POLL_WAIT,
) -> str | int:
    """Один цикл Long Poll. Возвращает новый ts."""

    server, key, ts = _new_long_poll_session(api, config)
    updates, new_ts, _, _ = _poll_with_refresh(
        api,
        config,
        server,
        key,
        ts,
        wait,
    )
    process_updates(updates, api, catalog, store, dry_run=dry_run, now=now)
    return new_ts


def run_poll_forever(
    config: Config,
    catalog: EventCatalog,
    store: Store,
    api: VKAPI,
    *,
    dry_run: bool = False,
) -> int:
    """Бесконечный цикл Long Poll. Останавливается по Ctrl+C."""

    server, key, ts = _new_long_poll_session(api, config)
    while True:
        updates, ts, server, key = _poll_with_refresh(
            api,
            config,
            server,
            key,
            ts,
            LONG_POLL_WAIT,
        )
        process_updates(
            updates,
            api,
            catalog,
            store,
            dry_run=dry_run,
            now=datetime.now(timezone.utc),
        )
        time.sleep(1)


def run_remind(
    config: Config,
    catalog: EventCatalog,
    store: Store,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
    api: VKAPI | None = None,
) -> int:
    """Отправляет подошедшие напоминания и отмечает их в базе."""

    reminders = collect_reminders(catalog, store, now=now)
    if dry_run:
        if not reminders:
            print("Напоминаний к отправке нет.")
            return 0
        for reminder in reminders:
            print(
                f"[dry-run] peer_id={reminder.peer_id}, "
                f"event_id={reminder.event.id}"
            )
            print(reminder.text)
            print()
        return 0

    if not reminders:
        print("Напоминаний к отправке нет.")
        return 0

    client = api or VKAPI(config.token, config.api_version)
    for reminder in reminders:
        client.send_message(reminder.peer_id, reminder.text)
        store.mark_sent(reminder.user_id, reminder.event.id)
    print(f"Отправлено напоминаний: {len(reminders)}")
    return 0


def _print_config_error(exc: Exception) -> None:
    print(f"Ошибка конфигурации: {exc}", file=sys.stderr)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    dotenv_path: Path | str | None = Path(".env"),
    now: datetime | None = None,
) -> int:
    """Точка входа CLI. Возвращает 0 при успехе и 1 при ошибке."""

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(env=env, dotenv_path=dotenv_path)
    except ConfigError as exc:
        _print_config_error(exc)
        return 1

    try:
        catalog = EventCatalog.from_file(config.events_file)
    except CatalogError as exc:
        print(f"Ошибка афиши: {exc}", file=sys.stderr)
        return 1

    store: Store | None = None
    try:
        store = Store(config.db_path, read_only=bool(args.dry_run))
        if args.command == "poll":
            api = VKAPI(config.token, config.api_version)
            if args.once:
                new_ts = run_poll_once(
                    config,
                    catalog,
                    store,
                    api,
                    dry_run=args.dry_run,
                    now=now,
                )
                print(f"Long Poll завершен, ts={new_ts}", file=sys.stderr)
                return 0
            return run_poll_forever(
                config,
                catalog,
                store,
                api,
                dry_run=args.dry_run,
            )
        if args.command == "remind":
            return run_remind(
                config,
                catalog,
                store,
                dry_run=args.dry_run,
                now=now,
            )
        parser.error(f"Неизвестная команда: {args.command}")
        return 2
    except KeyboardInterrupt:
        print("Остановлено.", file=sys.stderr)
        return 0
    except (VKError, StoreError, OSError, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()
