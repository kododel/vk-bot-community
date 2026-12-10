import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from vk_bot.handlers import (
    Event,
    EventCatalog,
    IncomingMessage,
    handle_update,
    parse_command,
    parse_message_new,
    respond,
)
from vk_bot.store import Store

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def make_catalog() -> EventCatalog:
    return EventCatalog(
        [
            Event(
                id="ev-101",
                title="Ночь коротких лекций",
                date=datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc),
                place="Культурный центр",
                description="Пять коротких выступлений.",
            ),
            Event(
                id="ev-102",
                title="Выставка деталей",
                date=datetime(2026, 1, 3, 12, 0, tzinfo=timezone.utc),
                place="Галерея",
                description="Фотографии города.",
            ),
            Event(
                id="ev-000",
                title="Прошедшая встреча",
                date=datetime(2025, 12, 31, 12, 0, tzinfo=timezone.utc),
                place="Старый зал",
                description="Уже прошла.",
            ),
        ]
    )


class HandlerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "bot.db")
        self.addCleanup(self.store.close)
        self.catalog = make_catalog()

    def reply(
        self,
        text: str,
        user_id: int = 10,
        peer_id: int | None = None,
        dry_run: bool = False,
    ):
        message = IncomingMessage(
            peer_id=peer_id if peer_id is not None else user_id,
            user_id=user_id,
            text=text,
        )
        return respond(
            message,
            self.catalog,
            self.store,
            dry_run=dry_run,
            now=NOW,
        )


class ParseTests(HandlerTestCase):
    def test_parse_message_new(self):
        update = {
            "type": "message_new",
            "object": {
                "message": {
                    "peer_id": 2000000001,
                    "from_id": 55,
                    "text": "/start",
                }
            },
        }
        message = parse_message_new(update)
        self.assertIsNotNone(message)
        self.assertEqual(message.user_id, 55)
        self.assertEqual(message.peer_id, 2000000001)
        self.assertEqual(message.text, "/start")

    def test_parse_message_new_ignores_other_updates(self):
        self.assertIsNone(parse_message_new({"type": "message_edit"}))
        self.assertIsNone(parse_message_new({"type": "message_new", "object": {}}))
        self.assertIsNone(parse_message_new(None))

    def test_parse_command_with_community_mention(self):
        self.assertEqual(parse_command("/start@club777"), ("/start", ""))
        self.assertEqual(parse_command("/напомнить ev-101"), ("/напомнить", "ev-101"))
        self.assertIsNone(parse_command("привет"))

    def test_handle_update_returns_reply(self):
        update = {
            "type": "message_new",
            "object": {
                "message": {"peer_id": 10, "from_id": 10, "text": "/help"}
            },
        }
        reply = handle_update(update, self.catalog, self.store, now=NOW)
        self.assertIsNotNone(reply)
        self.assertEqual(reply.peer_id, 10)
        self.assertIn("/афиша", reply.text)


class CommandTests(HandlerTestCase):
    def test_start(self):
        reply = self.reply("/start")
        self.assertIn("Привет", reply.text)
        self.assertIn("/афиша", reply.text)

    def test_help(self):
        reply = self.reply("/help")
        for command in (
            "/start",
            "/help",
            "/афиша",
            "/напомнить",
            "/мои",
            "/отписаться",
        ):
            self.assertIn(command, reply.text)

    def test_afisha_shows_only_upcoming_events_in_order(self):
        reply = self.reply("/афиша")
        self.assertIn("Ночь коротких лекций", reply.text)
        self.assertIn("Выставка деталей", reply.text)
        self.assertNotIn("Прошедшая встреча", reply.text)
        self.assertLess(reply.text.index("ev-101"), reply.text.index("ev-102"))

    def test_afisha_handles_empty_catalog(self):
        catalog = EventCatalog([make_catalog().get("ev-000")])
        message = IncomingMessage(peer_id=10, user_id=10, text="/афиша")
        reply = respond(message, catalog, self.store, now=NOW)
        self.assertIn("пока нет", reply.text)

    def test_remind_creates_subscription(self):
        reply = self.reply("/напомнить ev-101")
        self.assertIn("Готово", reply.text)
        self.assertTrue(self.store.is_subscribed(10, "ev-101"))

    def test_remind_does_not_create_duplicate(self):
        self.reply("/напомнить ev-101")
        reply = self.reply("/напомнить ev-101")
        self.assertIn("уже подписаны", reply.text)
        self.assertEqual(self.store.count_subscriptions(), 1)

    def test_remind_accepts_event_id_in_other_case(self):
        reply = self.reply("/напомнить EV-101")
        self.assertIn("Готово", reply.text)
        self.assertTrue(self.store.is_subscribed(10, "ev-101"))

    def test_remind_requires_id(self):
        reply = self.reply("/напомнить")
        self.assertIn("/напомнить", reply.text)
        self.assertEqual(self.store.count_subscriptions(), 0)

    def test_remind_unknown_event(self):
        reply = self.reply("/напомнить ev-999")
        self.assertIn("не найдено", reply.text)
        self.assertEqual(self.store.count_subscriptions(), 0)

    def test_remind_rejects_past_event(self):
        reply = self.reply("/напомнить ev-000")
        self.assertIn("уже прошло", reply.text)
        self.assertEqual(self.store.count_subscriptions(), 0)

    def test_my_lists_subscriptions(self):
        self.reply("/напомнить ev-101")
        reply = self.reply("/мои")
        self.assertIn("Ночь коротких лекций", reply.text)
        self.assertIn("ev-101", reply.text)

    def test_my_without_subscriptions(self):
        reply = self.reply("/мои")
        self.assertIn("пока нет", reply.text)

    def test_unsubscribe(self):
        self.reply("/напомнить ev-101")
        reply = self.reply("/отписаться ev-101")
        self.assertIn("отменена", reply.text)
        self.assertFalse(self.store.is_subscribed(10, "ev-101"))

    def test_unsubscribe_without_subscription(self):
        reply = self.reply("/отписаться ev-101")
        self.assertIn("нет", reply.text)

    def test_unsubscribe_requires_id(self):
        reply = self.reply("/отписаться")
        self.assertIn("/отписаться", reply.text)

    def test_unknown_command(self):
        reply = self.reply("/weather")
        self.assertIn("/help", reply.text)

    def test_plain_text_gets_no_reply(self):
        self.assertIsNone(self.reply("просто сообщение"))


class DryRunTests(HandlerTestCase):
    def test_dry_run_remind_does_not_write(self):
        reply = self.reply("/напомнить ev-101", dry_run=True)
        self.assertIn("Готово", reply.text)
        self.assertEqual(self.store.count_subscriptions(), 0)

    def test_dry_run_unsubscribe_does_not_write(self):
        self.store.add_subscription(10, "ev-101")
        message = IncomingMessage(peer_id=10, user_id=10, text="/отписаться ev-101")
        reply = respond(message, self.catalog, self.store, dry_run=True, now=NOW)
        self.assertIn("отменена", reply.text)
        self.assertTrue(self.store.is_subscribed(10, "ev-101"))

    def test_replies_do_not_contain_long_dash(self):
        replies = [
            self.reply("/start"),
            self.reply("/help"),
            self.reply("/афиша"),
            self.reply("/напомнить"),
            self.reply("/мои"),
            self.reply("/отписаться"),
            self.reply("/unknown"),
        ]
        for reply in replies:
            if reply is not None:
                self.assertNotIn("\u2014", reply.text)


if __name__ == "__main__":
    unittest.main()
