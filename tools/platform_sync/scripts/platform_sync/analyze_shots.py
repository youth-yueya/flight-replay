#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按发射条件聚合命中率（距离分桶、目标机动状态、强队/弱队对比）。

用法:
  python analyze_shots.py
  python analyze_shots.py --dir D:\\bvrprogram\\platform_replays
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from analyze_head_to_head import analyze  # noqa: E402

ROOT = Path(r"D:\bvrprogram\platform_replays")
STRONG_TEAMS = ("第五组", "第一组")
WEAK_TEAMS = ("第四组", "第七组")


def rate(shots):
    n = len(shots)
    h = sum(1 for s in shots if s.get("hit"))
    return n, h, (round(100 * h / n, 1) if n else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT))
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()
    base = Path(args.dir)

    items = []
    for d in base.glob("match_*"):
        try:
            m = json.load(open(d / "metadata.json", encoding="utf-8"))
        except Exception:
            continue
        if m.get("self_play") or not (d / "replay.acmi").exists():
            continue
        items.append((m, d))
    items.sort(key=lambda x: x[0].get("match_time") or "")
    print(f"分析对局：{len(items)} 场（不含自战）")

    our, enemy, rows = [], [], []
    for m, d in items:
        try:
            r = analyze(d / "replay.acmi")
        except Exception as e:
            print(f"  跳过 {d.name}: {e}")
            continue
        side = m.get("our_side")
        e_side = "blue" if side == "red" else "red"
        opp_team = (m["players"][e_side] or {}).get("team")
        for s in r["shots"]:
            if s["side"] == side:
                s["opp_team"] = opp_team
                our.append(s)
            elif s["side"] == e_side:
                s["opp_team"] = (m["players"][side] or {}).get("team")
                enemy.append(s)

    def print_bins():
        print("\n=== 发射距离分桶命中率 ===")
        print("%-10s | %-22s | %-22s" % ("距离 km", "我方 弹/命中/命中率", "敌方 弹/命中/命中率"))
        bins = [(0, 45, "<45"), (45, 48, "45-48"), (48, 51, "48-51"),
                (51, 54, "51-54"), (54, 57, "54-57"), (57, 60, "57-60"),
                (60, 999, ">=60")]
        out = []
        for lo, hi, label in bins:
            a = [s for s in our if s["launch_range_km"] is not None and lo <= s["launch_range_km"] < hi]
            b = [s for s in enemy if s["launch_range_km"] is not None and lo <= s["launch_range_km"] < hi]
            na, ha, ra = rate(a)
            nb, hb, rb = rate(b)
            print("%-10s | %4d / %3d / %5s%% | %4d / %3d / %5s%%" % (label, na, ha, ra, nb, hb, rb))
            out.append({"range": label, "our": [na, ha, ra], "enemy": [nb, hb, rb]})
        return out

    def print_states():
        states = ["DIRECT_APPROACH", "OFFSET_APPROACH", "FAST_APPROACH",
                  "EXTEND", "CRANK_SUPPORT", "BEAM_DEFEND", "ZONE_RESET",
                  "CLIMB_POSITION", "DESCEND_ACCELERATE", "AUTO"]
        out = []
        print("\n=== 发射时目标机动状态命中率 ===")
        print("%-22s | %-18s | %-18s" % ("目标状态", "我方 弹/命中/率", "敌方 弹/命中/率"))
        for man in states:
            a = [s for s in our if s.get("target_maneuver") == man]
            b = [s for s in enemy if s.get("target_maneuver") == man]
            if not a and not b:
                continue
            na, ha, ra = rate(a)
            nb, hb, rb = rate(b)
            print("%-22s | %4d / %3d / %5s%% | %4d / %3d / %5s%%" % (man, na, ha, ra, nb, hb, rb))
            out.append({"state": man, "our": [na, ha, ra], "enemy": [nb, hb, rb]})
        return out

    bins = print_bins()
    states = print_states()

    print("\n=== 强队 vs 弱队（我方发射） ===")
    groups = {
        "强队(第五/第一)": [s for s in our if s.get("opp_team") in STRONG_TEAMS],
        "弱队(第四/第七)": [s for s in our if s.get("opp_team") in WEAK_TEAMS],
        "其他": [s for s in our if s.get("opp_team") not in STRONG_TEAMS + WEAK_TEAMS],
    }
    summary = {}
    for name, ss in groups.items():
        ranges = [s["launch_range_km"] for s in ss if s["launch_range_km"] is not None]
        n, h, rt = rate(ss)
        print("  %-16s 弹 %3d 命中 %2d (%5s%%) 平均射程 %s km" % (
            name, n, h, rt, round(sum(ranges) / len(ranges), 1) if ranges else None))
        summary[name] = {"shots": n, "hits": h, "hit_rate": rt,
                         "mean_range_km": round(sum(ranges) / len(ranges), 1) if ranges else None}

    # 敌方在我方 CRANK/BEAM 状态下的命中
    vuln = [s for s in enemy if s.get("target_maneuver") in ("CRANK_SUPPORT", "BEAM_DEFEND")]
    nv, hv, rv = rate(vuln)
    print("\n敌方在我方 CRANK_SUPPORT/BEAM_DEFEND 时发射：%d 发，命中 %d（%s%%）" % (nv, hv, rv))

    overall = {"our": rate(our), "enemy": rate(enemy)}
    print("总发射：我方 %d 发 / 命中 %d（%s%%）；敌方 %d 发 / 命中 %d（%s%%）" % (
        overall["our"][0], overall["our"][1], overall["our"][2],
        overall["enemy"][0], overall["enemy"][1], overall["enemy"][2]))

    if args.json_out:
        Path(args.json_out).write_text(json.dumps({
            "bins": bins, "states": states, "teams": summary,
            "vulnerable": {"shots": nv, "hits": hv, "hit_rate": rv},
            "overall": overall,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已保存 {args.json_out}")


if __name__ == "__main__":
    main()
