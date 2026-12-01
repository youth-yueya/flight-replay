from math import isfinite
from typing import Any


MAX_SAMPLES = 100_000
MAX_TRACKS = 64

MANEUVER_LABELS = {
    "CLIMB_POSITION": "爬升占位",
    "FAST_APPROACH": "高速接敌",
    "OFFSET_APPROACH": "偏置接敌",
    "DIRECT_APPROACH": "直接接敌",
    "CRANK_SUPPORT": "Crank 支援",
    "BEAM_DEFEND": "Beam 防御",
    "EXTEND": "延伸脱离",
    "DESCEND_ACCELERATE": "加速下降",
    "ZONE_RESET": "区域重置",
}


class ReplayFormatError(ValueError):
    pass


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except ValueError:
        return None
    return result if isfinite(result) else None


def _entity_kind(type_name: str) -> str:
    kinds = set(type_name.lower().split("+"))
    if "missile" in kinds or "weapon" in kinds:
        return "missile"
    if kinds & {"aircraft", "air", "fixedwing", "rotorcraft"}:
        return "aircraft"
    if kinds & {"navaid", "waypoint", "bullseye"}:
        return "reference"
    return "other"


def _frame(time: float, values: dict[str, str]) -> dict[str, Any] | None:
    position = values.get("T")
    if position is None:
        return None
    parts = position.split("|")
    if len(parts) not in (3, 6):
        raise ValueError("T 字段需要经度、纬度、高度，以及可选的滚转、俯仰、航向。")
    coordinates = [_number(part) for part in parts]
    if any(value is None for value in coordinates):
        raise ValueError("T 字段包含无效数值。")
    lon, lat, altitude = coordinates[:3]
    if abs(lon) > 180 or abs(lat) > 90:
        raise ValueError("经纬度超出有效范围。")
    missile_count = _number(values.get("MissileCount"))
    return {
        "time": round(time, 3),
        "lon": lon,
        "lat": lat,
        "altitude": altitude,
        "roll": coordinates[3] if len(parts) == 6 else None,
        "pitch": coordinates[4] if len(parts) == 6 else None,
        "heading": coordinates[5] % 360 if len(parts) == 6 else None,
        "speed": _number(values.get("Speed")),
        "missileCount": round(missile_count) if missile_count is not None else None,
        "maneuverType": values.get("ManeuverType"),
        "maneuverPhase": values.get("ManeuverPhase"),
        "target": values.get("Target"),
        "launcher": values.get("Launcher"),
        "launchType": values.get("LaunchType"),
        "missileDistance": _number(values.get("MissileToTargetDistance")),
        "timeSinceCreation": _number(values.get("TimeSinceCreation")),
    }


def _event(time: float, kind: str, track_id: str | None, title: str, detail: str) -> dict[str, Any]:
    return {"time": round(time, 3), "kind": kind, "trackId": track_id, "title": title, "detail": detail}


def parse_replay(raw: bytes) -> dict[str, Any]:
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as error:
        raise ReplayFormatError("请使用 UTF-8 编码的 Tacview 文本 ACMI 文件。") from error

    if len(lines) < 2 or lines[0].strip() != "FileType=text/acmi/tacview":
        raise ReplayFormatError("文件头无效。请选择 Tacview 文本 ACMI 文件。")
    if not lines[1].strip().startswith("FileVersion=2."):
        raise ReplayFormatError("当前支持 Tacview 文本 ACMI 2.x。")

    tracks: dict[str, dict[str, Any]] = {}
    metadata: dict[str, str] = {}
    explicit_events: list[dict[str, Any]] = []
    time: float | None = None
    removed_at: dict[str, float] = {}
    sample_count = 0

    for number, original in enumerate(lines[2:], start=3):
        line = original.strip()
        if not line or line.startswith("//"):
            continue
        try:
            if line.startswith("#"):
                next_time = float(line[1:])
                if not isfinite(next_time) or next_time < 0 or (time is not None and next_time < time):
                    raise ValueError("时间必须是非负且递增的秒数。")
                time = next_time
                continue
            if line.startswith("0,"):
                item = line[2:]
                if "=" in item:
                    key, value = item.split("=", 1)
                    if key == "Event":
                        explicit_events.append({
                            "time": time or 0.0,
                            "kind": "event",
                            "trackId": None,
                            "title": "ACMI 事件",
                            "detail": value[:200],
                        })
                    else:
                        metadata[key] = value[:300]
                continue
            if line.startswith("-"):
                if time is not None:
                    removed_at[line[1:]] = time
                continue

            identifier, raw_fields = line.split(",", 1)
            if not identifier or time is None:
                raise ValueError("对象记录缺少有效时间或编号。")
            fields = {}
            for field in raw_fields.split(","):
                if "=" in field:
                    key, value = field.split("=", 1)
                    fields[key] = value
            if identifier not in tracks:
                if len(tracks) >= MAX_TRACKS:
                    raise ValueError(f"每份记录最多包含 {MAX_TRACKS} 个对象。")
                type_name = fields.get("Type", "")
                tracks[identifier] = {
                    "id": identifier,
                    "name": fields.get("CallSign") or fields.get("Name") or identifier,
                    "platform": fields.get("Name", ""),
                    "typeName": type_name,
                    "kind": _entity_kind(type_name),
                    "coalition": fields.get("Coalition"),
                    "color": fields.get("Color"),
                    "launcher": fields.get("Launcher"),
                    "target": fields.get("Target"),
                    "launchType": fields.get("LaunchType"),
                    "points": [],
                }
            track = tracks[identifier]
            for key, name in (
                ("Name", "platform"),
                ("Type", "typeName"),
                ("Coalition", "coalition"),
                ("Color", "color"),
                ("Launcher", "launcher"),
                ("Target", "target"),
                ("LaunchType", "launchType"),
            ):
                if key in fields:
                    track[name] = fields[key]
            if "CallSign" in fields:
                track["name"] = fields["CallSign"][:80]
            elif fields.get("Name") and not track["name"]:
                track["name"] = fields["Name"][:80]
            if "Type" in fields:
                track["kind"] = _entity_kind(fields["Type"])
            frame = _frame(time, fields)
            if frame is None:
                continue
            points = track["points"]
            if points and points[-1]["time"] == frame["time"]:
                points[-1] = frame
            else:
                points.append(frame)
                sample_count += 1
            if sample_count > MAX_SAMPLES:
                raise ValueError(f"每份记录最多包含 {MAX_SAMPLES:,} 个采样点。")
        except (ValueError, OverflowError) as error:
            raise ReplayFormatError(f"第 {number} 行：{error}") from error

    populated = [track for track in tracks.values() if track["points"]]
    if not populated:
        raise ReplayFormatError("记录中没有带坐标的对象轨迹。")

    origin = min(track["points"][0]["time"] for track in populated)
    for track in populated:
        for point in track["points"]:
            point["time"] = round(point["time"] - origin, 3)
        if track["id"] in removed_at:
            track["removedAt"] = round(removed_at[track["id"]] - origin, 3)
        track["startTime"] = track["points"][0]["time"]
        track["endTime"] = track["points"][-1]["time"]

    duration = max(track["endTime"] for track in populated)
    aircraft = [track for track in populated if track["kind"] == "aircraft"]
    missiles = [track for track in populated if track["kind"] == "missile"]
    events = [
        _event(
            min(duration, max(0.0, item["time"] - origin)),
            item["kind"],
            item["trackId"],
            item["title"],
            item["detail"],
        )
        for item in explicit_events
    ]

    for track in missiles:
        first = track["points"][0]
        launcher = track.get("launcher") or "未知发射机"
        target = track.get("target") or "未知目标"
        events.append(_event(
            first["time"],
            "launch",
            track["id"],
            "导弹发射",
            f"{launcher} → {target} · {track.get('platform') or track['name']}",
        ))
        last = track["points"][-1]
        if last["time"] < duration:
            distance = last.get("missileDistance")
            tail = f"目标距离 {distance:,.0f} m" if distance is not None else "未记录末段距离"
            events.append(_event(last["time"], "missile_end", track["id"], "导弹航迹结束", f"{target} · {tail}"))

    for track in aircraft:
        previous = None
        for point in track["points"]:
            maneuver = point.get("maneuverType")
            if maneuver and maneuver != previous and maneuver != "NONE":
                label = MANEUVER_LABELS.get(maneuver, maneuver.replace("_", " ").title())
                events.append(_event(
                    point["time"],
                    "maneuver",
                    track["id"],
                    label,
                    f"{track['name']} · {point.get('maneuverPhase') or '阶段未记录'}",
                ))
            previous = maneuver
        if track["endTime"] < duration - 1:
            events.append(_event(
                track["endTime"],
                "track_end",
                track["id"],
                "飞机航迹提前结束",
                f"{track['name']} · 末次记录 {track['endTime']:.0f} 秒",
            ))

    events.sort(key=lambda event: event["time"])
    final_aircraft = [track for track in aircraft if track["endTime"] >= duration - 1]
    return {
        "schemaVersion": 2,
        "title": metadata.get("Title", "BVR 对局记录"),
        "referenceTime": metadata.get("ReferenceTime"),
        "tracks": populated,
        "events": events,
        "duration": round(duration, 3),
        "sampleCount": sample_count,
        "aircraftCount": len(aircraft),
        "missileCount": len(missiles),
        "trackedAtEnd": len(final_aircraft),
        "earlyTrackEnds": sum(track["endTime"] < duration - 1 for track in aircraft),
        "maneuverCount": sum(event["kind"] == "maneuver" for event in events),
        "firstLaunchTime": min((event["time"] for event in events if event["kind"] == "launch"), default=None),
    }
