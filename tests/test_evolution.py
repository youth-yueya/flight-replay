import io
import sqlite3
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import backend.evolution as evolution


class FakeUpload:
    def __init__(self, filename, raw):
        self.filename = filename
        self.file = io.BytesIO(raw)


def make_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class EvolutionTests(unittest.TestCase):
    def test_prepare_table(self):
        with TemporaryDirectory() as tmp:
            database = Path(tmp) / "test.sqlite3"
            with closing(sqlite3.connect(database)) as connection, connection:
                evolution.prepare_evolution_table(connection)
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("evolution_session", tables)

    def test_safe_name(self):
        self.assertEqual(evolution._safe_name("SkateGuard_v4.0.0"), "SkateGuard_v4.0.0")
        self.assertEqual(evolution._safe_name("a/b:c*d"), "a_b_c_d")
        self.assertEqual(evolution._safe_name(""), "evolution")

    def test_clean_rel(self):
        self.assertEqual(evolution._clean_rel("/abs/player.py"), "abs/player.py")
        self.assertEqual(evolution._clean_rel("../evil/player.py"), "evil/player.py")
        self.assertEqual(evolution._clean_rel("my_bt\\player.py"), "my_bt/player.py")

    def test_save_package_preserves_structure(self):
        with TemporaryDirectory() as tmp:
            original = evolution.EVOLUTION_DIR
            try:
                evolution.EVOLUTION_DIR = Path(tmp)
                path = evolution._save_package("SkateGuard_v4", [
                    {"path": "my_bt/player.py", "content": "print('hi')\n"},
                    {"path": "my_bt/tree.py", "content": "class Tree: pass\n"},
                ])
                self.assertTrue(Path(path).is_file())
                with zipfile.ZipFile(path) as archive:
                    names = archive.namelist()
                    self.assertIn("my_bt/player.py", names)
                    self.assertIn("my_bt/tree.py", names)
                    self.assertEqual(archive.read("my_bt/player.py").decode("utf-8"), "print('hi')\n")
                    self.assertEqual(archive.read("my_bt/tree.py").decode("utf-8"), "class Tree: pass\n")
            finally:
                evolution.EVOLUTION_DIR = original

    def test_merge_package(self):
        merged = evolution._merge_package(
            [{"path": "my_bt/player.py", "content": "old_p"},
             {"path": "my_bt/tree.py", "content": "t"}],
            [{"path": "my_bt/player.py", "content": "new_p"},
             {"path": "my_bt/new.py", "content": "n"}],
        )
        by_path = {entry["path"]: entry["content"] for entry in merged}
        self.assertEqual(by_path["my_bt/player.py"], "new_p")
        self.assertEqual(by_path["my_bt/tree.py"], "t")
        self.assertEqual(by_path["my_bt/new.py"], "n")

    def test_merge_package_matches_dropped_prefix(self):
        # 大模型漏写顶层目录前缀：改动路径要按后缀落到原文件，而不是变成根目录死文件
        merged = evolution._merge_package(
            [{"path": "SkateGuard_v3_2_1/selective62_core/settings.py", "content": "old"},
             {"path": "SkateGuard_v3_2_1/player.py", "content": "p"}],
            [{"path": "selective62_core/settings.py", "content": "new"}],
        )
        by_path = {entry["path"]: entry["content"] for entry in merged}
        self.assertEqual(by_path["SkateGuard_v3_2_1/selective62_core/settings.py"], "new")
        self.assertEqual(by_path["SkateGuard_v3_2_1/player.py"], "p")
        self.assertNotIn("selective62_core/settings.py", by_path)

    def test_parse_files_accepts_list(self):
        files = evolution._parse_files([
            {"path": "a.py", "content": "x"},
            {"path": "b.py", "content": "y"},
        ])
        self.assertEqual([f["path"] for f in files], ["a.py", "b.py"])

    def test_parse_files_accepts_string(self):
        files = evolution._parse_files("print('hi')")
        self.assertEqual(files, [{"path": "player.py", "content": "print('hi')"}])

    def test_parse_used(self):
        insights = [
            {"id": "a", "insight": "A"},
            {"id": "b", "insight": "B"},
            {"id": "c", "insight": "C"},
        ]
        used = evolution._parse_used([1, 3], insights)
        self.assertEqual([u["id"] for u in used], ["a", "c"])
        self.assertEqual(evolution._parse_used(["x", 99], insights), [])

    def test_has_player(self):
        self.assertTrue(evolution._has_player([{"filename": "player.py"}]))
        self.assertTrue(evolution._has_player([{"filename": "main.py"}]))
        self.assertFalse(evolution._has_player([{"filename": "a.py"}, {"filename": "b.py"}]))

    def test_read_package_zip_preserves_structure(self):
        raw = make_zip({
            "my_bt/player.py": b"print('p')\n",
            "my_bt/tree.py": b"print('t')\n",
            "my_bt/__pycache__/tree.cpython.pyc": b"\x00\x01",
        })
        entries = evolution._read_package(FakeUpload("bundle.zip", raw))
        paths = {entry["path"] for entry in entries}
        self.assertIn("my_bt/player.py", paths)
        self.assertIn("my_bt/tree.py", paths)
        self.assertFalse(any("__pycache__" in p for p in paths))

    def test_read_package_single_py(self):
        entries = evolution._read_package(FakeUpload("player.py", b"print('hi')\n"))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["path"], "player.py")


if __name__ == "__main__":
    unittest.main()
