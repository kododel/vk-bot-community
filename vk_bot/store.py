"""Хранение подписок и отправленных напоминаний в SQLite."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriptions (
    user_id INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, event_id)
);

CREATE TABLE IF NOT EXISTS sent_reminders (
    user_id INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (user_id, event_id)
);

CREATE INDEX IF NOT EXISTS idx_subscriptions_event
    ON subscriptions (event_id);
"""


class StoreError(RuntimeError):
    """Ошибка работы с хранилищем."""


@dataclass(frozen=True)
class Subscription:
    user_id: int
    event_id: str
    created_at: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    """Небольшая обертка над SQLite с явными операциями.

    В режиме read_only база не создается и не изменяется. Если файла нет,
    запросы работают с пустой схемой в памяти. Это нужно для --dry-run.
    """

    def __init__(self, path: Path | str, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        self._closed = False
        self._memory = False

        if read_only:
            if self.path.exists():
                uri = "file:" + quote(str(self.path.resolve())) + "?mode=ro"
                self._conn = sqlite3.connect(uri, uri=True)
            else:
                self._conn = sqlite3.connect(":memory:")
                self._memory = True
                self._conn.executescript(SCHEMA)
        else:
            parent = self.path.parent
            if parent and not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.path))
            self._conn.executescript(SCHEMA)

        self._conn.row_factory = sqlite3.Row

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._conn.close()
            self._closed = True

    def add_subscription(
        self,
        user_id: int,
        event_id: str,
        created_at: str | None = None,
    ) -> bool:
        """Добавляет подписку. Возвращает False, если она уже была."""

        self._require_writable()
        timestamp = created_at or utc_now_iso()
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO subscriptions (user_id, event_id, created_at)
            VALUES (?, ?, ?)
            """,
            (int(user_id), str(event_id), timestamp),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def remove_subscription(self, user_id: int, event_id: str) -> bool:
        """Удаляет подписку. Возвращает True, если запись была."""

        self._require_writable()
        cursor = self._conn.execute(
            "DELETE FROM subscriptions WHERE user_id = ? AND event_id = ?",
            (int(user_id), str(event_id)),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def is_subscribed(self, user_id: int, event_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM subscriptions WHERE user_id = ? AND event_id = ?",
            (int(user_id), str(event_id)),
        ).fetchone()
        return row is not None

    def list_subscriptions(self, user_id: int) -> list[Subscription]:
        rows = self._conn.execute(
            """
            SELECT user_id, event_id, created_at
            FROM subscriptions
            WHERE user_id = ?
            ORDER BY created_at ASC, event_id ASC
            """,
            (int(user_id),),
        ).fetchall()
        return [
            Subscription(
                user_id=int(row["user_id"]),
                event_id=str(row["event_id"]),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]

    def subscribers_for_event(self, event_id: str) -> list[int]:
        rows = self._conn.execute(
            "SELECT user_id FROM subscriptions WHERE event_id = ? ORDER BY user_id ASC",
            (str(event_id),),
        ).fetchall()
        return [int(row["user_id"]) for row in rows]

    def pending_subscribers(self, event_id: str) -> list[int]:
        """Подписчики, которым это напоминание еще не отправляли."""

        rows = self._conn.execute(
            """
            SELECT s.user_id
            FROM subscriptions AS s
            LEFT JOIN sent_reminders AS r
                ON r.user_id = s.user_id AND r.event_id = s.event_id
            WHERE s.event_id = ? AND r.user_id IS NULL
            ORDER BY s.user_id ASC
            """,
            (str(event_id),),
        ).fetchall()
        return [int(row["user_id"]) for row in rows]

    def mark_sent(
        self,
        user_id: int,
        event_id: str,
        sent_at: str | None = None,
    ) -> bool:
        """Отмечает напоминание отправленным. Возвращает False для повтора."""

        self._require_writable()
        timestamp = sent_at or utc_now_iso()
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO sent_reminders (user_id, event_id, sent_at)
            VALUES (?, ?, ?)
            """,
            (int(user_id), str(event_id), timestamp),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def is_sent(self, user_id: int, event_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM sent_reminders WHERE user_id = ? AND event_id = ?",
            (int(user_id), str(event_id)),
        ).fetchone()
        return row is not None

    def count_subscriptions(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS total FROM subscriptions").fetchone()
        return int(row["total"]) if row else 0

    def _require_writable(self) -> None:
        if self.read_only:
            raise StoreError("Хранилище открыто только для чтения")
