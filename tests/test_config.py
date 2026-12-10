import tempfile
import unittest
from pathlib import Path

from vk_bot.config import (
    Config,
    ConfigError,
    load_config,
    parse_dotenv,
    read_dotenv,
)


class DotenvTests(unittest.TestCase):
    def test_parse_dotenv_keeps_simple_values(self):
        values = parse_dotenv(
            """
            # комментарий
            VK_TOKEN=token-from-file
            export VK_GROUP_ID=123
            DB_PATH="data/bot.db"
            EVENTS_FILE='events.json' # подсказка
            BROKEN LINE
            """
        )

        self.assertEqual(values["VK_TOKEN"], "token-from-file")
        self.assertEqual(values["VK_GROUP_ID"], "123")
        self.assertEqual(values["DB_PATH"], "data/bot.db")
        self.assertEqual(values["EVENTS_FILE"], "events.json")

    def test_parse_dotenv_ignores_duplicates_by_last_value(self):
        values = parse_dotenv("VK_TOKEN=first\nVK_TOKEN=second\n")
        self.assertEqual(values["VK_TOKEN"], "second")

    def test_read_missing_dotenv_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(read_dotenv(Path(tmp) / "missing.env"), {})

    def test_read_dotenv_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("VK_TOKEN=abc\nVK_GROUP_ID=42\n", encoding="utf-8")
            values = read_dotenv(path)
        self.assertEqual(values, {"VK_TOKEN": "abc", "VK_GROUP_ID": "42"})


class ConfigTests(unittest.TestCase):
    def test_loads_values_from_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(
                "VK_TOKEN=test-token\n"
                "VK_GROUP_ID=777\n"
                "VK_API_VERSION=5.131\n"
                "DB_PATH=data/test.db\n"
                "EVENTS_FILE=my-events.json\n",
                encoding="utf-8",
            )
            config = load_config(env={}, dotenv_path=path)

        self.assertEqual(config.token, "test-token")
        self.assertEqual(config.group_id, 777)
        self.assertEqual(config.api_version, "5.131")
        self.assertEqual(config.db_path, Path("data/test.db"))
        self.assertEqual(config.events_file, Path("my-events.json"))

    def test_defaults_are_used_for_optional_values(self):
        config = Config.from_env(
            env={"VK_TOKEN": "token", "VK_GROUP_ID": "1"},
            dotenv_path=None,
        )
        self.assertEqual(config.api_version, "5.199")
        self.assertEqual(config.db_path, Path("bot.db"))
        self.assertEqual(config.events_file, Path("events.json"))

    def test_environment_has_priority_over_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("VK_TOKEN=file-token\nVK_GROUP_ID=10\n", encoding="utf-8")
            config = Config.from_env(
                env={"VK_TOKEN": "env-token", "VK_GROUP_ID": "20"},
                dotenv_path=path,
            )
        self.assertEqual(config.token, "env-token")
        self.assertEqual(config.group_id, 20)

    def test_empty_api_version_falls_back_to_default(self):
        config = Config.from_env(
            env={"VK_TOKEN": "token", "VK_GROUP_ID": "1", "VK_API_VERSION": ""},
            dotenv_path=None,
        )
        self.assertEqual(config.api_version, "5.199")

    def test_missing_required_values_raise_config_error(self):
        with self.assertRaises(ConfigError) as context:
            Config.from_env(env={}, dotenv_path=None)
        self.assertIn("VK_TOKEN", str(context.exception))
        self.assertIn("VK_GROUP_ID", str(context.exception))

    def test_non_numeric_group_id_is_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env(
                env={"VK_TOKEN": "token", "VK_GROUP_ID": "club1"},
                dotenv_path=None,
            )

    def test_zero_group_id_is_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env(
                env={"VK_TOKEN": "token", "VK_GROUP_ID": "0"},
                dotenv_path=None,
            )


if __name__ == "__main__":
    unittest.main()
