"""改进策略：以 plan-reflect-reflexion 半自动循环生成新版本。

流程：
1. 上传当前策略（player.py 或含 player.py 的 zip）+ 策略名 → 读取进化库洞察 →
   DeepSeek 生成第一轮（计划 + 变更文件集）。
2. 用户对每轮「确认保存」或「继续迭代（带反馈）」。
3. 确认后把改动文件的新内容 + 其余文件原样，按原目录结构打包成可直接提交的
   data/evolutions/{name}.zip。

大模型输出的是一组「变更文件」（path → 完整新内容），未出现在变更集里的文件原样保留；
因此它可改核心模块（config/settings/树结构/规划器等），而不再局限于 player.py。
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import threading
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from .evaluation import _mission_ok, _run_one_matchup, _runner_path, load_config
from .guidance import IMPROVEMENT_METHODOLOGY, PLAYER_CONTRACT
from .opponents import list_opponents
from .platform import aggregate_player_results
from .version_compare import _call_deepseek, api_key, decode_source

router = APIRouter(prefix="/api/evolution")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "replays.sqlite3"
EVOLUTION_DIR = ROOT / "data" / "evolutions"
MODEL = "deepseek-v4-pro"
MAX_ROUNDS = 12
MAX_PACKAGE_BYTES = 50 * 1024 * 1024  # 与赛事提交上限一致


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def prepare_evolution_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS evolution_session ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, baseline TEXT NOT NULL, "
        "package_files TEXT NOT NULL DEFAULT '[]', insights TEXT NOT NULL DEFAULT '[]', "
        "round INTEGER NOT NULL DEFAULT 0, plan TEXT NOT NULL DEFAULT '', "
        "code TEXT NOT NULL DEFAULT '[]', used TEXT NOT NULL DEFAULT '[]', "
        "feedback TEXT NOT NULL DEFAULT '', "
        "status TEXT NOT NULL DEFAULT 'pending_review', saved_path TEXT, created_at TEXT NOT NULL)"
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(evolution_session)")}
    if "package_files" not in columns:
        connection.execute("ALTER TABLE evolution_session ADD COLUMN package_files TEXT NOT NULL DEFAULT '[]'")
    if "used" not in columns:
        connection.execute("ALTER TABLE evolution_session ADD COLUMN used TEXT NOT NULL DEFAULT '[]'")
    if "verify_result" not in columns:
        connection.execute("ALTER TABLE evolution_session ADD COLUMN verify_result TEXT NOT NULL DEFAULT '{}'")


def _load_insights(connection) -> list[dict]:
    rows = connection.execute(
        "SELECT id, insight, code, tags, source, effect, verified, verify_note FROM insight "
        "ORDER BY CASE verified WHEN 'win' THEN 0 WHEN 'draw' THEN 1 WHEN 'lose' THEN 2 ELSE 3 END, "
        "created_at DESC"
    ).fetchall()
    return [{
        "id": row[0], "insight": row[1], "code": row[2],
        "tags": json.loads(row[3] or "[]"), "source": row[4], "effect": row[5],
        "verified": row[6], "verify_note": row[7],
    } for row in rows]


def _load_notes(connection) -> list[dict]:
    """读取近期复盘笔记（最多 20 条），供改进生成时参考用户对近期对局的归因结论。"""
    rows = connection.execute(
        "SELECT n.title, n.content, COALESCE(r.name, '') FROM note n "
        "LEFT JOIN replay r ON n.replay_id = r.id "
        "ORDER BY n.updated_at DESC LIMIT 20"
    ).fetchall()
    return [{"title": row[0], "content": row[1], "replay_name": row[2]} for row in rows]


def _notes_text(notes: list[dict]) -> str:
    if not notes:
        return "（暂无复盘笔记，可自由改进，但说明理由）"
    lines = []
    for index, note in enumerate(notes, 1):
        source = note.get("replay_name") or "未关联对局"
        line = f"{index}. [{source}] {note['title']}"
        if note.get("content"):
            line += "\n   " + note["content"].replace("\n", "\n   ")
        lines.append(line)
    return "\n".join(lines)


# 自动验证：把已保存的提交包拿去和对手清单逐个打，汇总胜率并回写洞察。
VERIFY_RUNS: dict[str, dict] = {}


def _auto_verify_worker(run_id: str, session_id: str, zip_path: str, opponents: list[dict], used: list[dict], rounds: int):
    config = load_config()
    python = config["python"]
    host = config["host"]
    port = config["port"]
    runner = _runner_path()
    results = []
    total_win = 0.0
    valid = 0
    for index, opp in enumerate(opponents):
        output = Path(ROOT) / "data" / "verifies" / run_id / f"opp_{index:02d}"
        output.mkdir(parents=True, exist_ok=True)
        VERIFY_RUNS[run_id].update(status="running", completed=index, total=len(opponents),
                                   current=opp["name"])
        summary = _run_one_matchup(python, runner, zip_path, opp["path"], rounds, host, port, output)
        if summary is None:
            results.append({"opponent": opp["name"], "error": "对局失败或未产生结果"})
            continue
        a_score = summary.get("A") or {}
        win_rate = a_score.get("win_rate")
        score_rate = a_score.get("score_rate")
        results.append({
            "opponent": opp["name"], "win_rate": win_rate, "score_rate": score_rate,
            "completed": a_score.get("valid_games", 0),
        })
        if win_rate is not None:
            total_win += win_rate
            valid += 1
    aggregate_win = (total_win / valid) if valid else None
    verdict = "win" if (aggregate_win is not None and aggregate_win >= 0.5) else "lose"
    if aggregate_win is None:
        note = f"{len(opponents)} 个对手均未产生有效对局（可能环境未启动或全部失败）"
    else:
        note = f"{valid} 个对手，平均胜率 {aggregate_win:.1%}"
    verify_result = {"win_rate": aggregate_win, "verdict": verdict, "note": note, "results": results}
    with database() as connection, connection:
        for item in used:
            connection.execute(
                "UPDATE insight SET verified = ?, verify_note = ? WHERE id = ?",
                (verdict, note, item["id"]),
            )
        connection.execute(
            "UPDATE evolution_session SET verify_result = ? WHERE id = ?",
            (json.dumps(verify_result, ensure_ascii=False), session_id),
        )
    VERIFY_RUNS[run_id].update(status="done", results=results,
                               aggregate={"win_rate": aggregate_win, "verdict": verdict, "note": note})


def _clean_rel(rel: str) -> str:
    """清理包内相对路径，去掉绝对路径前缀与 .. 穿越，保证写盘安全。"""
    rel = rel.replace("\\", "/").lstrip("/")
    parts = [part for part in rel.split("/") if part not in ("", ".", "..")]
    return "/".join(parts) or "player.py"


def _decode_text(raw: bytes) -> str | None:
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        content = raw.decode(encoding)
    except UnicodeError:
        return None
    return None if "\x00" in content else content


def _read_package(file: UploadFile) -> list[dict]:
    """读取上传的 player.py 或 zip，保留包内相对路径。

    返回 [{"path": 包内相对路径, "filename": 文件名, "content": 文本内容}]，跳过目录与二进制。
    """
    name = Path((file.filename or "").replace("\\", "/")).name
    if not name:
        raise HTTPException(400, "请选择 player.py 或 zip 文件。")
    raw = file.file.read(MAX_PACKAGE_BYTES + 1)
    if len(raw) > MAX_PACKAGE_BYTES:
        raise HTTPException(413, "提交包超过 50 MB 上限。")
    if name.lower().endswith(".zip"):
        try:
            archive = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile as error:
            raise HTTPException(400, f"{name} 不是有效的 zip 压缩包。") from error
        entries = []
        for info in archive.infolist():
            if info.is_dir():
                continue
            rel = info.filename.replace("\\", "/")
            parts = rel.split("/")
            if "__pycache__" in parts or rel.endswith((".pyc", ".pyo")):
                continue
            content = _decode_text(archive.read(info))
            if content is None:
                continue
            clean = _clean_rel(rel)
            entries.append({"path": clean, "filename": Path(clean).name, "content": content})
        if not entries:
            raise HTTPException(400, "zip 里没有可读的源码文件。")
        return entries
    content = decode_source(raw, name, "当前策略")
    return [{"path": _clean_rel(name), "filename": name, "content": content}]


def _has_player(sources: list[dict]) -> bool:
    if any(s["filename"].lower() == "player.py" for s in sources):
        return True
    py_files = [s for s in sources if s["filename"].lower().endswith(".py")]
    return len(py_files) == 1


def _baseline_text(sources) -> str:
    return "\n\n".join(f"### {entry['path']}\n{entry['content']}" for entry in sources)


def _insight_text(insights) -> str:
    if not insights:
        return "（进化库暂无洞察，可自由改进，但说明理由）"
    mark = {"win": "[已验证有效]", "lose": "[验证存疑]", "draw": "[验证平局]"}
    lines = []
    for index, item in enumerate(insights, 1):
        tag = mark.get(item.get("verified"), "")
        line = f"{index}. {tag}{item['insight']}"
        if item.get("effect"):
            line += f"（预期效果：{item['effect']}）"
        if item.get("code"):
            line += "\n   参考代码：\n    " + item["code"].replace("\n", "\n    ")
        lines.append(line)
    return "\n".join(lines)


def _request_improvement(key: str, sources, insights, feedback: str, notes: list[dict]) -> tuple[str, list[dict], list[dict]]:
    system = (
        "你是 BVR 超视距空战 Agent 的进化教练。根据当前策略完整源码、进化库中已确认的战术优点、"
        "近期复盘笔记、以及用户反馈，改进生成新一版。\n\n"
        + PLAYER_CONTRACT +
        "\n\n" + IMPROVEMENT_METHODOLOGY +
        "\n\n改进要求："
        "0. 【硬约束·不可违反】禁止修改导弹防御阈值与防御逻辑：settings.py 的 threat_range_m / threat_ttc_s / urgent_range_m / defense_hold_s，以及 adaptive.py 里的 incoming / TTC 判定与 BEAM_DEFEND / EXTEND 选择一律不得改动——这是保命逻辑，实战已证明收紧（如 urgent 收到 24km）会被集火打掉。改进应集中在进攻侧：tree.py 的 build_wall_tree 分支与优先级、flight.py 的接敌几何 / 发射时机 / 目标分配 / 发射节奏。"
        "1. 输出一个「变更文件集」：返回 JSON 对象，字段为 plan（字符串）与 files（数组，元素为 {path, content}），"
        "files 里是你要改写的文件的完整新内容，未出现在 files 里的文件会被原样保留；"
        "2. 改动必须是「行为级」的：要真正改变某个决策的分支 / 时机 / 几何，禁止只把参数值微调一下敷衍了事（例如把发射距离 70km 改成 62km、或只翻转某个布尔开关这种对行为几乎无影响的改动）；优先改 tree.py 的 build_wall_tree 分支与优先级、flight.py 的接敌几何 / 发射时机 / 目标分配；"
        "3. plan 与 files 必须一一对应：plan 里写的每一条改进（例如「按目标姿态分级发射 62/54/35km」），files 里都必须有对应的、能落地的代码实现；禁止 plan 写得宏大、files 却只改一个参数值；"
        "4. 一次只改 1~3 个文件、少量关键点，不推翻重写；大文件（如 flight.py）尽量不改，确需改动必须输出该文件完整内容；"
        "5. 每一条改动都要符合方法论的「当 X 时，应该 Y」，并在 plan 里写明对应了哪个决策点/哪条战术；"
        "6. 只用 numpy 与 Python 标准库；path 必须严格照抄「当前策略源码」里 `### ` 标题给出的完整包内路径（含顶层目录，例如 SkateGuard_v3_2_1/selective62_core/settings.py），禁止省略前缀或改写；"
        "7. 返回 JSON 对象，字段为 plan、files、used：used 是数组，列出你实际借鉴了的洞察编号（对应上面洞察列表的 1 起序号；没有借鉴就返回空数组）。"
        "8. 改之前必须先读懂「当前策略源码」里 build_wall_tree 的 return 语句，确认当前实际生效的是哪套树（例如文件中可能同时存在 tactics 和 independent 两套，只有被 return 的那套才生效）；只改真正被 return 的那条路径，禁止改动文件中已存在但未被 return 的死代码（改死代码不会改变任何行为）。"
        "plan 用简洁中文，files 里的 content 是完整 Python 源码。"
    )
    user = (
        "当前策略源码：\n\n" + _baseline_text(sources) +
        "\n\n===== 进化库洞察 =====\n\n" + _insight_text(insights) +
        "\n\n===== 近期复盘笔记 =====\n\n" + _notes_text(notes) +
        "\n\n===== 用户反馈 =====\n\n" + (feedback or "（无，首次生成）")
    )
    payload = {
        "model": MODEL,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "max_tokens": 32000,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    try:
        result = json.loads(_call_deepseek(key, payload))
        plan = str(result.get("plan") or "").strip()
        files = _parse_files(result.get("files"))
        used = _parse_used(result.get("used"), insights)
    except (ValueError, TypeError) as error:
        raise HTTPException(502, "DeepSeek 返回的改进结果格式无效。") from error
    if not files:
        raise HTTPException(502, "DeepSeek 未返回可用的代码改动。")
    return plan, files, used


def _parse_files(raw) -> list[dict]:
    """把 DeepSeek 返回的 files 解析成 [{path, content}]；兼容旧的单 code 字符串。"""
    if isinstance(raw, str):
        raw = [{"path": "player.py", "content": raw}]
    if not isinstance(raw, list):
        return []
    files = []
    for item in raw:
        if isinstance(item, dict) and item.get("path") and isinstance(item.get("content"), str):
            content = item["content"].strip()
            if content:
                files.append({"path": _clean_rel(item["path"]), "content": content})
    return files


def _parse_used(raw, insights: list[dict]) -> list[dict]:
    """把 DeepSeek 返回的 used 序号数组映射成 [{id, insight}]。"""
    if not isinstance(raw, list):
        return []
    used = []
    for item in raw:
        try:
            index = int(item) - 1
        except (ValueError, TypeError):
            continue
        if 0 <= index < len(insights):
            used.append({"id": insights[index]["id"], "insight": insights[index]["insight"]})
    return used


def _safe_name(name: str) -> str:
    safe = "".join(char if char.isalnum() or char in "-_." else "_" for char in name).strip("._")
    return safe or "evolution"


def _merge_package(package_files: list[dict], changed_files: list[dict]) -> list[dict]:
    """改动文件用新内容、其余原样，并保留新增文件。

    大模型偶尔会漏写顶层目录前缀（例如把 SkateGuard_v3_2_1/selective62_core/settings.py
    写成 selective62_core/settings.py），这里按「完全一致 → 后缀一致 → 同名文件」逐级匹配，
    确保改动落到原文件上，而不是被当成根目录下的死文件。
    """
    def basename(rel: str) -> str:
        return rel.rsplit("/", 1)[-1]

    def match_quality(changed_path: str, pkg_path: str) -> int:
        if changed_path == pkg_path:
            return 3
        if pkg_path.endswith("/" + changed_path):
            return 2
        if basename(changed_path) == basename(pkg_path):
            return 1
        return 0

    merged = []
    remaining = list(changed_files)
    for entry in package_files:
        best = None
        best_quality = 0
        for changed in remaining:
            quality = match_quality(changed["path"], entry["path"])
            if quality > best_quality:
                best_quality = quality
                best = changed
        if best is not None and best_quality > 0:
            merged.append({"path": entry["path"], "content": best["content"]})
            remaining.remove(best)
        else:
            merged.append({"path": entry["path"], "content": entry["content"]})
    merged.extend(remaining)
    return merged


def _save_package(name: str, files: list[dict]) -> str:
    """按原目录结构写文件并打包成可提交的 zip，返回 zip 路径。"""
    safe = _safe_name(name)
    target = EVOLUTION_DIR / safe
    target.mkdir(parents=True, exist_ok=True)
    for entry in files:
        rel = _clean_rel(entry["path"])
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(entry["content"], encoding="utf-8")
    zip_path = EVOLUTION_DIR / f"{safe}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in files:
            archive.writestr(_clean_rel(entry["path"]), entry["content"])
    return str(zip_path)


def _serialize(row) -> dict:
    return {
        "id": row[0], "name": row[1], "baseline": row[2],
        "package_files": json.loads(row[3] or "[]"),
        "insights": row[4], "round": row[5], "plan": row[6],
        "files": json.loads(row[7] or "[]"),
        "used": json.loads(row[8] or "[]"),
        "feedback": row[9], "status": row[10], "saved_path": row[11],
        "created_at": row[12],
        "verify_result": json.loads(row[13] or "{}"),
    }


SESSION_COLUMNS = ("id, name, baseline, package_files, insights, round, plan, code, used, feedback, status, saved_path, created_at, verify_result")


@router.post("/start")
def start_evolution(name: str = Form(..., max_length=80), file: UploadFile = File(...)):
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    if not name.strip():
        raise HTTPException(400, "请填写策略名。")
    sources = _read_package(file)
    if not _has_player(sources):
        raise HTTPException(400, "当前策略里没有 player.py 入口文件，无法作为改进基准。")
    package_files = [{"path": s["path"], "content": s["content"]} for s in sources]
    baseline = _baseline_text(sources)
    with database() as connection, connection:
        insights = _load_insights(connection)
        insights_json = json.dumps(insights, ensure_ascii=False)
        notes = _load_notes(connection)
    plan, files, used = _request_improvement(key, sources, insights, "", notes)
    session_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).astimezone().isoformat()
    with database() as connection, connection:
        connection.execute(
            "INSERT INTO evolution_session "
            "(id, name, baseline, package_files, insights, round, plan, code, used, feedback, status, saved_path, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, name.strip(), baseline, json.dumps(package_files, ensure_ascii=False),
             insights_json, 1, plan, json.dumps(files, ensure_ascii=False),
             json.dumps(used, ensure_ascii=False), "",
             "pending_review", None, created_at),
        )
    return {"id": session_id, "name": name.strip(), "round": 1, "plan": plan, "files": files,
            "used": used, "status": "pending_review", "insight_count": len(insights), "changed_count": len(files)}


class IterateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["save", "continue"]
    feedback: str = Field(default="", max_length=2000)


@router.post("/{session_id}/iterate")
def iterate_evolution(session_id: str, request: IterateRequest):
    with database() as connection, connection:
        row = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM evolution_session WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次改进会话。")
    session = _serialize(row)
    if request.action == "save":
        merged = _merge_package(session["package_files"], session["files"])
        saved_path = _save_package(session["name"], merged)
        with database() as connection, connection:
            connection.execute(
                "UPDATE evolution_session SET status = 'saved', saved_path = ? WHERE id = ?",
                (saved_path, session_id),
            )
        return {"action": "save", "saved_path": saved_path, "status": "saved"}
    if session["round"] >= MAX_ROUNDS:
        raise HTTPException(400, f"已达到最大迭代轮数（{MAX_ROUNDS}）。")
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    # 当前完整包 = 上一轮改动文件 + 原样文件，作为新一轮的输入上下文
    current_package = _merge_package(session["package_files"], session["files"])
    insights = json.loads(session["insights"])
    with database() as connection:
        notes = _load_notes(connection)
    plan, files, used = _request_improvement(key, current_package, insights, request.feedback.strip(), notes)
    next_round = session["round"] + 1
    with database() as connection, connection:
        connection.execute(
            "UPDATE evolution_session SET round = ?, plan = ?, code = ?, used = ?, feedback = ?, status = 'pending_review' WHERE id = ?",
            (next_round, plan, json.dumps(files, ensure_ascii=False),
             json.dumps(used, ensure_ascii=False), request.feedback.strip(), session_id),
        )
    return {"id": session_id, "round": next_round, "plan": plan, "files": files, "used": used, "status": "pending_review"}


@router.post("/{session_id}/reveal")
def reveal_evolution(session_id: str):
    """在系统文件管理器中打开本次改进已保存的提交包所在位置。"""
    with database() as connection:
        row = connection.execute(
            "SELECT saved_path FROM evolution_session WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None or not row[0]:
        raise HTTPException(400, "这次会话还没有保存文件。")
    path = Path(row[0])
    if not path.is_file():
        raise HTTPException(404, "保存的文件已不存在。")
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])
    return {"revealed": str(path)}


@router.get("")
def list_evolution_sessions():
    with database() as connection:
        rows = connection.execute(
            "SELECT id, name, round, status, saved_path, created_at FROM evolution_session ORDER BY created_at DESC"
        ).fetchall()
    return [{
        "id": row[0], "name": row[1], "round": row[2], "status": row[3],
        "saved_path": row[4], "created_at": row[5],
    } for row in rows]


@router.get("/{session_id}")
def get_evolution_session(session_id: str):
    with database() as connection:
        row = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM evolution_session WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次改进会话。")
    return _serialize(row)


@router.delete("/{session_id}")
def delete_evolution_session(session_id: str):
    """删除一次改进会话（数据库记录）。已保存的 zip 提交包保留在磁盘，不随会话删除。"""
    with database() as connection, connection:
        change = connection.execute("DELETE FROM evolution_session WHERE id = ?", (session_id,))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这次改进会话。")
    return {"deleted": session_id}


class AutoVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rounds: int = Field(default=20, ge=2, le=200)


@router.post("/{session_id}/auto-verify")
def auto_verify_session(session_id: str, request: AutoVerifyRequest):
    """把已保存的提交包拿去和对手清单自动试跑，汇总胜率并回写本轮用到的洞察。"""
    with database() as connection:
        row = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM evolution_session WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次改进会话。")
    session = _serialize(row)
    if not session["saved_path"] or not Path(session["saved_path"]).is_file():
        raise HTTPException(400, "这一版还没保存成提交包，先「确认保存」再自动验证。")
    opponents = list_opponents()
    if not opponents:
        raise HTTPException(400, "对手清单为空，请先在 data/opponents.json 配置对手。")
    config = load_config()
    if not Path(config["python"]).is_file():
        raise HTTPException(400, "未找到 bvr_env 解释器，请先在 data/bvr_checker_config.json 配置 python。")
    if not _mission_ok(config["host"], config["port"]):
        raise HTTPException(400, f"AFSIM 环境未启动：{config['host']}:{config['port']} 连不上。")
    run_id = uuid.uuid4().hex
    VERIFY_RUNS[run_id] = {"status": "starting", "completed": 0, "total": len(opponents),
                           "current": None, "results": None, "aggregate": None, "error": None}
    threading.Thread(target=_auto_verify_worker,
                     args=(run_id, session_id, session["saved_path"], opponents, session["used"], request.rounds),
                     daemon=True).start()
    return {"run_id": run_id}


@router.get("/auto-verify/{run_id}")
def poll_auto_verify(run_id: str):
    run = VERIFY_RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, "找不到这个自动验证任务。")
    return run


@router.post("/{session_id}/auto-link-platform")
def auto_link_platform(session_id: str):
    """按会话策略名在平台对战里匹配战绩，汇总胜负并回写到本轮用到的洞察。"""
    with database() as connection:
        row = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM evolution_session WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次改进会话。")
    session = _serialize(row)
    if not session["used"]:
        raise HTTPException(400, "这一轮没有借鉴任何洞察，无需回写。")
    stats = aggregate_player_results(session["name"])
    if not stats["available"] or stats["total"] == 0:
        hint = ""
        if stats.get("names"):
            hint = f"平台里已有的我方策略名：{'、'.join(stats['names'][:12])}。"
        raise HTTPException(404, f"平台对战里没有找到「{session['name']}」这个我方策略的记录。{hint}请确认改进策略里填的策略名和平台提交名一致，或先同步平台对战。")
    if stats["wins"] > stats["losses"]:
        verdict = "win"
    elif stats["losses"] > stats["wins"]:
        verdict = "lose"
    else:
        verdict = "draw"
    note = f"平台对战：{stats['total']} 场（胜{stats['wins']} 负{stats['losses']} 平{stats['draws']}）"
    with database() as connection, connection:
        for item in session["used"]:
            connection.execute(
                "UPDATE insight SET verified = ?, verify_note = ? WHERE id = ?",
                (verdict, note, item["id"]),
            )
    return {"verdict": verdict, "stats": stats, "note": note}
