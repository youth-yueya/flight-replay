import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import backend.evaluation as evaluation


MINIMAL_ACMI = (
    "FileType=text/acmi/tacview\n"
    "FileVersion=2.2\n"
    "#1.0\n"
    "202,T=1.0|48.7|5482.3|-0.0|0.001|90.0,Type=Aircraft+FixedWing,Name=F-22,CallSign=red_1,Coalition=Enemies\n"
).encode("utf-8")


class EvaluationImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        database = Path(self.tmp.name) / "test.sqlite3"
        evaluation.DATABASE = database
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "CREATE TABLE replay (id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL, "
                "source TEXT NOT NULL, raw BLOB NOT NULL, payload TEXT NOT NULL, "
                "notes TEXT NOT NULL DEFAULT '', my_side TEXT)"
            )
            evaluation.prepare_evaluation_table(connection)

        self.folder = Path(self.tmp.name) / "evaluation_20261127_000000_abc123"
        self.folder.mkdir()
        replay_dir = self.folder / "round_001" / "replays"
        replay_dir.mkdir(parents=True)
        self.acmi = replay_dir / "2v2_replay_001.acmi"
        self.acmi.write_bytes(MINIMAL_ACMI)
        (self.folder / "summary.json").write_text(json.dumps({
            "requested": 2, "completed": 1, "status": "completed_with_errors",
            "strategies": {"A": {"name": "SkateGuard_v1"}, "B": {"name": "SkateGuard_v3"}},
            "A": {"wins": 0, "losses": 1, "draws": 0, "win_rate": 0.0, "score_rate": 0.0, "valid_games": 1},
            "B": {"wins": 1, "losses": 0, "draws": 0, "win_rate": 1.0, "score_rate": 1.0, "valid_games": 1},
        }, ensure_ascii=False), encoding="utf-8")
        (self.folder / "matches.json").write_text(json.dumps([
            {"round": 1, "a_side": "red", "status": "completed", "outcome": "B_win",
             "a_remaining": 0, "b_remaining": 2, "steps": 637, "sim_time": 638.0,
             "wall_seconds": 18.0, "termination_reason": "red_wiped",
             "initial_fingerprint": "abc", "trajectory_fingerprint": "def",
             "replay": r"C:\Users\Zhangyuhang\Documents\ChatGPT\New project 2\bvr_checker_1.1.0\results\evaluation\round_001\replays\2v2_replay_001.acmi",
             "error": "", "error_kind": "none"},
            {"round": 2, "a_side": "blue", "status": "infrastructure_error", "outcome": None,
             "a_remaining": None, "b_remaining": None, "replay": None,
             "error": "mission down", "error_kind": "infrastructure_error"},
        ], ensure_ascii=False), encoding="utf-8")

    def test_import_evaluation(self):
        result = evaluation.import_evaluation_folder(str(self.folder))
        self.assertEqual(result["name"], "SkateGuard_v1 vs SkateGuard_v3")
        self.assertEqual(result["imported_replays"], 1)
        with closing(sqlite3.connect(evaluation.DATABASE)) as connection:
            rows = connection.execute("SELECT name, strategy_a, strategy_b, rounds, status FROM evaluation").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0], ("SkateGuard_v1 vs SkateGuard_v3", "SkateGuard_v1", "SkateGuard_v3", 2, "completed_with_errors"))
            replays = connection.execute("SELECT id, name, version, source FROM replay").fetchall()
            self.assertEqual(len(replays), 1)
            self.assertEqual(replays[0][3], "evaluation")
            self.assertIn("SkateGuard_v1 vs SkateGuard_v3", replays[0][1])
            matches = json.loads(connection.execute("SELECT matches FROM evaluation").fetchone()[0])
            self.assertEqual(matches[0].get("replay_id"), replays[0][0])
            self.assertIsNone(matches[1].get("replay_id"))

    def test_import_missing_summary_raises(self):
        with self.assertRaises(ValueError):
            evaluation.import_evaluation_folder(str(Path(self.tmp.name) / "missing"))

    def test_import_syncs_elo(self):
        evaluation.import_evaluation_folder(str(self.folder))
        with closing(sqlite3.connect(evaluation.DATABASE)) as connection:
            rows = connection.execute(
                "SELECT version, match_no, elo_before, elo_after FROM elo_record ORDER BY version"
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "SkateGuard_v1")
            self.assertAlmostEqual(rows[0][2], 1500.0)
            self.assertAlmostEqual(rows[0][3], 1476.0)  # A 完胜负局 -24
            self.assertEqual(rows[1][0], "SkateGuard_v3")
            self.assertAlmostEqual(rows[1][3], 1524.0)  # B 完胜 +24

    def test_import_is_idempotent(self):
        evaluation.import_evaluation_folder(str(self.folder))
        evaluation.import_evaluation_folder(str(self.folder))
        with closing(sqlite3.connect(evaluation.DATABASE)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM evaluation").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM replay").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM elo_record").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
