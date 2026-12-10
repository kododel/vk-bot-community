"""Афиша, команды бота и тексты напоминаний."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .store import Store, Subscription

HELP_TEXT = (
    "Я бот сообщества. Показываю афишу, принимаю подписки и присылаю напоминания.\n\n"
    "Команды:\n"
    "/start - начать работу\n"
    "/help - эта справка\n"
    "/афиша - ближайшие мероприятия\n"
    "/напомнить <id> - подписаться на напоминание\n"
    "/мои - мои подписки\n"
    "/отписаться <id> - отменить подписку"
)

START_TEXT = (
    "Привет! Я бот сообщества.\n\n"
    "Показываю афишу мероприятий, оформляю подписки и присылаю напоминание "
    "за сутки до начала.\n\n" + HELP_TEXT
)

UNKNOWN_COMMAND_TEXT = "Неизвестная команда. Посмотрите список команд в /help."


class CatalogError(ValueError):
    """Файл афиши отсутствует или заполнен неверно."""


def as_utc(value: datetime) -> datetime:
    """Приводит дату к UTC. Даты без зоны считаются UTC."""

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_event_date(value: str) -> datetime:
    """Разбирает ISO дату мероприятия."""

    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CatalogError(f"Дата {value!r} не в формате ISO 8601") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_event_date(value: datetime) -> str:
    return value.strftime("%d.%m.%Y %H:%M")


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    date: datetime
    place: str
    description: str


class EventCatalog:
    """Афиша, загруженная из JSON."""

    def __init__(self, events: Iterable[Event]) -> None:
        items = list(events)
        seen: set[str] = set()
        for event in items:
            key = event.id.casefold()
            if key in seen:
                raise CatalogError(f"Повторяющийся id мероприятия: {event.id}")
            seen.add(key)
        self._events = tuple(sorted(items, key=lambda item: (item.date, item.id)))
        self._by_id = {event.id.casefold(): event for event in self._events}

    @classmethod
    def from_file(cls, path: Path | str) -> "EventCatalog":
        file_path = Path(path)
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CatalogError(f"Не удалось прочитать файл афиши {file_path}: {exc}") from exc

        try:
            raw = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise CatalogError(f"Файл афиши {file_path} не является корректным JSON") from exc
        if not isinstance(raw, list):
            raise CatalogError("Файл афиши должен содержать массив мероприятий")

        events: list[Event] = []
        for index, item in enumerate(raw, start=1):
            if not isinstance(item, dict):
                raise CatalogError(f"Мероприятие {index} должно быть объектом")
            missing = [
                field
                for field in ("id", "title", "date", "place", "description")
                if not isinstance(item.get(field), str) or not item.get(field, "").strip()
            ]
            if missing:
                raise CatalogError(
                    f"В мероприятии {index} не заполнены поля: " + ", ".join(missing)
                )
            events.append(
                Event(
                    id=item["id"].strip(),
                    title=item["title"].strip(),
                    date=parse_event_date(item["date"]),
                    place=item["place"].strip(),
                    description=item["description"].strip(),
                )
            )
        return cls(events)

    @property
    def events(self) -> tuple[Event, ...]:
        return self._events

    def get(self, event_id: str) -> Event | None:
        return self._by_id.get(event_id.strip().casefold())

    def upcoming(self, now: datetime | None = None) -> list[Event]:
        moment = as_utc(now or datetime.now(timezone.utc))
        return [event for event in self._events if as_utc(event.date) >= moment]

    def due_for_reminder(
        self,
        now: datetime | None = None,
        horizon: timedelta = timedelta(days=1),
    ) -> list[Event]:
        moment = as_utc(now or datetime.now(timezone.utc))
        due: list[Event] = []
        for event in self._events:
            left = as_utc(event.date) - moment
            if timedelta(0) < left < horizon:
                due.append(event)
        return due


@dataclass(frozen=True)
class IncomingMessage:
    peer_id: int
    user_id: int
    text: str


@dataclass(frozen=True)
class Reply:
    peer_id: int
    text: str


@dataclass(frozen=True)
class Reminder:
    user_id: int
    peer_id: int
    event: Event
    text: str


def parse_message_new(update: Any) -> IncomingMessage | None:
    """Достает сообщение из update типа message_new."""

    if not isinstance(update, dict) or update.get("type") != "message_new":
        return None
    obj = update.get("object")
    if not isinstance(obj, dict):
        return None
    message = obj.get("message")
    if not isinstance(message, dict):
        return None

    peer_id = message.get("peer_id")
    if not isinstance(peer_id, int) or isinstance(peer_id, bool):
        return None
    from_id = message.get("from_id")
    user_id = from_id if isinstance(from_id, int) and not isinstance(from_id, bool) else peer_id
    text = message.get("text", "")
    if not isinstance(text, str):
        text = ""
    return IncomingMessage(peer_id=peer_id, user_id=user_id, text=text)


def parse_command(text: str) -> tuple[str, str] | None:
    """Разбирает команду вида /help или /start@club123."""

    cleaned = text.strip()
    if not cleaned.startswith("/"):
        return None
    parts = cleaned.split(maxsplit=1)
    command = parts[0].lower()
    if "@" in command:
        command = command.split("@", 1)[0]
    argument = parts[1].strip() if len(parts) > 1 else ""
    return command, argument


def format_event_card(event: Event, index: int | None = None) -> str:
    prefix = f"{index}. " if index is not None else ""
    return (
        f"{prefix}{event.title}\n"
        f"Когда: {format_event_date(event.date)}\n"
        f"Где: {event.place}\n"
        f"{event.description}\n"
        f"ID: {event.id}"
    )


def afisha_text(catalog: EventCatalog, now: datetime | None = None) -> str:
    events = catalog.upcoming(now=now)
    if not events:
        return "Ближайших мероприятий пока нет. Загляните позже."
    cards = [format_event_card(event, index) for index, event in enumerate(events, start=1)]
    return (
        "Ближайшие мероприятия:\n\n"
        + "\n\n".join(cards)
        + "\n\nЧтобы получать напоминание, отправьте /напомнить <id>."
    )


def reminder_text(event: Event) -> str:
    return (
        "Напоминание о мероприятии\n\n"
        f"«{event.title}»\n"
        f"Когда: {format_event_date(event.date)}\n"
        f"Где: {event.place}\n\n"
        "Скоро начало. До встречи!"
    )


def _subscription_reply(event: Event) -> str:
    return (
        f"Готово. Подписка на «{event.title}» оформлена.\n"
        f"Когда: {format_event_date(event.date)}\n"
        "Пришлю напоминание за сутки до начала."
    )


def _my_subscriptions_text(
    catalog: EventCatalog,
    subscriptions: list[Subscription],
) -> str:
    if not subscriptions:
        return "У вас пока нет подписок. Откройте /афиша и выберите мероприятие."

    lines: list[str] = []
    for index, subscription in enumerate(subscriptions, start=1):
        event = catalog.get(subscription.event_id)
        if event is None:
            lines.append(f"{index}. Мероприятие с ID {subscription.event_id} больше не в афише.")
            continue
        lines.append(
            f"{index}. {event.title}\n"
            f"   Когда: {format_event_date(event.date)}\n"
            f"   Где: {event.place}\n"
            f"   ID: {event.id}"
        )
    return "Ваши подписки:\n\n" + "\n\n".join(lines)


def respond(
    message: IncomingMessage,
    catalog: EventCatalog,
    store: Store,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
) -> Reply | None:
    """Возвращает ответ на сообщение или None, если отвечать не нужно."""

    parsed = parse_command(message.text)
    if parsed is None:
        return None
    command, argument = parsed

    if command == "/start":
        return Reply(peer_id=message.peer_id, text=START_TEXT)
    if command == "/help":
        return Reply(peer_id=message.peer_id, text=HELP_TEXT)
    if command == "/афиша":
        return Reply(peer_id=message.peer_id, text=afisha_text(catalog, now=now))
    if command == "/напомнить":
        return Reply(peer_id=message.peer_id, text=_subscribe_text(message, catalog, store, argument, dry_run, now))
    if command == "/мои":
        subscriptions = store.list_subscriptions(message.user_id)
        return Reply(
            peer_id=message.peer_id,
            text=_my_subscriptions_text(catalog, subscriptions),
        )
    if command == "/отписаться":
        return Reply(peer_id=message.peer_id, text=_unsubscribe_text(message, catalog, store, argument, dry_run))
    return Reply(peer_id=message.peer_id, text=UNKNOWN_COMMAND_TEXT)


def _subscribe_text(
    message: IncomingMessage,
    catalog: EventCatalog,
    store: Store,
    argument: str,
    dry_run: bool,
    now: datetime | None,
) -> str:
    if not argument:
        return "Укажите id мероприятия. Например: /напомнить ev-101"
    event = catalog.get(argument)
    if event is None:
        return f"Мероприятие с id {argument} не найдено. Посмотрите /афиша."
    moment = as_utc(now or datetime.now(timezone.utc))
    if as_utc(event.date) <= moment:
        return f"Мероприятие «{event.title}» уже прошло, напоминание не нужно."

    if dry_run:
        already = store.is_subscribed(message.user_id, event.id)
    else:
        already = not store.add_subscription(message.user_id, event.id)
    if already:
        return f"Вы уже подписаны на «{event.title}». Напоминание придет за сутки до начала."
    return _subscription_reply(event)


def _unsubscribe_text(
    message: IncomingMessage,
    catalog: EventCatalog,
    store: Store,
    argument: str,
    dry_run: bool,
) -> str:
    if not argument:
        return "Укажите id мероприятия. Например: /отписаться ev-101"
    event = catalog.get(argument)
    event_title = event.title if event is not None else argument
    event_id = event.id if event is not None else argument

    if dry_run:
        removed = store.is_subscribed(message.user_id, event_id)
    else:
        removed = store.remove_subscription(message.user_id, event_id)
    if not removed:
        return f"Подписки на «{event_title}» нет."
    return f"Подписка на «{event_title}» отменена."


def handle_update(
    update: Any,
    catalog: EventCatalog,
    store: Store,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
) -> Reply | None:
    """Разбирает update и возвращает ответ для отправки."""

    message = parse_message_new(update)
    if message is None:
        return None
    return respond(message, catalog, store, dry_run=dry_run, now=now)


def collect_reminders(
    catalog: EventCatalog,
    store: Store,
    *,
    now: datetime | None = None,
    horizon: timedelta = timedelta(days=1),
) -> list[Reminder]:
    """Собирает напоминания, которые пора отправить."""

    reminders: list[Reminder] = []
    for event in catalog.due_for_reminder(now=now, horizon=horizon):
        text = reminder_text(event)
        for user_id in store.pending_subscribers(event.id):
            reminders.append(
                Reminder(
                    user_id=user_id,
                    peer_id=user_id,
                    event=event,
                    text=text,
                )
            )
    return reminders
