"""复盘笔记：挂在对局下的独立实体（增删改查）+ AI 提炼。

复盘笔记与进化库洞察的区别：
- 进化库洞察（insight）：跨对局复用的「当 X 时应该 Y」战术教训/优点。
- 复盘笔记（note）：对某一场对局的归因总结（这场为什么赢/输、关键转折、下一轮验证项）。

AI 提炼默认用官方的「感知 / 决策 / 执行」三层归因写作；写作逻辑后续可再细化。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .guidance import IMPROVEMENT_METHODOLOGY
from .version_compare import _call_deepseek, api_key

router = APIRouter(prefix="/api/notes")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "replays.sqlite3"
MODEL = "deepseek-v4-pro"


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def prepare_note_table(connection):
    """建 note 表；首次创建时把旧 replay.notes 一次性迁成独立笔记，避免丢用户手写内容。"""
    existed = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='note'"
    ).fetchone() is not None
    connection.execute(
        "CREATE TABLE IF NOT EXISTS note ("
        "id TEXT PRIMARY KEY, replay_id TEXT, title TEXT NOT NULL DEFAULT '', "
        "content TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    if not existed:
        now = datetime.now(timezone.utc).astimezone().isoformat()
        rows = connection.execute(
            "SELECT id, name, notes FROM replay WHERE notes IS NOT NULL AND notes != ''"
        ).fetchall()
        for replay_id, name, notes in rows:
            connection.execute(
                "INSERT INTO note (id, replay_id, title, content, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, replay_id, f"复盘：{name}", notes.strip(), now, now),
            )


def _to_note(row):
    identifier, replay_id, title, content, created_at, updated_at, replay_name = row
    return {
        "id": identifier, "replay_id": replay_id, "title": title, "content": content,
        "created_at": created_at, "updated_at": updated_at, "replay_name": replay_name,
    }


def _replay_observation(name: str, version: str, my_side: str | None, payload: dict) -> str:
    side = "红方" if my_side == "Enemies" else "蓝方"
    lines = [f"对局：{name}（策略 {version}）", f"我方阵营：{side}"]
    aircraft = [track for track in payload["tracks"] if track["kind"] == "aircraft"]
    lines.append("")
    lines.append("=== 参战飞机 ===")
    for track in aircraft:
        coalition = (track.get("coalition") or "").strip().lower()
        plane_side = "红方" if coalition in ("enemies", "red", "hostile") else "蓝方"
        platform = track.get("platform") or track.get("typeName") or ""
        lines.append(f"{plane_side} · {track['name']}（{platform}）")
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


def _request_note(key: str, observation: str) -> dict:
    system = (
        "你是 BVR 超视距空战 Agent 的复盘教练。根据一场对局的完整事件时间线与统计，"
        "写一篇结构清晰的复盘笔记。\n\n"
        + IMPROVEMENT_METHODOLOGY +
        "\n\n复盘笔记写作要求：\n"
        "1. 按三层归因组织：感知（当时该知道的知道了吗）— 决策（规则/阈值/优先级选对了吗）— 执行（机动效果符合预期吗）；\n"
        "2. 每一层落到具体事件（引用 T=xx.xs 的事件），不空谈；\n"
        "3. 结尾给一句「下一轮验证项」，写清下一版具体改什么、怎么验证；\n"
        "4. 简洁中文，整体 300~600 字。\n"
        "返回 JSON 对象，字段为 title（一句话标题）与 content（笔记正文，可含换行）。"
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
    try:
        result = json.loads(_call_deepseek(key, payload))
    except ValueError as error:
        raise HTTPException(502, "DeepSeek 返回的复盘笔记格式无效。") from error
    title = str(result.get("title") or "").strip()
    content = str(result.get("content") or "").strip()
    if not title and not content:
        raise HTTPException(502, "DeepSeek 未返回复盘笔记内容。")
    return {"title": title or "复盘笔记", "content": content}


# ---------------------------------------------------------------- 端点

@router.get("")
def list_notes(replay_id: str | None = None):
    base = (
        "SELECT n.id, n.replay_id, n.title, n.content, n.created_at, n.updated_at, "
        "COALESCE(r.name, '') AS replay_name "
        "FROM note n LEFT JOIN replay r ON n.replay_id = r.id "
    )
    with database() as connection:
        if replay_id:
            rows = connection.execute(
                base + "WHERE n.replay_id = ? ORDER BY n.updated_at DESC", (replay_id,),
            ).fetchall()
        else:
            rows = connection.execute(base + "ORDER BY n.updated_at DESC").fetchall()
    return [_to_note(row) for row in rows]


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replay_id: str | None = None
    title: str = Field(default="", max_length=200)
    content: str = Field(default="", max_length=20000)


@router.post("", status_code=201)
def create_note(request: NoteCreate):
    identifier = uuid.uuid4().hex
    now = datetime.now(timezone.utc).astimezone().isoformat()
    with database() as connection, connection:
        connection.execute(
            "INSERT INTO note (id, replay_id, title, content, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (identifier, request.replay_id, request.title.strip(), request.content, now, now),
        )
    return {"id": identifier}


class NoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=200)
    content: str = Field(default="", max_length=20000)


@router.patch("/{note_id}")
def update_note(note_id: str, request: NoteUpdate):
    now = datetime.now(timezone.utc).astimezone().isoformat()
    with database() as connection, connection:
        change = connection.execute(
            "UPDATE note SET title = ?, content = ?, updated_at = ? WHERE id = ?",
            (request.title.strip(), request.content, now, note_id),
        )
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这条复盘笔记。")
    return {"id": note_id}


@router.delete("/{note_id}")
def delete_note(note_id: str):
    with database() as connection, connection:
        change = connection.execute("DELETE FROM note WHERE id = ?", (note_id,))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这条复盘笔记。")
    return {"deleted": note_id}


class NoteExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replay_id: str = Field(min_length=1)


@router.post("/extract")
def extract_note(request: NoteExtractRequest):
    """对指定对局用大模型生成一篇复盘笔记草稿（不落库，用户确认后再保存）。"""
    key = api_key()
    if not key:
        raise HTTPException(503, "请先在本机配置 DeepSeek API Key。")
    with database() as connection:
        row = connection.execute(
            "SELECT name, version, my_side, payload FROM replay WHERE id = ?", (request.replay_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这份对局记录。")
    name, version, my_side, payload_json = row
    observation = _replay_observation(name, version, my_side, json.loads(payload_json))
    return _request_note(key, observation)
