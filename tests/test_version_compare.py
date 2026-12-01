import io
import json
import unittest
import zipfile

from fastapi import HTTPException
from pydantic import ValidationError

from backend.version_compare import (
    MAX_SOURCE_FILE_BYTES, MAX_SOURCE_TOTAL_BYTES, ExtractInsightsResponse,
    InsightCandidate, decode_source, read_sources,
)


class FakeUpload:
    def __init__(self, filename, raw):
        self.filename = filename
        self.file = io.BytesIO(raw)


class SourceCompareTests(unittest.TestCase):
    def test_read_sources_collects_files(self):
        entries = read_sources([
            FakeUpload("a.py", b"print('a')\n"),
            FakeUpload("b.md", b"# doc\n"),
        ], "基准版本")
        self.assertEqual([entry["filename"] for entry in entries], ["a.py", "b.md"])
        self.assertIn("print('a')", entries[0]["content"])

    def test_read_sources_rejects_empty(self):
        with self.assertRaises(HTTPException):
            read_sources([], "基准版本")

    def test_read_sources_rejects_binary(self):
        with self.assertRaises(HTTPException):
            read_sources([FakeUpload("a.py", b"\x00\x01\x02")], "基准版本")

    def test_read_sources_decodes_utf16(self):
        entries = read_sources([FakeUpload("a.py", "print('中文')".encode("utf-16"))], "基准版本")
        self.assertIn("print('中文')", entries[0]["content"])

    def test_read_sources_rejects_oversize_file(self):
        with self.assertRaises(HTTPException):
            read_sources([FakeUpload("a.py", b"x" * (MAX_SOURCE_FILE_BYTES + 1))], "基准版本")

    def test_read_sources_rejects_oversize_total(self):
        files = [FakeUpload(f"f{index}.py", b"x" * (MAX_SOURCE_FILE_BYTES // 2)) for index in range(5)]
        with self.assertRaises(HTTPException):
            read_sources(files, "基准版本")

    def test_decode_source_rejects_bad_encoding(self):
        with self.assertRaises(HTTPException):
            decode_source(b"\xff\xff\xff\xff", "a.py", "基准版本")

    def test_read_sources_extracts_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("player.py", "print('hello')\n")
            archive.writestr("README.md", "# 说明\n")
            archive.writestr("payload.bin", b"\x00\x01\x02")
        entries = read_sources([FakeUpload("bundle.zip", buffer.getvalue())], "基准版本")
        names = sorted(entry["filename"] for entry in entries)
        self.assertEqual(names, ["README.md", "player.py"])
        self.assertIn("print('hello')", next(e["content"] for e in entries if e["filename"] == "player.py"))

    def test_read_sources_rejects_bad_zip(self):
        with self.assertRaises(HTTPException):
            read_sources([FakeUpload("bundle.zip", b"not a zip")], "基准版本")


class ExtractInsightsTests(unittest.TestCase):
    def test_extract_insights_parses_response(self):
        response = ExtractInsightsResponse.model_validate_json(json.dumps({
            "candidates": [
                {"insight": "进入接敌距离前抢占高位", "code": "if r < 40: climb()",
                 "tags": ["能量管理", "接敌机动"], "effect": "提高先手发射的成功率"},
            ],
        }))
        self.assertEqual(len(response.candidates), 1)
        self.assertEqual(response.candidates[0].insight, "进入接敌距离前抢占高位")
        self.assertEqual(response.candidates[0].tags, ["能量管理", "接敌机动"])

    def test_insight_candidate_requires_insight(self):
        with self.assertRaises(ValidationError):
            InsightCandidate.model_validate({"insight": "", "code": "", "tags": [], "effect": ""})


if __name__ == "__main__":
    unittest.main()
