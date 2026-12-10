import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from vk_bot.cli import main
from vk_bot.store import Store
from vk_bot.vk import VKAPI
from tests.fake_vk import FakeVKServer

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.events_path = self.root / "events.json"
        self.db_path = self.root / "bot.db"
        self.events_path.write_text(
            json.dumps(
                [
                    {
                        "id": "ev-1",
                        "title": "Тестовое мероприятие",
                        "date": "2026-01-02T10:00:00+00:00",
                        "place": "Тестовый зал",
                        "description": "Описание для теста.",
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.env = {
            "VK_TOKEN": "test-token",
            "VK_GROUP_ID": "1",
            "VK_API_VERSION": "5.199",
            "DB_PATH": str(self.db_path),
            "EVENTS_FILE": str(self.events_path),
        }
        self.fake = FakeVKServer().start()
        self.addCleanup(self.fake.stop)
        self.api_patcher = mock.patch(
            "vk_bot.cli.VKAPI",
            side_effect=self._make_api,
        )
        self.api_patcher.start()
        self.addCleanup(self.api_patcher.stop)

    def _make_api(self, token, api_version):
        return VKAPI(
            token,
            api_version,
            api_base=self.fake.api_base,
            retry_delay=0,
        )

    def _update(self, text: str, user_id: int = 10, peer_id: int = 10):
        return {
            "type": "message_new",
            "object": {
                "message": {
                    "peer_id": peer_id,
                    "from_id": user_id,
                    "text": text,
                }
            },
        }

    def test_missing_configuration_returns_1(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(
                ["poll", "--once"],
                env={},
                dotenv_path=None,
            )
        self.assertEqual(code, 1)
        self.assertIn("Ошибка конфигурации", stderr.getvalue())
        self.assertIn("VK_TOKEN", stderr.getvalue())

    def test_missing_events_file_returns_1(self):
        self.events_path.unlink()
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(["remind"], env=self.env, dotenv_path=None)
        self.assertEqual(code, 1)
        self.assertIn("Ошибка афиши", stderr.getvalue())

    def test_poll_once_dry_run_prints_and_does_not_write(self):
        self.fake.long_poll_payload = {
            "ts": 12,
            "updates": [self._update("/start")],
        }
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(
                ["poll", "--once", "--dry-run"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertIn("[dry-run]", stdout.getvalue())
        self.assertIn("Привет", stdout.getvalue())
        self.assertIn("ts=12", stderr.getvalue())
        self.assertFalse(self.db_path.exists())
        self.assertEqual(self.fake.request_methods(), ["groups.getLongPollServer"])

    def test_poll_once_dry_run_remind_does_not_write(self):
        self.fake.long_poll_payload = {
            "ts": 12,
            "updates": [self._update("/напомнить ev-1")],
        }
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(
                ["poll", "--once", "--dry-run"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertFalse(self.db_path.exists())
        self.assertEqual(self.fake.request_methods(), ["groups.getLongPollServer"])

    def test_poll_once_sends_reply_and_writes_subscription(self):
        self.fake.long_poll_payload = {
            "ts": 12,
            "updates": [self._update("/напомнить ev-1")],
        }
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(
                ["poll", "--once"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertIn("messages.send", self.fake.request_methods())
        params = self.fake.last_method_params("messages.send")
        self.assertEqual(params["peer_id"], "10")
        self.assertIn("Готово", params["message"])
        with Store(self.db_path) as store:
            self.assertTrue(store.is_subscribed(10, "ev-1"))

    def test_poll_api_error_returns_1(self):
        self.fake.method_responses["groups.getLongPollServer"] = {
            "error": {"error_code": 5, "error_msg": "User authorization failed"}
        }
        stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            code = main(
                ["poll", "--once", "--dry-run"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 1)
        self.assertIn("код 5", stderr.getvalue())

    def test_remind_dry_run_prints_without_sending(self):
        with Store(self.db_path) as store:
            store.add_subscription(10, "ev-1")
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            code = main(
                ["remind", "--dry-run"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertIn("[dry-run]", stdout.getvalue())
        self.assertIn("Тестовое мероприятие", stdout.getvalue())
        self.assertEqual(self.fake.method_requests, [])
        with Store(self.db_path) as store:
            self.assertFalse(store.is_sent(10, "ev-1"))

    def test_remind_sends_and_marks(self):
        with Store(self.db_path) as store:
            store.add_subscription(10, "ev-1")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(
                ["remind"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )

        self.assertEqual(code, 0)
        self.assertEqual(self.fake.request_methods(), ["messages.send"])
        params = self.fake.last_method_params("messages.send")
        self.assertEqual(params["peer_id"], "10")
        self.assertIn("Напоминание", params["message"])
        with Store(self.db_path) as store:
            self.assertTrue(store.is_sent(10, "ev-1"))

    def test_poll_once_without_updates_returns_0(self):
        self.fake.long_poll_payload = {"ts": 13, "updates": []}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(
                ["poll", "--once"],
                env=self.env,
                dotenv_path=None,
                now=NOW,
            )
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
