#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量聚合 ACMI 行为指标，按对手队伍对比。

用法:
  python analyze_batch.py                 # 全部本地对局
  python analyze_batch.py --limit 60      # 只分析最近 60 场
  python analyze_batch.py --team 第五组   # 只看对某队
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from analyze_head_to_head import analyze  # noqa: E402

ROOT = Path(r"D:\bvrprogram\platform_replays")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT))
    ap.add_argument("--limit", type=int, default=0, help="只分析最新 N 场（0=全部）")
    ap.add_argument("--team", default=None, help="只看某个对手队伍")
    ap.add_argument("--no-json", action="store_true")
    args = ap.parse_args()
    base = Path(args.dir)

    metas = []
    for d in base.glob("match_*"):
        try:
            m = json.load(open(d / "metadata.json", encoding="utf-8"))
        except Exception:
            continue
        if m.get("self_play"):
            continue
        if not (d / "replay.acmi").exists():
            continue
        metas.append((m, d))
    metas.sort(key=lambda x: x[0].get("match_time") or "")
    if args.limit:
        metas = metas[-args.limit:]

    groups = defaultdict(lambda: {
        "n": 0, "win": 0, "draw": 0, "loss": 0,
        "our_shots": 0, "our_hits": 0, "our_lost": 0,
        "enemy_shots": 0, "enemy_hits": 0, "enemy_lost": 0,
        "our_ranges": [], "enemy_ranges": [],
        "our_miss": [], "enemy_miss": [],
        "our_first": [], "enemy_first": [],
        "our_man": Counter(), "enemy_man": Counter(),
        "our_range_list": [], "enemy_range_list": [],
    })

    for i, (m, d) in enumerate(metas, 1):
        our = m.get("our_side")
        if our not in ("red", "blue"):
            continue
        enemy = "blue" if our == "red" else "red"
        opp = (m["players"][enemy] or {})
        team = opp.get("team") or "?"
        if args.team and team != args.team:
            continue
        try:
            r = analyze(d / "replay.acmi")
            so, se = r["summary"][our], r["summary"][enemy]
        except Exception as e:
            print(f"  跳过 {d.name}: {e}")
            continue
        g = groups[team]
        g["n"] += 1
        g[m.get("our_result") or "unknown"] = g.get(m.get("our_result") or "unknown", 0) + 1
        g["our_shots"] += so["shots"]
        g["our_hits"] += so["hits"]
        g["our_lost"] += len(so["lost"])
        g["enemy_shots"] += se["shots"]
        g["enemy_hits"] += se["hits"]
        g["enemy_lost"] += len(se["lost"])
        g["our_ranges"] += [x for x in so["launch_ranges_km"]]
        g["enemy_ranges"] += [x for x in se["launch_ranges_km"]]
        g["our_range_list"] += [x for x in so["launch_ranges_km"]]
        g["enemy_range_list"] += [x for x in se["launch_ranges_km"]]
        if so["min_miss_dist_m"] is not None:
            g["our_miss"].append(so["min_miss_dist_m"])
        if se["min_miss_dist_m"] is not None:
            g["enemy_miss"].append(se["min_miss_dist_m"])
        if so["first_shot_s"] is not None:
            g["our_first"].append(so["first_shot_s"])
        if se["first_shot_s"] is not None:
            g["enemy_first"].append(se["first_shot_s"])
        for k, v in so["maneuver_pct"].items():
            g["our_man"][k] += v
        for k, v in se["maneuver_pct"].items():
            g["enemy_man"][k] += v
        if i % 20 == 0:
            print(f"  ...已分析 {i}/{len(metas)}", file=sys.stderr)

    def avg(xs):
        return round(sum(xs) / len(xs), 1) if xs else None

    print("%-8s %4s %4s %4s %4s | %6s %6s %6s | %6s %6s | %7s %7s | %8s %8s" % (
        "对手", "N", "胜", "平", "负",
        "我弹/场", "我命中/场", "我损失/场",
        "敌弹/场", "敌命中/场",
        "我射程km", "敌射程km",
        "我首射s", "敌首射s"))
    print("-" * 118)
    for team, g in sorted(groups.items(), key=lambda kv: -kv[1]["n"]):
        n = g["n"]
        print("%-8s %4d %4d %4d %4d | %6.2f %6.2f %6.2f | %6.2f %6.2f | %7s %7s | %8s %8s" % (
            team, n, g.get("win", 0), g.get("draw", 0), g.get("loss", 0),
            g["our_shots"] / n, g["our_hits"] / n, g["our_lost"] / n,
            g["enemy_shots"] / n, g["enemy_hits"] / n,
            avg(g["our_ranges"]), avg(g["enemy_ranges"]),
            avg(g["our_first"]), avg(g["enemy_first"])))

    print("\n我方机动占比（按对手，仅列前 6）：")
    for team, g in sorted(groups.items(), key=lambda kv: -kv[1]["n"]):
        top = [f"{k}:{round(v / g['n'], 1)}%" for k, v in g["our_man"].most_common(6)]
        etop = [f"{k}:{round(v / g['n'], 1)}%" for k, v in g["enemy_man"].most_common(4)]
        print(f"  vs {team}: 我方 {top}")
        print(f"           敌方 {etop}")

    if not args.no_json:
        out = {}
        for team, g in groups.items():
            out[team] = {k: (v if not isinstance(v, Counter) else dict(v)) for k, v in g.items()}
        (base / "opponent_metrics.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已保存：{base / 'opponent_metrics.json'}")


if __name__ == "__main__":
    main()
