"""平台对战记录：读 platform_sync 下载的对战资料，导入回放，并让 AI 观察提炼进化洞察。

数据来源是 `D:\\bvrprogram\\scripts\\platform_sync\\platform_sync.py` 同步下来的
`D:\\bvrprogram\\platform_replays\\`（每场 `match_<id>/metadata.json` + `replay.acmi`）。
本模块只读这些文件，不访问平台网络、不改动平台数据。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .acmi import ReplayFormatError, parse_replay
from .guidance import IMPROVEMENT_METHODOLOGY
from .version_compare import ExtractInsightsResponse, _call_deepseek, api_key

router = APIRouter(prefix="/api/platform")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "replays.sqlite3"
CONFIG_FILE = ROOT / "data" / "bvr_checker_config.json"
MODEL = "deepseek-v4-pro"
DEFAULT_PLATFORM_ROOT = r"D:\bvrprogram\platform_replays"
DEFAULT_SYNC_PYTHON = r"C:\Users\youth\AppData\Local\Programs\Python\Python312\python.exe"
SYNC_SCRIPT = ROOT / "tools" / "platform_sync" / "scripts" / "platform_sync" / "platform_sync.py"

OUR_RESULT_LABELS = {"win": "胜", "lose": "负", "draw": "平"}


def _normalize_result(value):
    """把平台数据的 result 归一成 win/lose/draw（历史数据把负写成了 loss）。"""
    return {"win": "win", "lose": "lose", "loss": "lose", "draw": "draw", "tie": "draw"}.get(value)

# 后台同步任务（本地单用户，内存态即可）。
SYNC_RUNS: dict[str, dict] = {}
SYNC_PROCESSES: dict[str, "subprocess.Popen"] = {}


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def platform_root() -> Path:
    root = DEFAULT_PLATFORM_ROOT
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data.get("platform_root"), str) and data["platform_root"].strip():
            root = data["platform_root"].strip()
    return Path(root)


def _ensure_replay_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS replay ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL, "
        "source TEXT NOT NULL, raw BLOB NOT NULL, payload TEXT NOT NULL, "
        "notes TEXT NOT NULL DEFAULT '')"
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(replay)")}
    if "my_side" not in columns:
        connection.execute("ALTER TABLE replay ADD COLUMN my_side TEXT")


def _ensure_review_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS platform_review ("
        "match_id TEXT PRIMARY KEY, note TEXT NOT NULL DEFAULT '', "
        "reviewed INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)"
    )


def _read_meta(root: Path, match_id: str) -> dict:
    meta_path = root / f"match_{match_id}" / "metadata.json"
    if not meta_path.is_file():
        raise HTTPException(404, f"找不到平台对战 {match_id} 的资料。")
    try:
        return json.loads(meta_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise HTTPException(400, f"{meta_path.name} 无法解析：{error}") from error


def _acmi_path(root: Path, match_id: str) -> Path:
    return root / f"match_{match_id}" / "replay.acmi"


def _our_side(meta: dict) -> str:
    return "red" if meta.get("our_side") == "red" else "blue"


def _our_side_label(meta: dict) -> str:
    return "红方" if meta.get("our_side") == "red" else "蓝方"


def _our_result_label(meta: dict) -> str:
    return OUR_RESULT_LABELS.get(_normalize_result(meta.get("our_result")), "未知")


def _my_coalition(meta: dict) -> str:
    # 应用里 my_side 用 ACMI 阵营表示：Enemies=红方，Allies=蓝方。
    return "Enemies" if meta.get("our_side") == "red" else "Allies"


def _opponent_name(meta: dict) -> str:
    if meta.get("self_play"):
        return "自战（我方）"
    players = meta.get("players") or {}
    other = players.get("blue" if meta.get("our_side") == "red" else "red") or {}
    return (other.get("name") or other.get("team") or "").strip() or "对手"


def _our_player_name(meta: dict) -> str:
    """我方 Player 名（即版本标识，如 CR7.7 / SkateGuard_v3_8_0）。"""
    players = meta.get("players") or {}
    ours = players.get(_our_side(meta)) or {}
    return (ours.get("name") or ours.get("team") or "").strip() or "我方"


def aggregate_player_results(player_name: str) -> dict:
    """统计某个我方玩家名在平台对战里的胜负平（用于把真实平台战绩回写到洞察）。"""
    root = platform_root()
    stats = {"wins": 0, "losses": 0, "draws": 0, "total": 0, "available": root.is_dir(), "names": []}
    names = set()
    if not root.is_dir():
        return stats
    for meta_path in sorted(root.glob("match_*/metadata.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        name = _our_player_name(meta)
        if name and name != "我方":
            names.add(name)
        if name != player_name:
            continue
        result = _normalize_result(meta.get("our_result"))
        if result == "win":
            stats["wins"] += 1
        elif result == "lose":
            stats["losses"] += 1
        elif result == "draw":
            stats["draws"] += 1
    stats["total"] = stats["wins"] + stats["losses"] + stats["draws"]
    stats["names"] = sorted(names)[:30]
    return stats


def _match_name(meta: dict, match_id: str) -> str:
    return f"平台#{match_id} · vs {_opponent_name(meta)}（{_our_result_label(meta)}）"


def _observation_text(meta: dict, payload: dict) -> str:
    players = meta.get("players") or {}
    red = players.get("red") or {}
    blue = players.get("blue") or {}
    our_side = _our_side(meta)
    score = meta.get("score") or {}
    elo = meta.get("elo") or {}

    lines = [
        f"我方阵营：{_our_side_label(meta)}（平台 our_side={our_side}）",
        f"我方结果：{_our_result_label(meta)}",
        f"红方：{(red.get('name') or '').strip()}（队：{(red.get('team') or '—').strip()}）",
        f"蓝方：{(blue.get('name') or '').strip()}（队：{(blue.get('team') or '—').strip()}）",
        f"比分（存活）：红 {score.get('red')} : 蓝 {score.get('blue')}",
        f"时长：{meta.get('duration_s')} 秒",
    ]
    our_delta = elo.get(f"{our_side}_delta")
    if our_delta is not None:
        lines.append(f"我方 ELO 变动：{our_delta}")

    aircraft = [track for track in payload["tracks"] if track["kind"] == "aircraft"]
    lines.append("")
    lines.append("=== 参战飞机 ===")
    for track in aircraft:
        coalition = (track.get("coalition") or "").strip().lower()
        side = "红方" if coalition in ("enemies", "red", "hostile") else "蓝方"
        platform = track.get("platform") or track.get("typeName") or ""
        lines.append(f"{side} · {track['name']}（{platform}）")

    lines.append("")
    lines.append("=== 事件时间线 ===")
    for event in payload["events"]:
        lines.append(f"T={event['time']:.1f}s [{event['title']}] {event['detail']}")

    first = payload.get("firstLaunchTime")
    lines.append("")
    lines.append("=== 统计 ===")
    lines.append(
        f"飞机 {payload['aircraftCount']} 架，导弹 {payload['missileCount']} 条，"
        f"机动 {payload['maneuverCount']} 次，首发 T={first if first is not None else '无'}，"
        f"结束时仍有位置 {payload['trackedAtEnd']} 架，早期结束航迹 {payload['earlyTrackEnds']} 条"
    )
    return "\n".join(lines)


def _request_candidates(key: str, observation: str) -> ExtractInsightsResponse:
    system = (
        "你是 BVR 超视距空战 Agent 的进化教练。下面是一场真实平台对局的完整事件时间线"
        "（含导弹发射、导弹航迹结束、机动、航迹提前结束等），以及我方阵营与结果。\n"
        "请观察这场对局的战术行为，提炼可复用的进化洞察：\n"
        "1. 我方失误教训：写成「当X时，应该Y」的规避教训；\n"
        "2. 对手的可学优点：写成「当X时，应该Y」的正面战术。\n\n"
        + IMPROVEMENT_METHODOLOGY +
        "\n\n要求：只依据给的事件时间线与统计，不要臆测代码实现；"
        "每条 insight 一句话说清，effect 说明为什么有效/为什么是教训；"
        "tags 用 3-5 个中文短标签；最多 6 条，宁缺毋滥；"
        "每条再给 verify_plan（验证提案对象，含 opponents 用什么对手/陪练测、observe 看什么指标、"
        "pass_criteria 什么算通过，如胜率提升或不降）；"
        "返回 JSON 对象，字段为 candidates 数组，元素为 insight/code/tags/effect/verify_plan。"
    )
    payload = {
        "model": MODEL,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": 4000,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": observation},
        ],
    }
    return ExtractInsightsResponse.model_validate_json(_call_deepseek(key, payload))


# ---------------------------------------------------------------- 端点

@router.get("/matches")
def list_matches():
    root = platform_root()
    if not root.is_dir():
        return {"root": str(root), "available": False, "matches": []}
    matches = []
    for meta_path in sorted(root.glob("match_*/metadata.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        match_id = meta.get("match_id")
        if match_id is None:
            continue
        replay_id = f"platform-{match_id}"
        matches.append({
            "match_id": str(match_id),
            "replay_id": replay_id,
            "match_time": meta.get("match_time"),
            "opponent": _opponent_name(meta),
            "our_side": meta.get("our_side"),
            "our_side_label": _our_side_label(meta),
            "our_player": _our_player_name(meta),
            "our_result": _normalize_result(meta.get("our_result")),
            "our_result_label": _our_result_label(meta),
            "self_play": meta.get("self_play"),
            "score": meta.get("score"),
            "elo": meta.get("elo"),
            "duration_s": meta.get("duration_s"),
            "has_replay": _acmi_path(root, str(match_id)).is_file(),
        })
    with database() as connection:
        _ensure_review_table(connection)
        imported = {row[0] for row in connection.execute("SELECT id FROM replay WHERE source = 'platform'")}
        reviews = {
            row[0]: {"note": row[1], "reviewed": bool(row[2])}
            for row in connection.execute("SELECT match_id, note, reviewed FROM platform_review")
        }
    for item in matches:
        item["imported"] = item["replay_id"] in imported
        review = reviews.get(item["match_id"], {"note": "", "reviewed": False})
        item["note"] = review["note"]
        item["reviewed"] = review["reviewed"]
    return {"root": str(root), "available": True, "matches": matches}


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: str = Field(min_length=1)


@router.post("/import")
def import_match(request: ImportRequest):
    root = platform_root()
    match_id = request.match_id
    meta = _read_meta(root, match_id)
    acmi = _acmi_path(root, match_id)
    if not acmi.is_file():
        raise HTTPException(404, f"对战 {match_id} 的回放文件不存在，请先同步下载。")
    raw = acmi.read_bytes()
    try:
        payload = parse_replay(raw)
    except ReplayFormatError as error:
        raise HTTPException(400, str(error)) from error
    replay_id = f"platform-{match_id}"
    my_side = _my_coalition(meta)
    with database() as connection, connection:
        _ensure_replay_table(connection)
        connection.execute(
            "INSERT INTO replay (id, name, version, source, raw, payload, notes, my_side) "
            "VALUES (?, ?, ?, ?, ?, ?, '', ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, version=excluded.version, "
            "raw=excluded.raw, payload=excluded.payload, my_side=excluded.my_side",
            (replay_id, _match_name(meta, match_id), "平台对战", "platform", raw,
             json.dumps(payload, ensure_ascii=False), my_side),
        )
    return {"replay_id": replay_id, "name": _match_name(meta, match_id), "mySide": my_side}


@router.delete("/matches/{match_id}")
def delete_match(match_id: str):
    """删除一场平台对战：移除本地 match_<id> 目录，并删除已导入的回放记录。"""
    root = platform_root()
    folder = root / f"match_{match_id}"
    removed_folder = False
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
        removed_folder = True
    with database() as connection, connection:
        _ensure_replay_table(connection)
        _ensure_review_table(connection)
        connection.execute("DELETE FROM replay WHERE id = ?", (f"platform-{match_id}",))
        connection.execute("DELETE FROM platform_review WHERE match_id = ?", (match_id,))
    return {"deleted": match_id, "removed_folder": removed_folder}


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(default="", max_length=2000)
    reviewed: bool = False


@router.patch("/matches/{match_id}/review")
def update_review(match_id: str, request: ReviewRequest):
    """给一场平台对战打「已复盘」标记并写备注（持久化，不依赖对战文件本身）。"""
    now = datetime.now(timezone.utc).astimezone().isoformat()
    note = request.note.strip()
    with database() as connection, connection:
        _ensure_review_table(connection)
        connection.execute(
            "INSERT INTO platform_review (match_id, note, reviewed, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(match_id) DO UPDATE SET note=excluded.note, reviewed=excluded.reviewed, updated_at=excluded.updated_at",
            (match_id, note, 1 if request.reviewed else 0, now),
        )
    return {"match_id": match_id, "note": note, "reviewed": request.reviewed}


@router.post("/{match_id}/extract-insights")
def extract_insights(match_id: str):
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    root = platform_root()
    meta = _read_meta(root, match_id)
    acmi = _acmi_path(root, match_id)
    if not acmi.is_file():
        raise HTTPException(404, f"对战 {match_id} 的回放文件不存在，请先同步下载。")
    try:
        payload = parse_replay(acmi.read_bytes())
    except ReplayFormatError as error:
        raise HTTPException(400, str(error)) from error
    return _request_candidates(key, _observation_text(meta, payload))


@router.get("/elo-trend")
def elo_trend():
    """按我方策略名汇总平台对战的 ELO 变化趋势（按 match_time 时间先后排序）。"""
    root = platform_root()
    if not root.is_dir():
        return {"players": [], "series": []}
    series: dict[str, list[dict]] = {}
    for meta_path in sorted(root.glob("match_*/metadata.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        player = _our_player_name(meta)
        if not player or player == "我方":
            continue
        side_key = "red" if meta.get("our_side") == "red" else "blue"
        elo = meta.get("elo") or {}
        before = elo.get(f"{side_key}_before")
        after = elo.get(f"{side_key}_after")
        if after is None:
            continue
        series.setdefault(player, []).append({
            "match_id": str(meta.get("match_id")),
            "match_time": meta.get("match_time"),
            "elo_before": before,
            "elo_after": after,
            "opponent": _opponent_name(meta),
            "result": _normalize_result(meta.get("our_result")),
        })
    for points in series.values():
        points.sort(key=lambda p: (p["match_time"] or "", p["match_id"]))
    players = sorted(series.keys())
    return {
        "players": players,
        "series": [{"player": player, "points": series[player]} for player in players],
    }


# ---------------------------------------------------------------- 同步（从官网拉取对战记录）

def _sync_python() -> str:
    """运行 platform_sync 的 python（需已装 playwright），可在 bvr_checker_config.json 覆盖。"""
    python = DEFAULT_SYNC_PYTHON
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data.get("platform_sync_python"), str) and data["platform_sync_python"].strip():
            python = data["platform_sync_python"].strip()
    return python


def _run_sync_worker(run_id: str) -> None:
    python = _sync_python()
    if not Path(python).is_file():
        SYNC_RUNS[run_id].update(status="failed",
                                 error=f"未找到同步用的 python：{python}（需已安装 playwright，可在 data/bvr_checker_config.json 配置 platform_sync_python）。")
        return
    if not SYNC_SCRIPT.is_file():
        SYNC_RUNS[run_id].update(status="failed", error=f"未找到同步脚本：{SYNC_SCRIPT}")
        return
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        # playwright 浏览器装在 D 盘（非默认位置），显式指定，否则子进程找不到 chromium。
        "PLAYWRIGHT_BROWSERS_PATH": r"D:\bvrprogram\.playwright-browsers",
    }
    try:
        process = subprocess.Popen(
            [python, "-u", "-B", str(SYNC_SCRIPT), "sync"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=env,
            cwd=str(SYNC_SCRIPT.parent),
        )
    except OSError as error:
        SYNC_RUNS[run_id].update(status="failed", error=f"无法启动同步进程：{error}")
        return
    SYNC_PROCESSES[run_id] = process
    SYNC_RUNS[run_id].update(status="running")
    tail: list[str] = []
    for line in process.stdout:
        line = line.rstrip()
        if line:
            tail.append(line)
            tail = tail[-80:]
        SYNC_RUNS[run_id].update(output="\n".join(tail))
    process.wait()
    SYNC_PROCESSES.pop(run_id, None)
    output = "\n".join(tail)
    if SYNC_RUNS[run_id].get("status") == "stopping":
        SYNC_RUNS[run_id].update(status="stopped", output=output)
    elif process.returncode == 0:
        SYNC_RUNS[run_id].update(status="done", output=output)
    else:
        SYNC_RUNS[run_id].update(status="failed", output=output,
                                 error=f"同步进程退出码 {process.returncode}，请查看下方输出。")


@router.post("/sync")
def start_sync():
    """在后台跑 platform_sync.py sync，把官网对战记录增量拉到本地（只读、幂等）。"""
    run_id = uuid.uuid4().hex
    SYNC_RUNS[run_id] = {"status": "starting", "output": "", "error": None}
    threading.Thread(target=_run_sync_worker, args=(run_id,), daemon=True).start()
    return {"run_id": run_id}


@router.get("/sync/{run_id}")
def poll_sync(run_id: str):
    run = SYNC_RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "找不到这个同步任务。")
    return run


@router.post("/sync/{run_id}/stop")
def stop_sync(run_id: str):
    """停止正在进行的同步（终止 platform_sync 子进程）。"""
    run = SYNC_RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "找不到这个同步任务。")
    process = SYNC_PROCESSES.get(run_id)
    if process is not None and process.poll() is None:
        process.terminate()
        run["status"] = "stopping"
        return {"stopped": True, "run_id": run_id}
    return {"stopped": False, "run_id": run_id, "status": run["status"]}
