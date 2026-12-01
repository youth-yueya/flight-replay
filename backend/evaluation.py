"""策略测评：把本地 bvr_env 评测结果接入复盘平台。

两个层次：
  1. 导入结果：读取评测结果目录（summary.json / matches.json / 各轮 ACMI），
     把 A/B 汇总与逐局明细入库，ACMI 导入 replay 表供复盘播放。
  2. 网页发起：用 bvr_env 解释器在后台运行 eval_runner.py（内部调用
     bvr_env.runner.run_match），输出 JSON 进度，结束后自动导入结果。

真正跑对局需要 bvr_env（独立 venv，含 gymnasium）与已启动的 AFSIM mission
（127.0.0.1:19920）；解释器路径在 data/bvr_checker_config.json 配置，缺省值见 load_config()。
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .acmi import ReplayFormatError, parse_replay
from .elo import DEFAULT_ELO, apply_round, prepare_elo_table

router = APIRouter(prefix="/api/evaluations")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "replays.sqlite3"
CONFIG_FILE = ROOT / "data" / "bvr_checker_config.json"

# 本机 bvr_env 解释器（含 gymnasium，用于跑对局）。可在 data/bvr_checker_config.json 覆盖。
DEFAULT_CONFIG = {
    "python": r"D:\bvrprogram\bvr-mission-20261126\.venv\Scripts\python.exe",
    "host": "127.0.0.1",
    "port": 19920,
}

# 后台评测任务（本地单用户，内存态即可；重启后丢失进行中的任务）。
RUNS: dict[str, dict] = {}


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def prepare_evaluation_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS evaluation ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, strategy_a TEXT NOT NULL, strategy_b TEXT NOT NULL, "
        "rounds INTEGER NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL, matches TEXT NOT NULL, "
        "folder TEXT NOT NULL, created_at TEXT NOT NULL)"
    )


def load_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = {}
        for key in ("python", "host"):
            if isinstance(data.get(key), str) and data[key].strip():
                config[key] = data[key].strip()
        if isinstance(data.get("port"), int):
            config["port"] = data["port"]
    return config


def _runner_ok(python: Path) -> bool:
    """python 存在且能 import bvr_env/gymnasium（快速探活，供配置页显示就绪状态）。"""
    if not python.is_file():
        return False
    flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    try:
        proc = subprocess.run(
            [str(python), "-c", "import bvr_env, gymnasium"],
            capture_output=True, timeout=30, **flags,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        return False


def _mission_ok(host: str, port: int) -> bool:
    """探活 AFSIM mission 端口（发起测评前快速判断 docker 环境是否已启动）。"""
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _locate_replay(folder: Path, row: dict) -> Path | None:
    """定位一局的 ACMI：先按记录里的 replay 路径，失效时按 round_NNN/replays 目录搜索。

    结果目录跨机器迁移后，matches.json 里的 replay 仍是原机器绝对路径，因此必须回退。
    """
    replay_path = row.get("replay")
    if replay_path:
        candidate = Path(replay_path)
        if candidate.is_file():
            return candidate
    round_no = int(row.get("round") or 0)
    for base in (folder / f"round_{round_no:03d}" / "replays", folder / f"round_{round_no:03d}"):
        if base.is_dir():
            candidates = sorted(base.glob("*.acmi"))
            if candidates:
                return candidates[0]
    return None


# ---------------------------------------------------------------- 导入结果

def _latest_elo(connection, version: str):
    row = connection.execute(
        "SELECT match_no, elo_after FROM elo_record WHERE version = ? ORDER BY match_no DESC LIMIT 1",
        (version,),
    ).fetchone()
    if row is None:
        return 0, DEFAULT_ELO
    return row[0], row[1]


def sync_elo(connection, eval_id: str, matches: list, name_a: str, name_b: str) -> int:
    """把评测里已完成的局按赛事 ELO 规则写入 elo_record（幂等）。

    从各版本在 elo_record 里的最新分数继续（无记录则 1500 起），match_no 独立递增；
    重复导入同一评测不会重复计分。
    """
    prepare_elo_table(connection)
    completed = sorted(
        (m for m in matches if m.get("status") == "completed" and m.get("outcome") in ("A_win", "B_win", "draw")),
        key=lambda m: int(m.get("round") or 0),
    )
    match_no_a, elo_a = _latest_elo(connection, name_a)
    match_no_b, elo_b = _latest_elo(connection, name_b)
    written = 0
    for match in completed:
        round_no = int(match.get("round") or 0)
        match_id = f"{eval_id}#r{round_no:03d}"
        if connection.execute(
            "SELECT 1 FROM elo_record WHERE version = ? AND match_id = ?", (name_a, match_id)
        ).fetchone():
            continue
        new_a, new_b, _delta = apply_round(
            elo_a, elo_b, match["outcome"], match.get("a_remaining"), match.get("b_remaining")
        )
        match_no_a += 1
        match_no_b += 1
        connection.execute(
            "INSERT OR IGNORE INTO elo_record (version, match_id, match_no, elo_before, elo_after) VALUES (?, ?, ?, ?, ?)",
            (name_a, match_id, match_no_a, elo_a, new_a),
        )
        connection.execute(
            "INSERT OR IGNORE INTO elo_record (version, match_id, match_no, elo_before, elo_after) VALUES (?, ?, ?, ?, ?)",
            (name_b, match_id, match_no_b, elo_b, new_b),
        )
        elo_a, elo_b = new_a, new_b
        written += 1
    return written


def import_evaluation_folder(folder: str) -> dict:
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError("请选择一个存在的测评结果目录。")
    summary_path = folder / "summary.json"
    if not summary_path.is_file():
        raise ValueError("该目录没有 summary.json，不是有效的 bvr_checker 测评结果目录。")
    try:
        summary = _read_json(summary_path)
    except (OSError, ValueError) as error:
        raise ValueError("summary.json 无法解析。") from error
    matches = []
    matches_path = folder / "matches.json"
    if matches_path.is_file():
        try:
            matches = _read_json(matches_path)
        except (OSError, ValueError):
            matches = []
    if not isinstance(matches, list):
        matches = []

    strategies = summary.get("strategies") or {}
    name_a = strategies.get("A", {}).get("name") or "策略A"
    name_b = strategies.get("B", {}).get("name") or "策略B"
    eval_name = f"{name_a} vs {name_b}"
    eval_id = hashlib.sha256(str(folder).encode("utf-8")).hexdigest()
    rounds = int(summary.get("requested") or summary.get("rounds") or len(matches) or 0)
    status = str(summary.get("status") or "imported")

    imported = 0
    for row in matches:
        acmi = _locate_replay(folder, row)
        if acmi is None:
            continue
        try:
            raw = acmi.read_bytes()
            payload = parse_replay(raw)
        except (OSError, ReplayFormatError):
            continue
        replay_id = hashlib.sha256(str(acmi.resolve()).encode("utf-8")).hexdigest()
        row["replay_id"] = replay_id
        with database() as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO replay (id, name, version, source, raw, payload, my_side) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (replay_id, f"{eval_name} · R{int(row.get('round') or 0):03d}", eval_name,
                 "evaluation", raw, json.dumps(payload, ensure_ascii=False)),
            )
        imported += 1

    summary["imported_replays"] = imported
    created_at = datetime.now(timezone.utc).astimezone().isoformat()
    with database() as connection, connection:
        connection.execute(
            "INSERT INTO evaluation (id, name, strategy_a, strategy_b, rounds, status, summary, matches, folder, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, strategy_a=excluded.strategy_a, "
            "strategy_b=excluded.strategy_b, rounds=excluded.rounds, status=excluded.status, "
            "summary=excluded.summary, matches=excluded.matches, folder=excluded.folder, created_at=excluded.created_at",
            (eval_id, eval_name, name_a, name_b, rounds, status,
             json.dumps(summary, ensure_ascii=False), json.dumps(matches, ensure_ascii=False),
             str(folder), created_at),
        )
        elo_written = sync_elo(connection, eval_id, matches, name_a, name_b)
    return {"id": eval_id, "name": eval_name, "imported_replays": imported, "elo_records": elo_written}


# ---------------------------------------------------------------- 网页发起

class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a: str = Field(min_length=1)
    b: str = Field(min_length=1)
    rounds: int = Field(default=20, ge=2, le=200)
    host: str | None = None
    port: int | None = None


class SweepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a: str = Field(min_length=1)
    opponents: list[str] = Field(min_length=1, max_length=20)
    rounds: int = Field(default=20, ge=2, le=200)


def _runner_path() -> Path:
    return Path(__file__).resolve().parent / "eval_runner.py"


def _run_worker(run_id: str, request: RunRequest, config: dict, output: Path):
    payload = {
        "a": str(Path(request.a).expanduser().resolve()),
        "b": str(Path(request.b).expanduser().resolve()),
        "rounds": request.rounds,
        "python": config["python"],
        "host": request.host or config["host"],
        "port": request.port or config["port"],
        "output": str(output),
    }
    command = [config["python"], "-B", str(_runner_path()), json.dumps(payload, ensure_ascii=False)]
    environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=environment,
    )
    folder = None
    for line in process.stdout:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "start":
            folder = event.get("folder")
            RUNS[run_id].update(folder=folder, status="running")
        elif kind == "round_end":
            summary = event.get("summary") or {}
            RUNS[run_id].update(completed=summary.get("completed", 0),
                                rounds=summary.get("requested", request.rounds))
        elif kind == "done":
            RUNS[run_id].update(summary=event.get("summary"), status="importing")
        elif kind == "failed":
            RUNS[run_id].update(status="failed", error=event.get("error") or "评测失败。")
    process.wait()
    if RUNS[run_id]["status"] == "importing" and folder:
        try:
            imported = import_evaluation_folder(folder)
            RUNS[run_id].update(status="done", evaluation_id=imported["id"],
                                imported_replays=imported["imported_replays"])
        except Exception as error:  # noqa: BLE001 - 导入失败要如实反映给用户
            RUNS[run_id].update(status="failed", error=f"对局完成但导入结果失败：{error}")
    elif RUNS[run_id]["status"] != "failed":
        RUNS[run_id].update(status="failed", error="评测进程异常退出，未产生结果。")


def _run_one_matchup(python: str, runner: Path, a: str, b: str, rounds: int,
                     host: str, port: int, output: Path) -> dict | None:
    """同步跑一场 A vs B，返回 summary.json 内容；失败返回 None。"""
    payload = {
        "a": a, "b": b, "rounds": rounds,
        "host": host, "port": port, "output": str(output),
    }
    command = [python, "-B", str(runner), json.dumps(payload, ensure_ascii=False)]
    environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=environment,
        )
    except OSError:
        return None
    for _line in process.stdout:
        pass
    process.wait()
    summary_path = output / "summary.json"
    if process.returncode != 0 or not summary_path.is_file():
        return None
    try:
        return _read_json(summary_path)
    except (OSError, ValueError):
        return None


def _sweep_worker(run_id: str, request: SweepRequest, config: dict):
    """把候选策略 A 逐个和对手列表打，汇总胜率（A/B 各半由 eval_runner 自动交替）。"""
    python = config["python"]
    host = config["host"]
    port = config["port"]
    runner = _runner_path()
    a = str(Path(request.a).expanduser().resolve())
    results: list[dict] = []
    total_win = 0.0
    total_score = 0.0
    valid = 0
    for index, opp in enumerate(request.opponents):
        b = str(Path(opp).expanduser().resolve())
        output = Path(ROOT) / "data" / "sweeps" / run_id / f"opp_{index:02d}"
        output.mkdir(parents=True, exist_ok=True)
        RUNS[run_id].update(status="running", completed=index, total=len(request.opponents),
                            current=Path(opp).stem)
        summary = _run_one_matchup(python, runner, a, b, request.rounds, host, port, output)
        if summary is None:
            results.append({"opponent": Path(opp).stem, "error": "对局失败或未产生结果"})
            continue
        a_score = summary.get("A") or {}
        win_rate = a_score.get("win_rate")
        score_rate = a_score.get("score_rate")
        results.append({
            "opponent": Path(opp).stem, "win_rate": win_rate, "score_rate": score_rate,
            "completed": a_score.get("valid_games", 0),
        })
        if win_rate is not None:
            total_win += win_rate
            total_score += score_rate if score_rate is not None else 0.0
            valid += 1
    aggregate = {
        "win_rate": (total_win / valid) if valid else None,
        "score_rate": (total_score / valid) if valid else None,
        "opponents": valid,
    }
    RUNS[run_id].update(status="done", results=results, aggregate=aggregate)


# ---------------------------------------------------------------- 端点

@router.get("/config")
def get_config():
    config = load_config()
    python = Path(config["python"])
    return {
        **config,
        "python_ok": python.is_file(),
        "runner_ok": _runner_ok(python),
    }


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1)


@router.post("/import")
def import_evaluation(request: ImportRequest):
    try:
        result = import_evaluation_folder(request.path)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return result


@router.post("/run")
def start_run(request: RunRequest):
    config = load_config()
    python = Path(config["python"])
    if not python.is_file():
        raise HTTPException(400, "未找到 bvr_env 解释器，请先在 data/bvr_checker_config.json 配置 python。")
    host = request.host or config["host"]
    port = request.port or config["port"]
    if not _mission_ok(host, port):
        raise HTTPException(400, f"AFSIM 环境未启动：{host}:{port} 连不上。请先打开 docker/AFSIM mission 再发起测评。")
    for label, source in (("A", request.a), ("B", request.b)):
        path = Path(source).expanduser()
        if not path.is_file() or path.suffix.lower() not in (".py", ".zip"):
            raise HTTPException(400, f"策略{label}路径无效（需为存在的 .py 或 .zip）：{source}")
    output = (ROOT / "data" / "evaluations" /
              f"evaluation_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}")
    output.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    RUNS[run_id] = {"status": "starting", "folder": None, "error": None, "summary": None,
                    "completed": 0, "rounds": request.rounds}
    threading.Thread(target=_run_worker, args=(run_id, request, config, output), daemon=True).start()
    return {"run_id": run_id}


@router.post("/sweep")
def start_sweep(request: SweepRequest):
    """候选策略 vs 对手列表：逐个跑 A/B，汇总总胜率（试跑/自动化择优用）。"""
    config = load_config()
    python = Path(config["python"])
    if not python.is_file():
        raise HTTPException(400, "未找到 bvr_env 解释器，请先在 data/bvr_checker_config.json 配置 python。")
    host = config["host"]
    port = config["port"]
    if not _mission_ok(host, port):
        raise HTTPException(400, f"AFSIM 环境未启动：{host}:{port} 连不上。请先打开 docker/AFSIM mission 再试跑。")
    for source in [request.a, *request.opponents]:
        path = Path(source).expanduser()
        if not path.is_file() or path.suffix.lower() not in (".py", ".zip"):
            raise HTTPException(400, f"策略路径无效（需为存在的 .py 或 .zip）：{source}")
    run_id = uuid.uuid4().hex
    RUNS[run_id] = {"status": "starting", "completed": 0, "total": len(request.opponents),
                    "current": None, "results": None, "aggregate": None, "error": None}
    threading.Thread(target=_sweep_worker, args=(run_id, request, config), daemon=True).start()
    return {"run_id": run_id}


@router.get("/run/{run_id}")
def poll_run(run_id: str):
    run = RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "找不到这个测评任务。")
    return run


def _run_windows_picker(script_template: str, marker_name: str) -> str | None:
    """弹 Windows 原生选择框，通过临时文件回传所选路径（本地应用专用）。"""
    if os.name != "nt":
        raise HTTPException(400, "当前环境不支持弹窗选择，请直接粘贴路径。")
    marker = Path(tempfile.gettempdir()) / marker_name
    if marker.exists():
        marker.unlink()
    script = script_template.replace("{marker}", str(marker))
    flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    try:
        subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                       capture_output=True, timeout=600, **flags)
    except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        raise HTTPException(500, "无法打开选择窗口。") from None
    path = ""
    if marker.is_file():
        try:
            path = marker.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            path = ""
        marker.unlink(missing_ok=True)
    return path or None


FOLDER_PICKER = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
    "$d.Description = '选择 bvr_checker 测评结果目录';"
    "if ($d.ShowDialog() -eq 'OK') {"
    "  Set-Content -Path \"{marker}\" -Value $d.SelectedPath -Encoding UTF8"
    "}"
)

FILE_PICKER = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$d = New-Object System.Windows.Forms.OpenFileDialog;"
    "$d.Title = '选择策略文件（.py 或 .zip）';"
    "$d.Filter = '策略文件 (*.py;*.zip)|*.py;*.zip|所有文件 (*.*)|*.*';"
    "if ($d.ShowDialog() -eq 'OK') {"
    "  Set-Content -Path \"{marker}\" -Value $d.FileName -Encoding UTF8"
    "}"
)


@router.post("/pick-folder")
def pick_folder():
    """弹文件夹选择框，返回所选目录路径。"""
    return {"path": _run_windows_picker(FOLDER_PICKER, "bvr_folder_pick.txt")}


@router.post("/pick-file")
def pick_file():
    """弹文件选择框（.py / .zip），返回所选文件路径。"""
    return {"path": _run_windows_picker(FILE_PICKER, "bvr_file_pick.txt")}


@router.get("")
def list_evaluations():
    with database() as connection:
        rows = connection.execute(
            "SELECT id, name, strategy_a, strategy_b, rounds, status, summary, created_at "
            "FROM evaluation ORDER BY created_at DESC"
        ).fetchall()
    return [{
        "id": row[0], "name": row[1], "strategy_a": row[2], "strategy_b": row[3],
        "rounds": row[4], "status": row[5],
        "summary": json.loads(row[6]) if row[6] else None,
        "created_at": row[7],
    } for row in rows]


@router.get("/active-run")
def active_run():
    """返回当前仍在进行中的评测任务（供前端刷新后恢复进度）。"""
    for run_id, run in RUNS.items():
        if run.get("status") in ("starting", "running", "importing"):
            return {"run_id": run_id, **run}
    return {"run_id": None}


@router.get("/by-replay/{replay_id}")
def evaluation_by_replay(replay_id: str):
    """返回某条回放对应的评测详情与本局 ELO 变动（回放来自评测时才有）。"""
    with database() as connection:
        evaluations = connection.execute(
            "SELECT id, name, strategy_a, strategy_b, rounds, status, matches FROM evaluation"
        ).fetchall()
        for eval_id, name, strategy_a, strategy_b, rounds, status, matches_json in evaluations:
            matches = json.loads(matches_json) if matches_json else []
            for match in matches:
                if match.get("replay_id") != replay_id:
                    continue
                round_no = int(match.get("round") or 0)
                match_id = f"{eval_id}#r{round_no:03d}"
                elo = {}
                for label, version in (("A", strategy_a), ("B", strategy_b)):
                    row = connection.execute(
                        "SELECT elo_before, elo_after FROM elo_record WHERE version = ? AND match_id = ?",
                        (version, match_id),
                    ).fetchone()
                    if row:
                        elo[label] = {
                            "before": row[0], "after": row[1],
                            "delta": round((row[1] or 0) - (row[0] or 0), 6),
                        }
                return {
                    "evaluation": {"id": eval_id, "name": name, "strategy_a": strategy_a,
                                   "strategy_b": strategy_b, "rounds": rounds, "status": status},
                    "round": match,
                    "elo": elo,
                }
    return {"evaluation": None, "round": None, "elo": {}}


@router.get("/{evaluation_id}")
def get_evaluation(evaluation_id: str):
    with database() as connection:
        row = connection.execute(
            "SELECT id, name, strategy_a, strategy_b, rounds, status, summary, matches, folder, created_at "
            "FROM evaluation WHERE id = ?", (evaluation_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次测评。")
    return {
        "id": row[0], "name": row[1], "strategy_a": row[2], "strategy_b": row[3],
        "rounds": row[4], "status": row[5], "summary": json.loads(row[6]),
        "matches": json.loads(row[7]), "folder": row[8], "created_at": row[9],
    }


@router.delete("/{evaluation_id}")
def delete_evaluation(evaluation_id: str):
    with database() as connection, connection:
        change = connection.execute("DELETE FROM evaluation WHERE id = ?", (evaluation_id,))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这次测评。")
    return {"deleted": evaluation_id}
