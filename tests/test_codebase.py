from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.codebase import explore, glob_files, grep_files


class CodebaseSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "agent.py").write_text("def conversation_search():\n    return 1\n", encoding="utf-8")
        (self.root / "src" / "ignore_me.py").write_text("SECRET = 'nope'\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("ignore_me.py\n", encoding="utf-8")
        (self.root / "src" / "notes.md").write_text("# busca\n", encoding="utf-8")
        (self.root / ".venv").mkdir()
        (self.root / ".venv" / "x.py").write_text("skip = True\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_glob_finds_py_sorted_and_skips_venv(self):
        files = glob_files(self.root, "**/*.py")
        names = [path.name for path in files]
        self.assertIn("agent.py", names)
        self.assertNotIn("x.py", names)

    def test_grep_skips_gitignore_and_returns_line(self):
        rows = grep_files(self.root, "conversation_search", output_mode="content")
        self.assertTrue(rows)
        self.assertTrue(any("agent.py" in row["path"] and "conversation_search" in row["text"] for row in rows))
        self.assertFalse(any("ignore_me.py" in row["path"] for row in rows))

    def test_explore_combines_glob_and_grep(self):
        hits = explore(self.root, "agent")
        self.assertTrue(hits)
        self.assertTrue(any(hit.kind == "code" for hit in hits))

    def test_grep_type_multiline_and_offset(self):
        (self.root / "src" / "span.py").write_text("start token\nmid\nend token\n", encoding="utf-8")
        typed = grep_files(self.root, "busca", type_name="md", output_mode="content")
        self.assertTrue(typed)
        self.assertTrue(all(row["path"].endswith(".md") for row in typed))
        multi = grep_files(self.root, r"start token.*end token", output_mode="content", multiline=True)
        self.assertTrue(any("span.py" in row["path"] for row in multi))
        empty = grep_files(self.root, "conversation_search", output_mode="files_with_matches", offset=99)
        self.assertTrue(empty)
        self.assertTrue(empty[0].get("offset_empty"))


class CodeSearchNluTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mapi.nlu import NLU

        cls.nlu = NLU({"name": "Infinite", "user": "Rodrigo"}, root=Path(__file__).resolve().parents[1], seed=1)

    def parse(self, text: str):
        return self.nlu.parse(text)

    def test_code_prompts(self):
        self.assertEqual(self.parse("procure no código conversation_search").intent, "fs_grep")
        self.assertEqual(self.parse("glob **/*.py").intent, "fs_glob")
        self.assertEqual(self.parse("explore o código de busca").intent, "code_explore")
        self.assertEqual(self.parse("busque nas conversas NLU").intent, "conversation_search")


if __name__ == "__main__":
    unittest.main()
