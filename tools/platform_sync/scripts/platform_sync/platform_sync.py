#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BVR ELO 平台对战资料同步工具

只读工具：查询对战列表、下载 ACMI 回放与评估日志。
不创建对局、不上传 Player、不修改平台任何数据。

常用命令（推荐通过同目录 run.ps1 调用）：
  python platform_sync.py login              # 首次登录（弹出浏览器，手动输入账号密码）
  python platform_sync.py recon              # 登录后探测接口字段（诊断用）
  python platform_sync.py list               # 列出默认匹配（第二组）的对局
  python platform_sync.py sync --limit 2     # 小规模验证
  python platform_sync.py sync               # 增量下载全部匹配对局
  python platform_sync.py sync --only-losses # 只下载我方败局
  python platform_sync.py sync --only-draws  # 只下载平局
  python platform_sync.py sync --match-id 445 446
  python platform_sync.py sync --exclude-self-play
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
FINISHED_RESULTS = ("red_win", "blue_win", "draw")


# ---------------------------------------------------------------- 基础工具

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_config() -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    cfg.setdefault("base_url", "https://race.we-taos.com")
    cfg.setdefault("proxy", "http://127.0.0.1:7897")
    cfg.setdefault("download_root", r"D:\bvrprogram\platform_replays")
    cfg.setdefault("team_name", "第二组")
    cfg.setdefault("player_name_prefixes", ["CR7"])
    cfg.setdefault("request_interval_s", 1.0)
    cfg.setdefault("max_retries", 3)
    cfg.setdefault("page_size", 30)
    cfg.setdefault("timeout_ms", 60000)
    cfg.setdefault("user_data_dir", "browser_profile")
    return cfg


def resolve_path(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() else (SCRIPT_DIR / p)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_json_atomic(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def sanitize_filename(name: str, maxlen: int = 120) -> str:
    base = Path(str(name).replace("\\", "/")).name.strip()
    base = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base)
    base = base.strip("._") or "log"
    if len(base) > maxlen:
        stem, suffix = os.path.splitext(base)
        base = stem[: maxlen - len(suffix)] + suffix
    return base


def append_error(root: Path, match_id, stage: str, err) -> None:
    line = f"{now_iso()} | match={match_id} | stage={stage} | {str(err).replace(chr(10), ' ')[:500]}\n"
    with open(root / "download_errors.log", "a", encoding="utf-8") as f:
        f.write(line)


# ---------------------------------------------------------------- 回放/日志格式校验

def detect_acmi(data: bytes):
    """返回 (是否有效, 类型, 说明)。拒绝登录页/错误 HTML。"""
    if not data:
        return False, "empty", "0 字节"
    head = data[:1024]
    low = head.lower().lstrip()
    if low.startswith(b"<!doctype") or low.startswith(b"<html") or b"<body" in low[:400]:
        return False, "html", "疑似登录页或错误 HTML，不是回放"
    if data[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                snippet = gz.read(1024)
        except Exception as e:
            return False, "gzip-bad", f"gzip 解压失败：{e}"
        sl = snippet.lstrip()
        if b"FileType=ACMIGenerator" in snippet or sl.startswith(b"FileType=") or b"ACMIGenerator" in snippet:
            return True, "gzip-acmi", f"gzip 压缩 ACMI（解压头 {sl[:40]!r}）"
        return False, "gzip-unknown", f"gzip 内容不像 ACMI（{sl[:60]!r}）"
    if data[:4] == b"PK\x03\x04":
        return True, "zip", "ZIP 容器（按压缩包保存）"
    if low.startswith(b"filetype=") or b"acmigenerator" in low:
        return True, "text-acmi", "纯文本 ACMI"
    return False, "unknown", f"未知格式（头字节 {data[:16]!r}）"


def looks_like_login_html(text: str) -> bool:
    t = text.lstrip()[:2000].lower()
    if not (t.startswith("<!doctype") or t.startswith("<html")):
        return False
    return (
        len(text) < 1024
        or "bvr_token" in text
        or "<title>登录" in text
        or "请输入姓名或管理员发放的账号" in text
    )


# ---------------------------------------------------------------- 平台客户端

class AuthExpired(Exception):
    pass


class ApiError(Exception):
    pass


class Client:
    def __init__(self, cfg: dict, headless: bool = True):
        self.cfg = cfg
        self.headless = headless
        self.base = cfg["base_url"].rstrip("/")
        self.interval = float(cfg["request_interval_s"])
        self._last = 0.0
        self._pw = None
        self.ctx = None
        self.token = ""
        self.profile_dir = resolve_path(cfg["user_data_dir"])
        self.profile_dir.mkdir(parents=True, exist_ok=True)

    # ---- 生命周期
    def start(self):
        self._pw = sync_playwright().start()
        kwargs = dict(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            accept_downloads=True,
            viewport={"width": 1320, "height": 900},
            locale="zh-CN",
        )
        proxy = self.cfg.get("proxy")
        if proxy:
            kwargs["proxy"] = {"server": proxy}
        try:
            self.ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as e:
            msg = str(e)
            if "Executable doesn't exist" in msg or "executable" in msg.lower():
                print("Playwright 浏览器不可用，改用系统 Chrome。")
                kwargs["channel"] = "chrome"
                self.ctx = self._pw.chromium.launch_persistent_context(**kwargs)
            else:
                raise
        self.ctx.set_default_timeout(int(self.cfg["timeout_ms"]))

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def page(self):
        return self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()

    # ---- 登录态
    def load_token(self) -> str:
        page = self.page()
        try:
            page.goto(self.base + "/", wait_until="domcontentloaded",
                      timeout=int(self.cfg["timeout_ms"]))
        except Exception as e:
            raise ApiError(f"无法打开平台首页（请检查代理 {self.cfg.get('proxy')}）：{e}")
        try:
            token = page.evaluate("() => localStorage.getItem('bvr_token') || ''")
        except Exception:
            token = ""
        self.token = token or ""
        return self.token

    # ---- 限速
    def _wait_interval(self):
        gap = self.interval - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    # ---- API 请求
    def api(self, path: str, params: dict | None = None, raw: bool = False, retries: int | None = None):
        retries = self.cfg["max_retries"] if retries is None else retries
        url = self.base + "/api" + path
        last_err = None
        for attempt in range(retries + 1):
            self._wait_interval()
            try:
                resp = self.ctx.request.get(
                    url, params=params or {}, headers=self._headers(),
                    timeout=int(self.cfg["timeout_ms"]),
                )
            except Exception as e:
                last_err = e
                if attempt < retries:
                    delay = min(60, 5 * (2 ** attempt))
                    print(f"  ! 网络错误，{delay}s 后重试：{str(e)[:160]}")
                    time.sleep(delay)
                    continue
                raise ApiError(f"网络错误：{e}")

            status = resp.status
            if status == 401:
                raise AuthExpired()
            if status == 429 or status >= 500:
                if attempt < retries:
                    delay = min(60, 5 * (2 ** attempt))
                    print(f"  ! HTTP {status}（限流/服务端错误），退避 {delay}s 后重试")
                    time.sleep(delay)
                    continue
                raise ApiError(f"HTTP {status}")
            if status == 403:
                raise ApiError("HTTP 403 无权限")
            if status >= 400:
                detail = ""
                try:
                    detail = resp.json().get("detail", "")
                except Exception:
                    pass
                raise ApiError(f"HTTP {status} {detail}".strip())
            ctype = (resp.headers.get("content-type") or "").lower()
            if raw:
                return resp.body(), ctype, dict(resp.headers)
            if "json" not in ctype:
                snippet = resp.body()[:200].decode("utf-8", "replace")
                raise ApiError(f"预期 JSON，实际 {ctype or '未知类型'}：{snippet[:120]}")
            return resp.json()
        raise ApiError(str(last_err) if last_err else "未知请求错误")


def ensure_auth(client: Client) -> dict:
    token = client.load_token()
    if not token:
        raise AuthExpired()
    me = client.api("/auth/me")
    return me if isinstance(me, dict) else {}


# ---------------------------------------------------------------- 对局分类

def classify_row(row: dict, cfg: dict, targets: list[str]):
    """判断对局是否属于我方；返回 None 表示不匹配。"""
    red_team = (row.get("red_team_name") or "").strip()
    blue_team = (row.get("blue_team_name") or "").strip()
    red_name = (row.get("red_player_name") or "").strip()
    blue_name = (row.get("blue_player_name") or "").strip()
    team = cfg["team_name"]
    prefixes = [p.lower() for p in cfg.get("player_name_prefixes", []) if p]

    if targets:
        wanted = {t.lower() for t in targets}
        red_ours = red_name.lower() in wanted
        blue_ours = blue_name.lower() in wanted
        if not (red_ours or blue_ours):
            return None
    else:
        red_ours = red_team == team or any(red_name.lower().startswith(p) for p in prefixes)
        blue_ours = blue_team == team or any(blue_name.lower().startswith(p) for p in prefixes)
        if not (red_ours or blue_ours):
            return None

    if red_ours and blue_ours:
        our_side, self_play = "both", True
    elif red_ours:
        our_side, self_play = "red", False
    else:
        our_side, self_play = "blue", False

    result = row.get("result")
    our_result = None
    if not self_play and result in FINISHED_RESULTS:
        if result == "draw":
            our_result = "draw"
        elif our_side == "red":
            our_result = "win" if result == "red_win" else "loss"
        else:
            our_result = "win" if result == "blue_win" else "loss"

    return {"our_side": our_side, "self_play": self_play, "our_result": our_result}


def passes_filters(cls: dict, row: dict, args) -> bool:
    if args.exclude_self_play and cls["self_play"]:
        return False
    if args.only_losses and cls["our_result"] != "loss":
        return False
    if args.only_draws and cls["our_result"] != "draw":
        return False
    if args.match_id and row.get("id") not in set(args.match_id):
        return False
    return True


def iter_matches(client: Client, cfg: dict):
    skip = 0
    limit = int(cfg["page_size"])
    seen = set()
    pages = 0
    while pages < 500:
        rows = client.api("/matches/", {"skip": skip, "limit": limit})
        if not isinstance(rows, list):
            raise ApiError("对战列表返回格式异常")
        if not rows:
            return
        for row in rows:
            yield row
        if len(rows) < limit:
            return
        new_ids = [r.get("id") for r in rows if r.get("id") not in seen]
        if not new_ids:
            print("  ! 分页未前进（服务端忽略 skip？），停止翻页")
            return
        seen.update(r.get("id") for r in rows)
        skip += limit
        pages += 1


# ---------------------------------------------------------------- 本地状态

def check_replay(mdir: Path):
    p = mdir / "replay.acmi"
    if not p.exists():
        return False, None, 0
    try:
        data = p.read_bytes()
    except Exception:
        return False, None, 0
    ok, _kind, _info = detect_acmi(data)
    if not ok:
        return False, None, 0
    return True, sha256_bytes(data), len(data)


def logs_meta_ok(root: Path, logs_meta: dict | None) -> bool:
    if not logs_meta:
        return False
    if logs_meta.get("status") not in ("ok", "empty"):
        return False
    d = logs_meta.get("dir")
    if not d:
        return False
    base = root / d
    files = logs_meta.get("files") or {}
    for name, info in files.items():
        p = base / name
        if not p.exists() or p.stat().st_size != (info or {}).get("size"):
            return False
    return True if logs_meta.get("status") == "empty" or files else bool(files)


def materialize_log(d: Path, name: str, content):
    """按实际内容保存日志，返回 (路径, 类型, 警告或 None)。"""
    if isinstance(content, (dict, list)):
        p = d / (name if name.lower().endswith(".json") else name + ".json")
        write_json_atomic(p, content)
        return p, "json", None
    text = str(content)
    if looks_like_login_html(text):
        return None, "html-login-shell", "内容为登录页 HTML，已丢弃"
    suffix = Path(name).suffix.lower()
    if suffix in (".json",):
        try:
            obj = json.loads(text)
            write_json_atomic(d / name, obj)
            return d / name, "json", None
        except Exception:
            pass
    if not suffix:
        name = name + ".log"
    p = d / name
    p.write_text(text, encoding="utf-8")
    if suffix in (".html", ".htm"):
        return p, "html", None
    if suffix in (".zip",):
        return p, "zip", None
    return p, "text", None


def fetch_and_save_logs(client: Client, root: Path, row: dict) -> dict:
    eid = row.get("evaluation_id")
    if not eid:
        return {"status": "missing", "reason": "平台记录未关联评估任务"}
    try:
        data = client.api(f"/evaluation/{eid}/k8s-debug")
    except AuthExpired:
        raise
    except ApiError as e:
        return {"evaluation_id": eid, "status": "unavailable",
                "reason": f"日志接口不可用：{e}"}
    if not isinstance(data, dict):
        return {"evaluation_id": eid, "status": "error", "reason": "日志接口返回格式异常"}

    d = root / "shared_logs" / f"eval_{eid}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        write_json_atomic(d / "evaluation.json", data)
    except Exception as e:
        return {"evaluation_id": eid, "status": "error", "reason": f"保存评估信息失败：{e}"}

    logs = data.get("logs")
    source = "logs"
    if not isinstance(logs, dict) or not logs:
        alt = data.get("pod_logs")
        if isinstance(alt, dict) and alt:
            logs, source = alt, "pod_logs"
        else:
            logs, source = None, None
    rel_dir = str(d.relative_to(root)).replace("\\", "/")
    if not logs:
        return {"evaluation_id": eid, "status": "empty",
                "reason": "评估任务没有日志文件", "dir": rel_dir,
                "files": {}}

    files, warnings = {}, []
    for name, content in logs.items():
        safe = sanitize_filename(str(name))
        if not Path(safe).suffix:
            safe += ".log"
        path, kind, warn = materialize_log(d, safe, content)
        if path is None:
            warnings.append(f"{name}: {warn}")
            continue
        files[path.name] = {
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
            "type": kind,
        }
    if not files:
        return {"evaluation_id": eid, "status": "bad_html",
                "reason": "日志内容无效（疑似登录页 HTML）", "dir": rel_dir,
                "warnings": warnings}
    res = {"evaluation_id": eid, "status": "ok", "source": source,
           "dir": rel_dir, "files": files}
    if warnings:
        res["warnings"] = warnings
    return res


# ---------------------------------------------------------------- 元数据与索引

def build_metadata(row: dict, cls: dict, cfg: dict, mdir: Path, root: Path,
                   replay_info: dict | None, logs_info: dict | None,
                   status: str, prev_meta: dict | None) -> dict:
    mid = row.get("id")
    red_before = row.get("red_elo_before")
    red_after = row.get("red_elo_after")
    blue_before = row.get("blue_elo_before")
    blue_after = row.get("blue_elo_after")

    def delta(a, b):
        try:
            return round(float(b) - float(a), 4)
        except Exception:
            return None

    prev_files = (prev_meta or {}).get("files") or {}
    files = {}
    replay_path = mdir / "replay.acmi"
    if replay_path.exists():
        prev_replay = prev_files.get("replay.acmi") or {}
        files["replay.acmi"] = {
            "sha256": prev_replay.get("sha256") or sha256_file(replay_path),
            "size": replay_path.stat().st_size,
            "downloaded_at": (replay_info or {}).get("downloaded_at")
            or prev_replay.get("downloaded_at") or now_iso(),
        }

    eid = row.get("evaluation_id")
    meta = {
        "match_id": mid,
        "match_time": row.get("created_at"),
        "players": {
            "red": {"id": row.get("red_player_id"), "name": row.get("red_player_name"),
                    "team": row.get("red_team_name")},
            "blue": {"id": row.get("blue_player_id"), "name": row.get("blue_player_name"),
                     "team": row.get("blue_team_name")},
        },
        "our_team": cfg["team_name"],
        "our_side": cls["our_side"],
        "self_play": cls["self_play"],
        "score": {"red": row.get("red_remaining"), "blue": row.get("blue_remaining")},
        "result_platform": row.get("result"),
        "outcome": row.get("outcome"),
        "our_result": cls["our_result"],
        "duration_s": row.get("duration"),
        "elo": {
            "red_before": red_before, "red_after": red_after,
            "blue_before": blue_before, "blue_after": blue_after,
            "red_delta": delta(red_before, red_after),
            "blue_delta": delta(blue_before, blue_after),
        },
        "logs": logs_info,
        "files": files,
        "status": status,
        "source": {
            "platform": cfg["base_url"],
            "match_list_api": "/api/matches/",
            "replay_api": f"/api/matches/{mid}/replay?format=acmi",
            "evaluation_debug_api": f"/api/evaluation/{eid}/k8s-debug" if eid else None,
        },
        "platform_row": row,
        "retrieved_at": now_iso(),
        "tool": "platform_sync 1.0",
    }
    return meta


def rebuild_index(root: Path, cfg: dict) -> list[dict]:
    items = []
    for mdir in sorted(root.glob("match_*")):
        meta = read_json(mdir / "metadata.json")
        if not isinstance(meta, dict):
            continue
        players = meta.get("players") or {}
        red = players.get("red") or {}
        blue = players.get("blue") or {}
        elo = meta.get("elo") or {}
        files = meta.get("files") or {}
        items.append({
            "match_id": meta.get("match_id"),
            "match_time": meta.get("match_time"),
            "red_team": red.get("team"), "red_player": red.get("name"),
            "blue_team": blue.get("team"), "blue_player": blue.get("name"),
            "our_side": meta.get("our_side"),
            "self_play": meta.get("self_play"),
            "platform_result": meta.get("result_platform"),
            "outcome": meta.get("outcome"),
            "our_result": meta.get("our_result"),
            "duration_s": meta.get("duration_s"),
            "red_elo_delta": elo.get("red_delta"),
            "blue_elo_delta": elo.get("blue_delta"),
            "replay": "replay.acmi" in files,
            "logs_status": (meta.get("logs") or {}).get("status"),
            "status": meta.get("status"),
            "dir": mdir.name,
        })
    items.sort(key=lambda x: (x.get("match_id") or 0))
    index = {
        "generated_at": now_iso(),
        "team_name": cfg["team_name"],
        "count": len(items),
        "items": items,
    }
    write_json_atomic(root / "index.json", index)

    csv_path = root / "index.csv"
    tmp = csv_path.with_name(csv_path.name + ".part")
    cols = ["match_id", "match_time", "red_team", "red_player", "blue_team",
            "blue_player", "our_side", "self_play", "platform_result", "outcome",
            "our_result", "duration_s", "red_elo_delta", "blue_elo_delta",
            "replay", "logs_status", "status", "dir"]
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for item in items:
            w.writerow(item)
    os.replace(tmp, csv_path)
    return items


def status_label(row: dict, cls: dict, root: Path) -> tuple[str, bool]:
    """用于 list 输出：返回 (状态文本, 是否算作待下载)。"""
    result = row.get("result")
    if result not in FINISHED_RESULTS:
        return "未结束", False
    mdir = root / f"match_{row.get('id')}"
    ok, _sha, _size = check_replay(mdir)
    meta = read_json(mdir / "metadata.json")
    if ok:
        return "已有", False
    if meta and meta.get("status") == "failed":
        return "上次失败", True
    if not row.get("replay_path"):
        return "无回放", False
    return "新", True


# ---------------------------------------------------------------- 命令实现

def cmd_login(cfg: dict, args) -> int:
    client = Client(cfg, headless=False)
    client.start()
    try:
        page = client.page()
        page.goto(client.base + "/login", wait_until="domcontentloaded",
                  timeout=int(cfg["timeout_ms"]))
        print("=" * 60)
        print("已打开登录窗口。请在浏览器中输入账号密码完成登录。")
        print("登录成功后窗口会自动关闭，最多等待 10 分钟。")
        print("=" * 60)
        deadline = time.time() + 600
        while time.time() < deadline:
            try:
                token = page.evaluate("() => localStorage.getItem('bvr_token') || ''")
            except Exception:
                print("浏览器窗口已关闭，登录未完成。请重新运行 login。")
                return 3
            if token:
                client.token = token
                try:
                    me = client.api("/auth/me")
                    print(f"登录成功：{me.get('username', '?')}（角色 {me.get('role', '?')}）")
                    print("登录状态已保存在 browser_profile/，之后可直接运行 sync。")
                    return 0
                except AuthExpired:
                    print("检测到过期 token，继续等待新登录…")
                except Exception as e:
                    print(f"登录校验失败：{e}")
            time.sleep(2)
        print("等待超时（10 分钟），未检测到登录。请重新运行 login。")
        return 3
    finally:
        client.close()


def cmd_recon(client: Client, cfg: dict, args) -> int:
    me = ensure_auth(client)
    print(f"当前登录：{me.get('username', '?')}（角色 {me.get('role', '?')}）")
    out = SCRIPT_DIR / "state" / "recon"
    out.mkdir(parents=True, exist_ok=True)

    def dump(name: str, obj):
        path = out / f"{name}.json"
        write_json_atomic(path, obj)
        print(f"  已保存 {path.relative_to(SCRIPT_DIR)}")

    print("[1/6] /auth/me")
    dump("auth_me", me)

    print("[2/6] /teams/mine")
    try:
        team = client.api("/teams/mine")
        dump("teams_mine", team)
        tinfo = team.get("team") if isinstance(team, dict) else None
        name = (tinfo or {}).get("name") if isinstance(tinfo, dict) else None
        print(f"  我的队伍：{name}")
        if name and name != cfg["team_name"]:
            print(f"  ! 配置的 team_name={cfg['team_name']!r} 与平台队伍 {name!r} 不一致，请检查 config.json")
    except ApiError as e:
        print(f"  不可用：{e}")

    print("[3/6] /players/ 首页")
    try:
        players = client.api("/players/", {"skip": 0, "limit": 100})
        dump("players_page1", players)
        if isinstance(players, list) and players:
            print(f"  字段：{sorted(players[0].keys())}")
            teams = {}
            for p in players:
                t = p.get("team_name") or p.get("team") or "?"
                teams[t] = teams.get(t, 0) + 1
            print(f"  队伍分布（首页）：{teams}")
    except ApiError as e:
        print(f"  不可用：{e}")

    print("[4/6] /matches/ 首页")
    matches = []
    try:
        matches = client.api("/matches/", {"skip": 0, "limit": 5})
        dump("matches_page1", matches)
        if isinstance(matches, list) and matches:
            print(f"  字段：{sorted(matches[0].keys())}")
    except ApiError as e:
        print(f"  不可用：{e}")

    print("[5/6] 样例回放与日志")
    sample = next((m for m in matches if m.get("replay_path")), None)
    if sample:
        mid = sample.get("id")
        try:
            data, ctype, headers = client.api(
                f"/matches/{mid}/replay", {"format": "acmi"}, raw=True)
            (out / f"sample_match_{mid}.bin").write_bytes(data)
            ok, kind, info = detect_acmi(data)
            print(f"  match {mid} 回放：{len(data)} 字节，type={ctype}，"
                  f"content-disposition={headers.get('content-disposition')}")
            print(f"  校验：{'通过' if ok else '失败'} [{kind}] {info}")
        except (AuthExpired, ApiError) as e:
            print(f"  回放下载测试失败：{e}")
        eid = sample.get("evaluation_id")
        if eid:
            try:
                dbg = client.api(f"/evaluation/{eid}/k8s-debug")
                dump("evaluation_debug_sample", dbg)
                if isinstance(dbg, dict):
                    print(f"  评估 {eid} 字段：{sorted(dbg.keys())}")
                    logs = dbg.get("logs")
                    if isinstance(logs, dict):
                        print(f"  日志文件：{list(logs.keys())}")
            except ApiError as e:
                print(f"  评估日志接口不可用：{e}")
    else:
        print("  没有可用于测试回放的对局")

    print("[6/6] /evaluation/ 首页")
    try:
        ev = client.api("/evaluation/", {"limit": 5})
        dump("evaluation_page1", ev)
        if isinstance(ev, list) and ev:
            print(f"  字段：{sorted(ev[0].keys())}")
    except ApiError as e:
        print(f"  不可用：{e}")
    print(f"探测完成，原始数据在 {out}")
    return 0


def cmd_sync(client: Client, cfg: dict, args) -> int:
    me = ensure_auth(client)
    root = resolve_path(cfg["download_root"])
    root.mkdir(parents=True, exist_ok=True)
    targets = [t.strip() for t in (args.player or []) if t.strip()]

    print(f"当前登录：{me.get('username', '?')}（角色 {me.get('role', '?')}）")
    print(f"下载根目录：{root}")
    print(f"筛选：队伍={cfg['team_name']!r}；角色前缀={cfg.get('player_name_prefixes')}；"
          f"Player={targets or '（默认按队伍）'}")
    if args.list_only:
        print("模式：仅列出，不下载")

    selected = []
    skipped_unmatched = 0
    for row in iter_matches(client, cfg):
        cls = classify_row(row, cfg, targets)
        if not cls:
            skipped_unmatched += 1
            continue
        if not passes_filters(cls, row, args):
            continue
        selected.append((row, cls))

    if args.match_id:
        found = {r.get("id") for r, _ in selected}
        missing = [i for i in args.match_id if i not in found]
        if missing:
            print(f"! 指定对局未在列表中匹配到：{missing}（可能不属于筛选范围或已删除）")

    print(f"平台总对局：{len(selected) + skipped_unmatched} 场（本页统计）；"
          f"匹配筛选：{len(selected)} 场")

    if args.list_only:
        header = f"{'ID':>6}  {'时间':<20} {'红方':<22} {'蓝方':<22} {'结果':<8} {'幅度':<6} {'我方':<6} {'分类':<6} {'状态'}"
        print(header)
        print("-" * len(header))
        counts = Counter()
        pending = 0
        for row, cls in selected:
            st, need = status_label(row, cls, root)
            counts[st] += 1
            pending += 1 if need else 0
            rt = {"red_win": "红方胜", "blue_win": "蓝方胜", "draw": "平局"}.get(
                row.get("result"), "未结束")
            oc = {"decisive": "完胜", "narrow": "小胜", "draw": "平局"}.get(
                row.get("outcome"), "-")
            ours = {"red": "红方", "blue": "蓝方", "both": "双方"}[cls["our_side"]]
            kind = "自战" if cls["self_play"] else (cls["our_result"] or "-")
            red = f"{row.get('red_team_name') or ''} {row.get('red_player_name') or ''}".strip()
            blue = f"{row.get('blue_team_name') or ''} {row.get('blue_player_name') or ''}".strip()
            print(f"{row.get('id'):>6}  {str(row.get('created_at') or '-')[:19]:<20} "
                  f"{red[:22]:<22} {blue[:22]:<22} {rt:<8} {oc:<6} {ours:<6} {kind:<6} {st}")
        print("-" * len(header))
        print(f"合计：{len(selected)} 场；状态分布：{dict(counts)}")
        print(f"预计需要下载：{pending} 场（其余已存在或平台无回放）")
        return 0

    total = len(selected)
    to_process = selected[: args.limit] if args.limit else selected
    print(f"本次处理：{len(to_process)} 场" + ("（--limit）" if args.limit else ""))

    stats = Counter()
    downloaded_replays = 0
    eval_cache: dict[int, dict] = {}

    for idx, (row, cls) in enumerate(to_process, 1):
        mid = row.get("id")
        prefix = f"[{idx}/{len(to_process)}] match_{mid}"
        mdir = root / f"match_{mid}"
        prev = read_json(mdir / "metadata.json")
        replay_done, _sha, _size = check_replay(mdir)
        prev_logs = (prev or {}).get("logs")
        logs_done = bool(prev_logs and logs_meta_ok(root, prev_logs))
        result = row.get("result")
        if result not in FINISHED_RESULTS:
            print(f"{prefix} 跳过：对局未结束（result={result!r}）")
            stats["unfinished"] += 1
            continue

        need_replay = (not replay_done) and bool(row.get("replay_path"))
        # 日志状态为 unavailable(403)/empty/missing 时视为已处理，避免每次重复请求；
        # 加 --retry-logs 可强制重试。
        logs_settled = bool(prev_logs and prev_logs.get("status") in ("ok", "empty", "unavailable"))
        if getattr(args, "retry_logs", False):
            logs_settled = False
            logs_done = False
        need_logs = bool(row.get("evaluation_id")) and not logs_done and not logs_settled
        if getattr(args, "no_replay", False):
            # 只更新元数据/ELO：跳过回放与日志下载，但仍为新增对局写 metadata.json。
            need_replay = False
            need_logs = False
        if not need_replay and not need_logs and prev is not None:
            print(f"{prefix} 已存在，跳过")
            stats["skipped"] += 1
            continue

        mdir.mkdir(parents=True, exist_ok=True)
        replay_status = "exists" if replay_done else ("none" if not row.get("replay_path") else None)
        replay_info = None

        if need_replay:
            try:
                data, ctype, _headers = client.api(
                    f"/matches/{mid}/replay", {"format": "acmi"}, raw=True)
                ok, kind, info = detect_acmi(data)
                if not ok:
                    raise ApiError(f"回放校验失败：{info}")
                write_bytes_atomic(mdir / "replay.acmi", data)
                replay_status = "downloaded"
                downloaded_replays += 1
                replay_info = {"downloaded_at": now_iso()}
                print(f"{prefix} 回放已下载（{len(data) / 1024:.0f} KB，{kind}）")
            except AuthExpired:
                raise
            except ApiError as e:
                replay_status = "failed"
                append_error(root, mid, "replay", e)
                print(f"{prefix} 回放下载失败：{e}")

        if row.get("evaluation_id"):
            eid = row.get("evaluation_id")
            if need_logs:
                try:
                    if eid in eval_cache:
                        logs_info = eval_cache[eid]
                    else:
                        logs_info = fetch_and_save_logs(client, root, row)
                        eval_cache[eid] = logs_info
                except AuthExpired:
                    raise
                except ApiError as e:
                    logs_info = {"evaluation_id": eid, "status": "error",
                                 "reason": f"日志获取失败：{e}"}
                    append_error(root, mid, "logs", e)
                print(f"{prefix} 日志：{logs_info.get('status')}"
                      + (f"（{logs_info.get('reason')}）" if logs_info.get("reason") else ""))
            else:
                logs_info = prev_logs
        else:
            logs_info = {"status": "missing", "reason": "平台记录未关联评估任务"}

        if replay_status == "failed":
            status = "failed"
        elif replay_status == "none":
            status = "no_replay"
        elif logs_info and logs_info.get("status") in ("error", "unavailable", "bad_html"):
            status = "partial"
        else:
            status = "ok"

        meta = build_metadata(row, cls, cfg, mdir, root, replay_info, logs_info, status, prev)
        write_json_atomic(mdir / "metadata.json", meta)
        stats[status] += 1

    items = rebuild_index(root, cfg)
    print("-" * 60)
    print("本次结果：")
    for key, label in [("ok", "成功"), ("partial", "部分完成（缺日志）"),
                       ("no_replay", "平台无回放"), ("failed", "失败"),
                       ("skipped", "已存在跳过"), ("unfinished", "未结束")]:
        if stats.get(key):
            print(f"  {label}：{stats[key]}")
    print(f"  本次下载回放：{downloaded_replays} 个")
    print(f"索引已更新：{root / 'index.json'}（共 {len(items)} 场）")
    if (root / "download_errors.log").exists():
        print(f"错误记录：{root / 'download_errors.log'}")
    return 0


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="BVR ELO 平台对战资料同步（只读，不会修改平台数据）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p, filters=True):
        p.add_argument("--headed", action="store_true", help="显示浏览器窗口")
        p.add_argument("--proxy", default=None, help="覆盖代理，如 http://127.0.0.1:7897")
        p.add_argument("--download-root", default=None, help="覆盖下载根目录")
        p.add_argument("--team", default=None, help="覆盖队伍名称（默认第二组）")
        p.add_argument("--interval", type=float, default=None, help="请求间隔秒数（默认 1.0）")
        if filters:
            p.add_argument("--player", action="append", default=[],
                           help="按 Player 名称精确筛选（可多次指定）")
            p.add_argument("--only-losses", action="store_true", help="只处理我方败局")
            p.add_argument("--only-draws", action="store_true", help="只处理平局")
            p.add_argument("--match-id", type=int, action="append", default=[],
                           help="只处理指定对局 ID（可多次指定）")
            p.add_argument("--exclude-self-play", action="store_true",
                           help="排除双方都属于我队的自战")

    p_login = sub.add_parser("login", help="打开浏览器手动登录并保存会话")
    add_common(p_login, filters=False)

    p_recon = sub.add_parser("recon", help="探测接口字段并保存原始数据")
    add_common(p_recon, filters=False)

    p_list = sub.add_parser("list", help="列出匹配的对局（不下载）")
    add_common(p_list)

    p_sync = sub.add_parser("sync", help="增量下载匹配的对局")
    add_common(p_sync)
    p_sync.add_argument("--list-only", action="store_true", help="只列出，不下载")
    p_sync.add_argument("--no-replay", action="store_true", help="只更新元数据/ELO，不下载回放与日志")
    p_sync.add_argument("--limit", type=int, default=0, help="本次最多处理 N 场（0=全部）")
    p_sync.add_argument("--retry-logs", action="store_true",
                        help="重试此前不可用（如 403 无权限）的日志获取")

    return parser


def apply_overrides(cfg: dict, args) -> None:
    if getattr(args, "proxy", None):
        cfg["proxy"] = args.proxy
    if getattr(args, "download_root", None):
        cfg["download_root"] = args.download_root
    if getattr(args, "team", None):
        cfg["team_name"] = args.team
    if getattr(args, "interval", None) is not None:
        cfg["request_interval_s"] = args.interval


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cfg = load_config()
    apply_overrides(cfg, args)

    if args.cmd == "login":
        return cmd_login(cfg, args)

    client = Client(cfg, headless=not getattr(args, "headed", False))
    try:
        client.start()
        if args.cmd == "recon":
            return cmd_recon(client, cfg, args)
        if args.cmd == "list":
            args.list_only = True
            return cmd_sync(client, cfg, args)
        if args.cmd == "sync":
            return cmd_sync(client, cfg, args)
        parser.error("未知命令")
    except AuthExpired:
        print("=" * 60)
        print("登录已过期或未登录。请在项目根目录运行：")
        print(r"  .\scripts\platform_sync\run.ps1 login")
        print("用管理员发放的账号完成登录后，再重新执行同步。")
        print("=" * 60)
        return 2
    except ApiError as e:
        print(f"错误：{e}")
        return 1
    except KeyboardInterrupt:
        print("已中断。可重新运行，已完成的文件不会重复下载。")
        return 130
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
