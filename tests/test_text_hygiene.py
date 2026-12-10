import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".json",
    ".txt",
    ".example",
    ".gitignore",
    "",
}
SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv"}


class TextHygieneTests(unittest.TestCase):
    def test_project_files_do_not_contain_long_dash(self):
        offenders = []
        for path in PROJECT_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.suffix not in TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "\u2014" in text:
                offenders.append(str(path.relative_to(PROJECT_ROOT)))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
