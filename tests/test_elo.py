import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from backend.elo import EloCsvError, apply_round, import_history, prepare_elo_table, read_history


HEADER = "version,match_id,match_no,elo_after,elo_before\n"


class EloImportTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        prepare_elo_table(self.connection)

    def import_rows(self, rows):
        with self.connection:
            return import_history(self.connection, (HEADER + rows).encode("utf-8-sig"))

    def test_unsorted_rows_and_explicit_filter(self):
        report = self.import_rows("v1,m3,3,1040,\nv2,m1,1,1010,1000\nv1,m1,1,1020,\n")
        self.assertEqual(report["inserted"], 3)
        series = read_history(self.connection, ["v1"])
        self.assertEqual([item["version"] for item in series], ["v1"])
        self.assertEqual([point["match_no"] for point in series[0]["points"]], [1, 3])
        self.assertEqual(read_history(self.connection, ["missing"]), [])

    def test_duplicate_and_two_kinds_of_conflict(self):
        self.import_rows("v1,m1,1,1010,1000\n")
        report = self.import_rows("v1,m1,1,1010,1000\nv1,m1,1,1020,1000\nv1,m2,1,1020,1000\n")
        self.assertEqual((report["inserted"], report["duplicates"], report["failed"]), (0, 1, 2))
        self.assertEqual(read_history(self.connection, None)[0]["points"][0]["elo_after"], 1010)

    def test_malformed_file_does_not_save_any_rows(self):
        with self.assertRaisesRegex(EloCsvError, "4"):
            self.import_rows('v1,m1,1,1010,\n\n"unclosed\nfield')
        self.assertEqual(read_history(self.connection, None), [])

    def test_line_number_is_start_of_quoted_record(self):
        report = self.import_rows('\n"v1\nnotes",m1,0,1000,\n,,,\nv1,m2,2,1000,\n')
        self.assertEqual((report["inserted"], report["failed"]), (1, 2))
        self.assertEqual([error["line"] for error in report["errors"]], [3, 5])

    def test_bad_number_missing_score_and_optional_before(self):
        report = self.import_rows("v1,m1,1,1e309,\nv1,m2,2,,\nv1,m3,3,1011.125\n")
        self.assertEqual((report["inserted"], report["failed"]), (1, 2))
        point = read_history(self.connection, None)[0]["points"][0]
        self.assertEqual(point["elo_after"], 1011.125)
        self.assertIsNone(point["elo_before"])

    def test_concurrent_upload_of_the_same_csv(self):
        raw = (HEADER + "v1,m1,1,1020,1000\n").encode()
        with TemporaryDirectory() as folder:
            database = Path(folder) / "test.sqlite3"
            with closing(sqlite3.connect(database)) as connection, connection:
                prepare_elo_table(connection)
            barrier = Barrier(2)

            def upload():
                with closing(sqlite3.connect(database, timeout=5)) as connection, connection:
                    barrier.wait(timeout=5)
                    result = import_history(connection, raw)
                    return result["inserted"], result["duplicates"]

            with ThreadPoolExecutor(max_workers=2) as executor:
                tasks = [executor.submit(upload) for _ in range(2)]
                self.assertCountEqual([task.result() for task in tasks], [(1, 0), (0, 1)])
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(len(read_history(connection, None)[0]["points"]), 1)


class EloRulesTests(unittest.TestCase):
    def test_wipeout_plus_24(self):
        new_a, new_b, delta = apply_round(1500, 1500, "A_win", 2, 0)
        self.assertAlmostEqual(delta, 24.0)
        self.assertAlmostEqual(new_a, 1524.0)
        self.assertAlmostEqual(new_b, 1476.0)

    def test_minor_win_plus_16(self):
        new_a, _new_b, delta = apply_round(1500, 1500, "A_win", 1, 0)
        self.assertAlmostEqual(delta, 16.0)
        self.assertAlmostEqual(new_a, 1516.0)

    def test_draw_zero_delta(self):
        new_a, _new_b, delta = apply_round(1500, 1500, "draw", 1, 1)
        self.assertAlmostEqual(delta, 0.0)
        self.assertAlmostEqual(new_a, 1500.0)

    def test_underdog_minor_win_about_24(self):
        _new_a, _new_b, delta = apply_round(1400, 1600, "A_win", 2, 1)
        self.assertAlmostEqual(delta, 24.3119, places=3)

    def test_b_win_symmetric(self):
        _new_a, new_b, delta = apply_round(1500, 1500, "B_win", 0, 2)
        self.assertAlmostEqual(delta, -24.0)
        self.assertAlmostEqual(new_b, 1524.0)
