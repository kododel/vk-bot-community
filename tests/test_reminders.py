import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vk_bot.cli import run_remind
from vk_bot.config import Config
from vk_bot.handlers import Event, EventCatalog, collect_reminders
from vk_bot.store import Store
from vk_bot.vk import VKAPI, VKAPIError
from tests.fake_vk import FakeVKServer

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def make_catalog() -> EventCatalog:
    return EventCatalog(
        [
            Event(
                id="ev-due",
                title="Скоро начнется",
                date=NOW + timedelta(hours=5),
                place="Зал",
                description="Событие в пределах суток.",
            ),
            Event(
                id="ev-later",
                title="Через двое суток",
                date=NOW + timedelta(hours=30),
                place="Зал",
                description="Событие позже суток.",
            ),
            Event(
                id="ev-edge",
                title="Ровно через сутки",
                date=NOW + timedelta(hours=24),
                place="Зал",
                description="Граница окна.",
            ),
            Event(
                id="ev-past",
                title="Уже прошло",
                date=NOW - timedelta(hours=1),
                place="Зал",
                description="Прошедшее событие.",
            ),
        ]
    )


class ReminderCollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bot.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.catalog = make_catalog()
        self.store.add_subscription(10, "ev-due")
        self.store.add_subscription(20, "ev-due")
        self.store.add_subscription(10, "ev-later")
        self.store.add_subscription(30, "ev-edge")
        self.store.add_subscription(40, "ev-past")

    def test_collects_only_events_within_next_day(self):
        reminders = collect_reminders(self.catalog, self.store, now=NOW)
        event_ids = {reminder.event.id for reminder in reminders}
        user_ids = {reminder.user_id for reminder in reminders}

        self.assertEqual(event_ids, {"ev-due"})
        self.assertEqual(user_ids, {10, 20})

    def test_sent_reminder_is_not_collected_again(self):
        self.store.mark_sent(10, "ev-due")
        reminders = collect_reminders(self.catalog, self.store, now=NOW)
        self.assertEqual([reminder.user_id for reminder in reminders], [20])

    def test_reminder_text_has_event_details(self):
        reminders = collect_reminders(self.catalog, self.store, now=NOW)
        text = reminders[0].text
        self.assertIn("Скоро начнется", text)
        self.assertIn("Когда:", text)
        self.assertIn("Где:", text)
        self.assertNotIn("\u2014", text)


class RemindCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "bot.db"
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.catalog = make_catalog()
        self.store.add_subscription(10, "ev-due")
        self.store.add_subscription(20, "ev-due")

        self.fake = FakeVKServer().start()
        self.addCleanup(self.fake.stop)
        self.api = VKAPI(
            "test-token",
            api_base=self.fake.api_base,
            retry_delay=0,
        )
        self.config = Config(
            token="test-token",
            group_id=1,
            db_path=self.db_path,
            events_file=Path("events.json"),
        )

    def test_remind_sends_and_marks(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_remind(
                self.config,
                self.catalog,
                self.store,
                now=NOW,
                api=self.api,
            )

        self.assertEqual(code, 0)
        self.assertEqual(len(self.fake.method_requests), 2)
        self.assertTrue(self.store.is_sent(10, "ev-due"))
        self.assertTrue(self.store.is_sent(20, "ev-due"))
        self.assertIn("Отправлено напоминаний: 2", output.getvalue())

    def test_remind_does_not_send_twice(self):
        run_remind(self.config, self.catalog, self.store, now=NOW, api=self.api)
        with redirect_stdout(io.StringIO()):
            code = run_remind(
                self.config,
                self.catalog,
                self.store,
                now=NOW,
                api=self.api,
            )

        self.assertEqual(code, 0)
        self.assertEqual(len(self.fake.method_requests), 2)
        self.assertEqual(
            self.fake.request_methods().count("messages.send"),
            2,
        )

    def test_api_error_does_not_mark_reminder(self):
        self.fake.method_responses["messages.send"] = {
            "error": {"error_code": 10, "error_msg": "Internal server error"}
        }
        with self.assertRaises(VKAPIError):
            run_remind(
                self.config,
                self.catalog,
                self.store,
                now=NOW,
                api=self.api,
            )
        self.assertFalse(self.store.is_sent(10, "ev-due"))

    def test_dry_run_prints_without_sending_or_marking(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_remind(
                self.config,
                self.catalog,
                self.store,
                dry_run=True,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertEqual(self.fake.method_requests, [])
        self.assertIn("[dry-run]", output.getvalue())
        self.assertIn("Скоро начнется", output.getvalue())
        self.assertFalse(self.store.is_sent(10, "ev-due"))

    def test_dry_run_without_database_does_not_create_file(self):
        missing_path = Path(self.tmp.name) / "missing.db"
        store = Store(missing_path, read_only=True)
        self.addCleanup(store.close)
        with redirect_stdout(io.StringIO()):
            code = run_remind(
                self.config,
                self.catalog,
                store,
                dry_run=True,
                now=NOW,
            )
        self.assertEqual(code, 0)
        self.assertFalse(missing_path.exists())


if __name__ == "__main__":
    unittest.main()
