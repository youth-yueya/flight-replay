import json
import sqlite3
from contextlib import asynccontextmanager, closing
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .acmi import ReplayFormatError, parse_replay
from .demo import demo_acmi
from .elo import EloCsvError, MAX_CSV_BYTES, import_history, prepare_elo_table, read_history, read_matchups
from .evaluation import prepare_evaluation_table, router as evaluation_router
from .evolution import prepare_evolution_table, router as evolution_router
from .insight import prepare_insight_table, router as insight_router
from .note import prepare_note_table, router as note_router
from .opponents import router as opponents_router
from .platform import router as platform_router
from .version_compare import router as version_compare_router


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"
DATABASE = ROOT / "data" / "replays.sqlite3"
MAX_BYTES = 15 * 1024 * 1024
MAX_LOG_BYTES = 2 * 1024 * 1024
Side = Literal["Enemies", "Allies"]

# Results verified against the official match rows and their downloaded replays.
VERIFIED_MATCH_RESULTS = {
    "7bf959940ea639edcf5f5d1e0f6f17389fc6724d4f46c611ae0176798a27b215": {
        "matchId": 5512, "model": "cr777.1", "opponent": "第四次提交v2",
        "mySide": "Allies", "redScore": 1, "blueScore": 1, "eloDelta": 3.7,
    },
    "0c41417cede60508f5829588a3842fee9275a380fe3ffa19a61566d09f723c84": {
        "matchId": 5510, "model": "cr777.1", "opponent": "第四次提交v2",
        "mySide": "Enemies", "redScore": 0, "blueScore": 2, "eloDelta": -14.5,
    },
}


def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(DATABASE, timeout=10))


def save(connection, identifier, name, version, source, raw, my_side=None, my_callsign=""):
    replay = parse_replay(raw)
    if my_side is None and my_callsign:
        matches = {
            track["coalition"] for track in replay["tracks"]
            if track["kind"] == "aircraft" and track["name"].strip().casefold() == my_callsign
        }
        if len(matches) == 1 and matches <= {"Allies", "Enemies"}:
            my_side = matches.pop()
    connection.execute(
        "INSERT OR IGNORE INTO replay (id, name, version, source, raw, payload, my_side) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (identifier, name, version, source, raw, json.dumps(replay, ensure_ascii=False), my_side),
    )


def prepare_database():
    with database() as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS replay (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL,
                source TEXT NOT NULL, raw BLOB NOT NULL, payload TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT ''
            )
            """
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(replay)")}
        if "my_side" not in columns:
            connection.execute("ALTER TABLE replay ADD COLUMN my_side TEXT")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS replay_log ("
            "replay_id TEXT PRIMARY KEY, filename TEXT NOT NULL, content TEXT NOT NULL)"
        )
        prepare_elo_table(connection)
        prepare_evaluation_table(connection)
        prepare_insight_table(connection)
        prepare_evolution_table(connection)
        prepare_note_table(connection)
        demonstrations = (
            ("demo-a", "2v2 演示对局 · 基准", "V1.0", demo_acmi(False)),
            ("demo-b", "2v2 演示对局 · 调整", "V1.1", demo_acmi(True)),
        )
        for identifier, name, version, raw in demonstrations:
            existing = connection.execute("SELECT payload FROM replay WHERE id = ?", (identifier,)).fetchone()
            payload = json.dumps(parse_replay(raw), ensure_ascii=False)
            if existing is None:
                save(connection, identifier, name, version, "demo", raw)
            elif json.loads(existing[0]).get("schemaVersion") != 2:
                connection.execute(
                    "UPDATE replay SET name = ?, version = ?, raw = ?, payload = ? WHERE id = ? AND source = 'demo'",
                    (name, version, raw, payload, identifier),
                )
        for identifier, raw, payload in list(connection.execute("SELECT id, raw, payload FROM replay")):
            if json.loads(payload).get("schemaVersion") != 2:
                connection.execute(
                    "UPDATE replay SET payload = ? WHERE id = ?",
                    (json.dumps(parse_replay(raw), ensure_ascii=False), identifier),
                )


@asynccontextmanager
async def lifespan(app: FastAPI):
    prepare_database()
    yield


app = FastAPI(title="航迹复盘台", version="0.1.0", lifespan=lifespan)
app.include_router(version_compare_router)
app.include_router(evaluation_router)
app.include_router(insight_router)
app.include_router(evolution_router)
app.include_router(platform_router)
app.include_router(note_router)
app.include_router(opponents_router)


@app.get("/api/health", responses={503: {"description": "Database or frontend unavailable"}})
def health():
    try:
        with database() as connection:
            connection.execute("SELECT 1 FROM replay LIMIT 1").fetchone()
        database_status = "ok"
    except (OSError, sqlite3.Error):
        database_status = "unavailable"
    frontend_status = "ok" if (DIST / "index.html").is_file() and (DIST / "assets").is_dir() else "missing"
    is_ready = database_status == "ok" and frontend_status == "ok"
    return JSONResponse(
        {"status": "ok" if is_ready else "not_ready", "database": database_status, "frontend": frontend_status},
        status_code=200 if is_ready else 503,
    )


@app.get("/api/elo/history")
def elo_history(version: list[str] | None = Query(None, max_length=100)):
    with database() as connection:
        return {"series": read_history(connection, version)}


@app.get("/api/elo/matchups")
def elo_matchups():
    with database() as connection:
        return {"matchups": read_matchups(connection)}


@app.post("/api/elo/import")
def import_elo(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(400, "请选择 CSV 文件。")
    raw = file.file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(413, "评分 CSV 文件不能超过 2 MB。")
    try:
        with database() as connection, connection:
            return import_history(connection, raw)
    except EloCsvError as error:
        raise HTTPException(400, str(error)) from error


def summary(row):
    identifier, name, version, source, notes = row[:5]
    return {"id": identifier, "name": name, "version": version, "source": source, "notes": notes}


@app.get("/api/replays")
def list_replays():
    with database() as connection:
        rows = connection.execute(
            "SELECT id, name, version, source, notes FROM replay "
            "ORDER BY CASE WHEN source = 'demo' THEN 1 ELSE 0 END, "
            "CASE WHEN source = 'demo' THEN rowid ELSE -rowid END"
        )
        return [summary(row) for row in rows]


@app.get("/api/replays/{replay_id}")
def get_replay(replay_id: str):
    with database() as connection:
        row = connection.execute(
            "SELECT id, name, version, source, notes, payload, my_side, raw FROM replay WHERE id = ?", (replay_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这份记录。")
    replay = json.loads(row[5])
    # Previously imported records may have explicit events outside the sampled timeline.
    for event in replay["events"]:
        if event["kind"] == "event":
            event["time"] = min(replay["duration"], max(0.0, event["time"]))
    match_result = VERIFIED_MATCH_RESULTS.get(sha256(row[7]).hexdigest())
    return {**summary(row), **replay, "mySide": row[6], "verifiedMatchResult": match_result}


@app.post("/api/replays", status_code=201)
def import_replay(
    file: UploadFile = File(...),
    name: str = Form(..., max_length=80),
    version: str = Form(..., max_length=24),
    my_side: Side | None = Form(None),
    my_callsign: str = Form("", max_length=80),
):
    if not (file.filename or "").lower().endswith(".acmi"):
        raise HTTPException(400, "请选择 Tacview 文本 ACMI 文件（.acmi）。")
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "文件不能超过 15 MB。")
    if not name.strip() or not version.strip():
        raise HTTPException(400, "请填写记录名称和策略。")
    identifier = uuid4().hex
    try:
        with database() as connection, connection:
            save(connection, identifier, name.strip(), version.strip(), "import", raw,
                 my_side, my_callsign.strip().casefold())
    except ReplayFormatError as error:
        raise HTTPException(400, str(error)) from error
    return get_replay(identifier)


class Perspective(BaseModel):
    mySide: Side | None


@app.patch("/api/replays/{replay_id}/perspective")
def update_perspective(replay_id: str, request: Perspective):
    with database() as connection, connection:
        change = connection.execute("UPDATE replay SET my_side = ? WHERE id = ?", (request.mySide, replay_id))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这份记录。")
    return {"mySide": request.mySide}


def require_replay(connection, replay_id):
    if connection.execute("SELECT 1 FROM replay WHERE id = ?", (replay_id,)).fetchone() is None:
        raise HTTPException(404, "找不到这份记录。")


@app.get("/api/replays/{replay_id}/log")
def get_replay_log(replay_id: str):
    with database() as connection:
        require_replay(connection, replay_id)
        row = connection.execute("SELECT filename, content FROM replay_log WHERE replay_id = ?", (replay_id,)).fetchone()
    return {"filename": row[0], "content": row[1]} if row else None


@app.put("/api/replays/{replay_id}/log")
def upload_replay_log(replay_id: str, file: UploadFile = File(...)):
    filename = Path((file.filename or "").replace("\\", "/")).name
    if Path(filename).suffix.lower() not in {".log", ".txt", ".json", ".jsonl", ".csv"}:
        raise HTTPException(400, "请选择 LOG、TXT、JSON、JSONL 或 CSV 文本日志。")
    raw = file.file.read(MAX_LOG_BYTES + 1)
    if len(raw) > MAX_LOG_BYTES:
        raise HTTPException(413, "日志不能超过 2 MB。")
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        content = raw.decode(encoding)
    except UnicodeError as error:
        raise HTTPException(400, "请将日志保存为 UTF-8 或带 BOM 的 UTF-16。") from error
    if not content.strip() or "\x00" in content:
        raise HTTPException(400, "日志为空或包含非文本内容。")
    with database() as connection, connection:
        require_replay(connection, replay_id)
        connection.execute(
            "INSERT INTO replay_log (replay_id, filename, content) VALUES (?, ?, ?) "
            "ON CONFLICT(replay_id) DO UPDATE SET filename=excluded.filename, content=excluded.content",
            (replay_id, filename, content),
        )
    return {"filename": filename, "content": content}


class Notes(BaseModel):
    notes: str = Field(max_length=2000)


@app.patch("/api/replays/{replay_id}/notes")
def update_notes(replay_id: str, request: Notes):
    with database() as connection, connection:
        change = connection.execute("UPDATE replay SET notes = ? WHERE id = ?", (request.notes, replay_id))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这份记录。")
    return {"notes": request.notes}


@app.delete("/api/replays/{replay_id}")
def delete_replay(replay_id: str):
    with database() as connection, connection:
        connection.execute("DELETE FROM replay_log WHERE replay_id = ?", (replay_id,))
        connection.execute("DELETE FROM note WHERE replay_id = ?", (replay_id,))
        change = connection.execute("DELETE FROM replay WHERE id = ?", (replay_id,))
        if change.rowcount == 0:
            raise HTTPException(404, "找不到这份记录。")
    return {"deleted": replay_id}


if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    document = DIST / "index.html"
    if document.is_file():
        return FileResponse(document)
    return HTMLResponse(
        '<html lang="zh-CN"><meta charset="UTF-8"><h1>前端尚未构建</h1>'
        '<p>在 frontend 目录执行 npm ci 和 npm run build，然后重启 Python 服务。</p></html>',
        status_code=503,
    )
