#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build manifest.json and metadata_evidence.json for handoff/cr77_review."""
from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent / "cr77_review"
sys.path.insert(0, str((Path(__file__).resolve().parent.parent / "scripts/platform_sync").resolve()))
from analyze_head_to_head import parse_acmi  # noqa: E402

SELECTION = [
    ("v7.1-Player", "v7.1-Player", "red", "2:0", "red_win", [5119]),
    ("v7.1-Player", "v7.1-Player", "blue", "1:2", "red_win", [5142]),
    ("第四次提交", "第四次提交", "red", "1:1", "draw", [4022]),
    ("第四次提交", "第四次提交", "blue", "0:1", "red_win", [3990]),
    ("第四次提交v2", "第四次提交v2", "red", "1:1", "draw", [4272]),
    ("第四次提交v2", "第四次提交v2", "blue", "2:0", "blue_win", [4245]),
    ("v7-Player", "v7-Player", "red", "2:2", "draw", [5196]),
    ("v7-Player", "v7-Player", "blue", "1:1", "draw", [5211]),
]
SELECTED_IDS = [mid for *_, ids in SELECTION for mid in ids]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def trajectory_fingerprint(path: Path):
    aircraft, missiles, end = parse_acmi(path)
    objects = []
    for callsign, air in sorted(aircraft.items()):
        seq = sorted(air["samples"], key=lambda x: x[0])
        objects.append(["A", callsign, air.get("color"), [
            [round(t, 3), round(pos[0], 7), round(pos[1], 7), round(pos[2], 2)]
            for t, pos, _fields in seq
        ]])
    for _oid, missile in sorted(missiles.items()):
        seq = sorted(missile["samples"], key=lambda x: x[0])
        objects.append(["M", missile.get("launcher"), missile.get("target"), missile.get("color"), [
            [round(t, 3), round(pos[0], 7), round(pos[1], 7), round(pos[2], 2)]
            for t, pos, _fields in seq
        ]])
    canonical = json.dumps(objects, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(canonical).hexdigest(), len(aircraft), len(missiles), end


def main() -> int:
    assert len(SELECTED_IDS) == 8 and len(set(SELECTED_IDS)) == 8
    matches = []
    trajectory_groups = defaultdict(list)
    exact_groups = defaultdict(list)

    for mid in SELECTED_IDS:
        match_dir = BASE / f"match_{mid}"
        meta_path = match_dir / "metadata.json"
        replay_path = match_dir / "replay.acmi"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        side = meta["our_side"]
        other = "blue" if side == "red" else "red"
        red, blue = meta["players"]["red"], meta["players"]["blue"]
        score = meta["score"]
        cr_score = (score[side], score[other])
        condition = next(c for c in SELECTION if mid in c[5])
        opponent, alias, cond_side, cond_score, cond_result, _ids = condition
        assert side == cond_side, (mid, side, cond_side)
        assert cr_score == tuple(map(int, cond_score.split(":"))), (mid, cr_score, cond_score)
        # verify our_result against platform result
        if meta["result_platform"] == "draw":
            assert meta["our_result"] == "draw"
        elif side == "red":
            assert meta["our_result"] == ("win" if meta["result_platform"] == "red_win" else "loss")
        else:
            assert meta["our_result"] == ("win" if meta["result_platform"] == "blue_win" else "loss")

        traj_hash, aircraft_n, missile_n, end_s = trajectory_fingerprint(replay_path)
        trajectory_groups[traj_hash].append(mid)
        exact_groups[sha(replay_path)].append(mid)

        eval_id = meta["logs"]["evaluation_id"]
        logs_status = meta["logs"].get("status")
        eval_path = BASE / meta["logs"].get("dir", "") / "evaluation.json" if meta["logs"].get("dir") else None
        eval_data = None
        if eval_path is not None and eval_path.exists():
            eval_data = json.loads(eval_path.read_text(encoding="utf-8"))

        evidence = {
            "match_id": mid,
            "evaluation_id": eval_id,
            "players": {
                "red": {**red, "version": red["name"], "version_source": "player_name",
                        "separate_version_field": False},
                "blue": {**blue, "version": blue["name"], "version_source": "player_name",
                         "separate_version_field": False},
            },
            "cr77_side": side,
            "score": {"red": score["red"], "blue": score["blue"],
                      "cr77": cr_score[0], "opponent": cr_score[1]},
            "result": {"platform": meta["result_platform"], "cr77": meta["our_result"],
                       "outcome": meta["outcome"]},
            "time": meta["match_time"],
            "time_note": "平台 API match_time 原样保存；API 未标注时区",
            "duration_s": meta["duration_s"],
            "elo": meta["elo"],
            "runtime_logs": {
                "status": logs_status,
                "reason": meta["logs"].get("reason") or "unknown",
                "pod_logs": eval_data.get("pod_logs", {}) if isinstance(eval_data, dict) else None,
                "k8s_status": eval_data.get("k8s_status") if isinstance(eval_data, dict) else None,
            },
            "missing_fields": [
                "players.red.version / players.blue.version（平台无独立版本字段，版本以 Player 名称表示）",
                "runtime_logs（日志接口 HTTP 403，player 角色无权限；未绕过）",
            ],
            "source_metadata_sha256": sha(meta_path),
        }
        evidence_path = match_dir / "metadata_evidence.json"
        evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

        files = {
            "replay": {"path": f"match_{mid}/replay.acmi", "bytes": replay_path.stat().st_size,
                       "sha256": sha(replay_path)},
            "metadata": {"path": f"match_{mid}/metadata.json", "bytes": meta_path.stat().st_size,
                         "sha256": sha(meta_path)},
            "metadata_evidence": {"path": f"match_{mid}/metadata_evidence.json",
                                  "bytes": evidence_path.stat().st_size, "sha256": sha(evidence_path)},
        }
        if eval_path is not None and eval_path.exists():
            files["evaluation_status"] = {
                "path": meta["logs"]["dir"] + "/evaluation.json",
                "bytes": eval_path.stat().st_size, "sha256": sha(eval_path),
            }

        matches.append({
            "match_id": mid,
            "evaluation_id": eval_id,
            "condition": {"opponent": opponent, "opponent_alias": alias, "side": side,
                          "score_cr77_opponent": cond_score, "platform_result": cond_result},
            "created_at": meta["match_time"],
            "duration_s": meta["duration_s"],
            "side": side,
            "players": evidence["players"],
            "score": evidence["score"],
            "result": evidence["result"],
            "elo": meta["elo"],
            "files": files,
            "runtime_logs": evidence["runtime_logs"],
            "download_status": {
                "replay": "ok",
                "metadata": "ok",
                "evaluation_status": "ok" if eval_path is not None and eval_path.exists() else "missing",
                "runtime_logs": "unavailable" if logs_status == "unavailable" else logs_status,
            },
            "trajectory": {"sha256": traj_hash, "aircraft": aircraft_n,
                           "missiles": missile_n, "end_s": end_s},
            "duplicates": {"same_replay_as": [], "same_trajectory_as": []},
        })

    by_id = {m["match_id"]: m for m in matches}
    exact_dups = [v for v in exact_groups.values() if len(v) > 1]
    traj_dups = [v for v in trajectory_groups.values() if len(v) > 1]
    for group in exact_dups:
        for mid in group:
            by_id[mid]["duplicates"]["same_replay_as"] = [x for x in group if x != mid]
    for group in traj_dups:
        for mid in group:
            by_id[mid]["duplicates"]["same_trajectory_as"] = [x for x in group if x != mid]

    selection = []
    for opponent, alias, side, score_text, result, ids in SELECTION:
        selection.append({
            "opponent": opponent, "opponent_alias": alias, "side": side,
            "score_cr77_opponent": score_text, "platform_result": result,
            "required_count": 1, "found_count": len(ids), "selected_match_ids": ids,
            "insufficient": len(ids) < 1,
            "note": "该对手该阵营的最近一场；红蓝身份与 Player ID 已核对",
        })

    manifest = {
        "task": "CR7.7 平台对局证据交接（只读下载）",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "platform": "https://race.we-taos.com",
            "access": "只读 API：/api/matches/、/api/matches/{id}/replay?format=acmi、/api/evaluation/{id}/k8s-debug",
            "cr77_player": "CR7.7",
            "cr77_source_note": "平台侧无源码指纹字段；CR7.7 Player ID = 91",
            "selection_rule": "每个对手红蓝各一场（该对手该阵营最近一场）；不使用其他版本补足",
            "query_time": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
        "download_summary": {
            "requested": 8,
            "downloaded_replays": len(matches),
            "downloaded_metadata": len(matches),
            "evaluation_status_files": sum(1 for m in matches if "evaluation_status" in m["files"]),
            "runtime_logs_available": 0,
            "runtime_logs_unavailable_403": sum(1 for m in matches
                                                 if m["runtime_logs"]["status"] == "unavailable"),
            "status": "complete_with_unavailable_runtime_logs",
        },
        "selection": selection,
        "matches": sorted(matches, key=lambda m: (m["condition"]["opponent"],
                                                  m["condition"]["side"], m["created_at"])),
        "duplicate_analysis": {
            "exact_replay_groups": [{"sha256": h, "match_ids": v} for h, v in exact_groups.items() if len(v) > 1],
            "parsed_trajectory_groups": [{"sha256": h, "match_ids": v} for h, v in trajectory_groups.items() if len(v) > 1],
            "effective_independent_trajectories": len(trajectory_groups),
            "record_count": len(matches),
            "warning": "8 条记录对应 {} 条不同的解析轨迹；重复记录保留但不能当作独立样本。".format(len(trajectory_groups)),
        },
        "missing_fields": [
            {"field": "players.red.version / players.blue.version", "status": "missing",
             "note": "平台 API 只有 Player 名称/ID/队伍，无独立版本字段；名称即版本标识。"},
            {"field": "runtime_logs", "status": "unavailable",
             "note": "日志接口 HTTP 403（player 角色无权限）；未尝试绕过权限。"},
        ],
        "security": {
            "credentials_included": False,
            "browser_session_included": False,
            "raw_replays_included": True,
            "writes_to_D_drive": False,
            "platform_matches_created": False,
            "strategy_modified": False,
        },
        "auxiliary_files": {},
        "notes": [
            "metadata.json 为平台原始文件，未修改；派生字段写入 metadata_evidence.json。",
            "日志接口返回 HTTP 403，未保存任何日志文件；如需日志请用管理员角色账号重试。",
            "重复轨迹按 ACMI 解析后的飞机/导弹位置序列（时间+经度+纬度+高度，7 位小数）哈希判定。",
            "未将重复记录删除；每场原始记录均保留，重复关系在 manifest 中标记。",
        ],
    }
    for name in ("index.json", "index.csv"):
        path = BASE / name
        if path.exists():
            manifest["auxiliary_files"][name] = {"bytes": path.stat().st_size, "sha256": sha(path)}
    (BASE / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    readme = """# CR7.7 平台对局证据（cr77_review）

只读下载，未创建平台对局、未修改策略、未写入 D 盘、未携带账号凭据或浏览器会话。

## 样本（每个对手红蓝各一场）

| 对手 | 阵营 | 比分（CR7.7/对手） | match ID |
|---|---|---|---|
| v7.1-Player | 红 | 2:0 胜 | 5119 |
| v7.1-Player | 蓝 | 1:2 负 | 5142 |
| 第四次提交 | 红 | 1:1 平 | 4022 |
| 第四次提交 | 蓝 | 0:1 负 | 3990 |
| 第四次提交v2 | 红 | 1:1 平 | 4272 |
| 第四次提交v2 | 蓝 | 2:0 胜 | 4245 |
| v7-Player | 红 | 2:2 平 | 5196 |
| v7-Player | 蓝 | 1:1 平 | 5211 |

8 场全部匹配到，无需用其他版本补足。

## 日志

8 个评估任务的日志接口均返回 HTTP 403（player 角色无权限），**没有任何日志文件可保留**。未绕过权限，已在 manifest 标记 `runtime_logs: unavailable`。如需日志，请用管理员角色账号重试。

## 文件

- `match_<id>/replay.acmi`：平台原始 ACMI。
- `match_<id>/metadata.json`：平台原始 metadata，未修改。
- `match_<id>/metadata_evidence.json`：派生的版本/比分/阵营/缺失字段说明。
- `manifest.json`：逐场结果、下载状态、文件 SHA256、重复组。
- `index.json` / `index.csv`：下载工具生成的辅助索引。

## 校验

```powershell
Get-FileHash .\\match_5119\\replay.acmi -Algorithm SHA256
```

所有 SHA256 以 `manifest.json` 为准。
"""
    (BASE / "README.md").write_text(readme, encoding="utf-8")

    print("wrote manifest.json and README.md")
    print("matches", len(matches), "exact_dup_groups", len(exact_dups),
          "traj_groups", len(trajectory_groups), "traj_dup_groups", len(traj_dups))
    for match in sorted(matches, key=lambda m: m["match_id"]):
        print(match["match_id"], match["condition"]["opponent"], match["condition"]["side"],
              match["score"]["cr77"], ":", match["score"]["opponent"], match["result"]["cr77"],
              "dup", match["duplicates"]["same_trajectory_as"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
