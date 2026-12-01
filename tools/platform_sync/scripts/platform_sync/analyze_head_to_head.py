#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解析平台 ACMI，输出空战行为指标（发射包线、命中、机动分布等）。

用法:
  python analyze_head_to_head.py match_337 match_359
  python analyze_head_to_head.py --dir D:\\bvrprogram\\platform_replays match_337
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
from pathlib import Path

ROOT = Path(r"D:\bvrprogram\platform_replays")


def dist(a, b):
    lon, lat, alt = a
    lon2, lat2, alt2 = b
    x = math.radians(lon2 - lon) * 6371000 * math.cos(math.radians((lat + lat2) / 2))
    y = math.radians(lat2 - lat) * 6371000
    return math.sqrt(x * x + y * y + (alt2 - alt) ** 2)


def parse_acmi(path: Path):
    aircraft, missiles = {}, {}
    t = 0.0
    end = 0.0
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            try:
                t = float(line[1:])
            except ValueError:
                pass
            end = max(end, t)
            continue
        if line.startswith("0,") or "," not in line:
            continue
        oid, rest = line.split(",", 1)
        if not oid.isdigit():
            continue
        fields = {}
        for part in rest.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                fields[k] = v
        if "T" not in fields:
            continue
        try:
            lon, lat, alt = map(float, fields["T"].split("|")[:3])
        except ValueError:
            continue
        xyz = (lon, lat, alt)
        typ = fields.get("Type", "")
        if "Aircraft" in typ:
            cs = fields.get("CallSign") or oid
            a = aircraft.setdefault(cs, {"callsign": cs, "color": None, "samples": [], "fields": {}})
            a["color"] = fields.get("Color", a["color"])
            a["fields"].update(fields)
            a["samples"].append((t, xyz, fields))
        elif "Missile" in typ:
            m = missiles.setdefault(oid, {"id": oid, "launcher": None, "target": None,
                                          "color": None, "samples": [], "fields": {}})
            m["launcher"] = fields.get("Launcher", m["launcher"])
            m["target"] = fields.get("Target", m["target"])
            m["color"] = fields.get("Color", m["color"])
            m["fields"].update(fields)
            m["samples"].append((t, xyz, fields))
    return aircraft, missiles, end


def sample_at(samples, t, max_gap=2.0):
    times = [s[0] for s in samples]
    i = bisect.bisect_left(times, t)
    cand = [j for j in (i - 1, i) if 0 <= j < len(samples)]
    best = None
    for j in cand:
        if abs(times[j] - t) <= max_gap:
            if best is None or abs(times[j] - t) < abs(times[best] - t):
                best = j
    return samples[best] if best is not None else None


def side_of(color):
    if not color:
        return "?"
    return "red" if color.lower().startswith("red") else "blue"


def analyze(path: Path):
    aircraft, missiles, end = parse_acmi(path)
    result = {"file": path.name, "end_s": end, "aircraft": {}, "shots": [], "deaths": {}}

    # --- 每架飞机
    for cs, a in aircraft.items():
        samples = a["samples"]
        speeds = [float(f.get("Speed", 0) or 0) for _, _, f in samples]
        alts = [x[2] for _, x, _ in samples]
        maneuvers = {}
        for _, _, f in samples:
            mt = f.get("ManeuverType", "?")
            maneuvers[mt] = maneuvers.get(mt, 0) + 1
        result["aircraft"][cs] = {
            "side": side_of(a["color"]),
            "first_s": samples[0][0],
            "last_s": samples[-1][0],
            "mean_speed": round(sum(speeds) / len(speeds), 1),
            "min_alt": round(min(alts), 0),
            "max_alt": round(max(alts), 0),
            "maneuver_frames": maneuvers,
        }

    # --- 死亡（轨迹提前结束）
    end_times = {cs: a["samples"][-1][0] for cs, a in aircraft.items()}
    for cs, last in end_times.items():
        if end - last > 2.0:
            result["deaths"][cs] = round(last, 1)

    # --- 导弹发射
    for oid, m in missiles.items():
        if not m["samples"]:
            continue
        t0, p0, f0 = m["samples"][0]
        launch_range = f0.get("MissileToTargetDistance")
        launcher = m["launcher"]
        la = aircraft.get(launcher)
        launch_alt = launch_speed = launch_mt = None
        if la:
            smp = sample_at(la["samples"], t0, 3)
            if smp:
                launch_alt = round(smp[1][2], 0)
                launch_speed = round(float(smp[2].get("Speed", 0) or 0), 1)
                launch_mt = smp[2].get("ManeuverType")
        t1, p1, _ = m["samples"][-1]
        target = m["target"]
        ta = aircraft.get(target)
        tgt_maneuver = tgt_alt = tgt_speed = None
        if ta:
            tsmp = sample_at(ta["samples"], t0, 3)
            if tsmp:
                tgt_maneuver = tsmp[2].get("ManeuverType")
                tgt_alt = round(tsmp[1][2], 0)
                tgt_speed = round(float(tsmp[2].get("Speed", 0) or 0), 1)
        min_dist = None
        if ta:
            for ts, tp, _ in m["samples"]:
                smp = sample_at(ta["samples"], ts, 2)
                if smp:
                    d = dist(tp, smp[1])
                    min_dist = d if min_dist is None else min(min_dist, d)
        result["shots"].append({
            "launcher": launcher,
            "side": side_of(m["color"]),
            "target": target,
            "launch_s": round(t0, 1),
            "flight_s": round(t1 - t0, 1),
            "launch_range_km": round(float(launch_range) / 1000, 1) if launch_range else None,
            "launch_alt_m": launch_alt,
            "launch_speed_mps": launch_speed,
            "launch_maneuver": launch_mt,
            "target_maneuver": tgt_maneuver,
            "target_alt_m": tgt_alt,
            "target_speed_mps": tgt_speed,
            "min_dist_m": round(min_dist) if min_dist is not None else None,
        })

    # --- 命中归属：飞机死亡前 5 秒内、由对方发射、且最小距离最小的导弹
    for cs, td in result["deaths"].items():
        side = result["aircraft"][cs]["side"]
        cands = [s for s in result["shots"] if s["target"] == cs and s["side"] != side
                 and s["min_dist_m"] is not None and s["launch_s"] + s["flight_s"] <= td + 5]
        if cands:
            best = min(cands, key=lambda s: s["min_dist_m"])
            best["hit"] = True
            result.setdefault("kills", []).append({"victim": cs, "by": best["launcher"],
                                                   "weapon": "missile", "time_s": td})

    # --- 汇总
    summary = {}
    for side in ("red", "blue"):
        sh = [s for s in result["shots"] if s["side"] == side]
        kills = [k for k in result.get("kills", []) if k["by"] in
                 [cs for cs, a in result["aircraft"].items() if a["side"] == side]]
        ms = [s["min_dist_m"] for s in sh if s["min_dist_m"] is not None]
        ranges = [s["launch_range_km"] for s in sh if s["launch_range_km"]]
        alive = [cs for cs, a in result["aircraft"].items() if a["side"] == side and cs not in result["deaths"]]
        man = {}
        for cs, a in result["aircraft"].items():
            if a["side"] == side:
                for k, v in a["maneuver_frames"].items():
                    man[k] = man.get(k, 0) + v
        total_m = sum(man.values()) or 1
        summary[side] = {
            "aircraft": [cs for cs, a in result["aircraft"].items() if a["side"] == side],
            "alive_at_end": alive,
            "lost": [cs for cs in result["deaths"] if result["aircraft"][cs]["side"] == side],
            "shots": len(sh),
            "shots_by_aircraft": {cs: sum(1 for s in sh if s["launcher"] == cs)
                                  for cs in result["aircraft"] if result["aircraft"][cs]["side"] == side},
            "first_shot_s": min((s["launch_s"] for s in sh), default=None),
            "mean_launch_range_km": round(sum(ranges) / len(ranges), 1) if ranges else None,
            "launch_ranges_km": ranges,
            "mean_miss_dist_m": round(sum(ms) / len(ms)) if ms else None,
            "min_miss_dist_m": min(ms) if ms else None,
            "hits": sum(1 for s in sh if s.get("hit")),
            "maneuver_pct": {k: round(100 * v / total_m, 1) for k, v in
                             sorted(man.items(), key=lambda kv: -kv[1])[:8]},
        }
    result["summary"] = summary
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("match_ids", nargs="+")
    ap.add_argument("--dir", default=str(ROOT))
    ap.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = ap.parse_args()
    base = Path(args.dir)
    out = {}
    for mid in args.match_ids:
        path = base / mid / "replay.acmi"
        if not path.exists():
            print(f"缺少 {path}")
            continue
        r = analyze(path)
        out[mid] = r
        print(f"\n===== {mid} (时长 {r['end_s']:.0f}s) =====")
        for side in ("red", "blue"):
            s = r["summary"][side]
            print(f"[{side}] 飞机 {s['aircraft']} 存活 {s['alive_at_end']} 损失 {s['lost']}")
            print(f"   发射 {s['shots']} 枚 命中 {s['hits']} | 首射 {s['first_shot_s']}s"
                  f" | 平均发射距离 {s['mean_launch_range_km']} km | 最近脱靶 {s['min_miss_dist_m']} m")
            print(f"   逐机发射: {s['shots_by_aircraft']}")
            print(f"   机动占比: {s['maneuver_pct']}")
        print("   发射明细:")
        for sh in sorted(r["shots"], key=lambda x: x["launch_s"]):
            print(f"     {sh['launch_s']:>6.1f}s {sh['launcher']:>7s}->{str(sh['target']):<7s} "
                  f"距离 {sh['launch_range_km']}km 高度 {sh['launch_alt_m']}m "
                  f"速度 {sh['launch_speed_mps']}m/s 机动 {sh['launch_maneuver']} "
                  f"飞行 {sh['flight_s']}s 最近 {sh['min_dist_m']}m"
                  + (" 命中" if sh.get("hit") else ""))
        if r.get("kills"):
            print("   击杀:", r["kills"])
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
