"""进化库：存储「战术洞察 + 代码片段」，供后续版本改进时借鉴。

每条洞察记录一个可复用的战术/决策优点，含对应代码片段、标签、来源与效果，
由大模型从版本对比中提炼、经用户确认后入库。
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
from typing import Literal

router = APIRouter(prefix="/api/insights")
ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "replays.sqlite3"


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def prepare_insight_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS insight ("
        "id TEXT PRIMARY KEY, insight TEXT NOT NULL, code TEXT NOT NULL DEFAULT '', "
        "tags TEXT NOT NULL DEFAULT '[]', source TEXT NOT NULL DEFAULT '', "
        "effect TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)"
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(insight)")}
    if "verified" not in columns:
        connection.execute("ALTER TABLE insight ADD COLUMN verified TEXT")
    if "verify_note" not in columns:
        connection.execute("ALTER TABLE insight ADD COLUMN verify_note TEXT NOT NULL DEFAULT ''")
    if "verify_plan" not in columns:
        connection.execute("ALTER TABLE insight ADD COLUMN verify_plan TEXT NOT NULL DEFAULT '{}'")


class InsightCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insight: str = Field(min_length=1, max_length=2000)
    code: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    source: str = Field(default="", max_length=200)
    effect: str = Field(default="", max_length=2000)
    verify_plan: dict = Field(default_factory=dict)


class InsightUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insight: str = Field(min_length=1, max_length=2000)
    code: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    source: str = Field(default="", max_length=200)
    effect: str = Field(default="", max_length=2000)
    verify_plan: dict = Field(default_factory=dict)


def _to_insight(row):
    identifier, insight, code, tags, source, effect, created_at, verified, verify_note, verify_plan = row
    return {
        "id": identifier, "insight": insight, "code": code,
        "tags": json.loads(tags or "[]"), "source": source, "effect": effect,
        "created_at": created_at, "verified": verified, "verify_note": verify_note,
        "verify_plan": json.loads(verify_plan or "{}"),
    }


@router.get("")
def list_insights():
    with database() as connection:
        rows = connection.execute(
            "SELECT id, insight, code, tags, source, effect, created_at, verified, verify_note, verify_plan "
            "FROM insight "
            "ORDER BY CASE verified WHEN 'win' THEN 0 WHEN 'draw' THEN 1 WHEN 'lose' THEN 2 ELSE 3 END, "
            "created_at DESC"
        ).fetchall()
    return [_to_insight(row) for row in rows]


@router.post("", status_code=201)
def create_insight(request: InsightCreate):
    identifier = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).astimezone().isoformat()
    with database() as connection, connection:
        connection.execute(
            "INSERT INTO insight (id, insight, code, tags, source, effect, created_at, verify_plan) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (identifier, request.insight.strip(), request.code,
             json.dumps(request.tags, ensure_ascii=False),
             request.source.strip(), request.effect.strip(), created_at,
             json.dumps(request.verify_plan, ensure_ascii=False)),
        )
    return {"id": identifier, "created_at": created_at}


@router.delete("/{insight_id}")
def delete_insight(insight_id: str):
    with database() as connection, connection:
        change = connection.execute("DELETE FROM insight WHERE id = ?", (insight_id,))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这条洞察。")
    return {"deleted": insight_id}


@router.patch("/{insight_id}")
def update_insight(insight_id: str, request: InsightUpdate):
    with database() as connection, connection:
        change = connection.execute(
            "UPDATE insight SET insight = ?, code = ?, tags = ?, source = ?, effect = ?, verify_plan = ? WHERE id = ?",
            (request.insight.strip(), request.code,
             json.dumps(request.tags, ensure_ascii=False),
             request.source.strip(), request.effect.strip(),
             json.dumps(request.verify_plan, ensure_ascii=False), insight_id),
        )
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这条洞察。")
    return {"id": insight_id}


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: Literal["win", "lose", "draw"]
    note: str = Field(default="", max_length=500)


@router.post("/{insight_id}/verify")
def verify_insight(insight_id: str, request: VerifyRequest):
    """标记一条洞察的实战验证结果（win/lose/draw），供改进生成时按证据排序。"""
    with database() as connection, connection:
        change = connection.execute(
            "UPDATE insight SET verified = ?, verify_note = ? WHERE id = ?",
            (request.result, request.note.strip(), insight_id),
        )
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这条洞察。")
    return {"id": insight_id, "verified": request.result}
