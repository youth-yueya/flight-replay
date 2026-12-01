from math import sin


DURATION = 220
LAUNCHES = (
    (206, "red_2_fox3_1", "red_2", "blue_2", "Enemies", 88, 148),
    (207, "blue_1_fox3_1", "blue_1", "red_2", "Allies", 111, 164),
    (208, "red_1_fox3_1", "red_1", "blue_1", "Enemies", 126, 177),
)


def aircraft_position(index, step, alternate):
    progress = step / DURATION
    curve = sin(progress * 3.14159)
    if index == 0:
        lon = 1.02 + 0.76 * progress
        lat = 48.714 + 0.018 * progress + 0.012 * curve
    elif index == 1:
        lon = 1.27 + 0.83 * progress
        lat = 49.018 - 0.055 * progress - 0.012 * curve
    elif index == 2:
        lon = 3.704 - 0.82 * progress
        lat = 48.983 - 0.047 * progress + 0.013 * curve
    else:
        lon = 3.429 - 0.70 * progress
        lat = 48.685 + 0.072 * progress - 0.012 * curve
    if alternate:
        lat += 0.014 * curve
        lon += 0.025 * curve
    return lon, lat


def maneuver(index, step):
    if step < 8:
        return "CLIMB_POSITION", "climb" if index in (0, 2) else "level"
    if step < 56:
        name = "FAST_APPROACH" if index in (0, 1) else "OFFSET_APPROACH"
        return name, "track"
    if step < 105:
        name = "CRANK_SUPPORT" if index in (1, 2) else "OFFSET_APPROACH"
        return name, "support" if name == "CRANK_SUPPORT" else "track"
    if step < 145 and index in (0, 2, 3):
        return "BEAM_DEFEND", "turn_in"
    if step < 178 and index in (0, 2, 3):
        return "EXTEND", "extend"
    if step < 195 and index in (0, 2, 3):
        return "ZONE_RESET", "orbit"
    return "FAST_APPROACH", "track"


def demo_acmi(alternate):
    aircraft = (
        ("202", "red_1", "Enemies", 5400, 90),
        ("203", "red_2", "Enemies", 9900, 90),
        ("204", "blue_1", "Allies", 5400, 270),
        ("205", "blue_2", "Allies", 9900, 270),
    )
    lines = [
        "FileType=text/acmi/tacview",
        "FileVersion=2.2",
        "0,ReferenceTime=2026-11-27T08:24:08Z",
        f"0,Title={'Synthetic BVR Replay V1.1' if alternate else 'Synthetic BVR Replay V1.0'}",
        "#0",
        "A000,T=2.35|48.85|0,Type=Navaid+Static+Bullseye,Name=AREA CENTER,Color=Yellow",
    ]

    for step in range(DURATION + 1):
        if step:
            lines.append(f"#{step}")
        for index, (identifier, callsign, coalition, cruise_altitude, base_heading) in enumerate(aircraft):
            lon, lat = aircraft_position(index, step, alternate)
            altitude = cruise_altitude + 350 * sin(step / 22 + index)
            heading = base_heading + 8 * sin(step / 19 + index / 2)
            maneuver_type, phase = maneuver(index, step)
            fired = sum(1 for _, _, launcher, _, _, launch_time, _ in LAUNCHES if launcher == callsign and launch_time <= step)
            fields = [
                f"{identifier},T={lon:.6f}|{lat:.6f}|{altitude:.1f}|0.0|2.0|{heading:.2f}",
                "Type=Aircraft+FixedWing",
                "Name=F-22",
                f"CallSign={callsign}",
                f"Coalition={coalition}",
                f"Color={'Red' if coalition == 'Enemies' else 'Blue'}",
                f"Speed={275 + 14 * sin(step / 17 + index):.1f}",
                f"MissileCount={4 - fired}",
                f"ManeuverType={maneuver_type}",
                f"ManeuverPhase={phase}",
            ]
            lines.append(",".join(fields))

        for identifier, callsign, launcher, target, coalition, launch_time, end_time in LAUNCHES:
            if not launch_time <= step <= end_time:
                continue
            launcher_index = next(index for index, item in enumerate(aircraft) if item[1] == launcher)
            target_index = next(index for index, item in enumerate(aircraft) if item[1] == target)
            progress = (step - launch_time + 1) / (end_time - launch_time + 1)
            start_lon, start_lat = aircraft_position(launcher_index, launch_time, alternate)
            end_lon, end_lat = aircraft_position(target_index, step, alternate)
            lon = start_lon + (end_lon - start_lon) * progress
            lat = start_lat + (end_lat - start_lat) * progress
            altitude = 9000 - 1500 * progress
            heading = 90 if coalition == "Enemies" else 270
            lines.append(
                f"{identifier},T={lon:.6f}|{lat:.6f}|{altitude:.1f}|0.0|0.0|{heading},"
                f"Type=Missile+Active,Name=AIM-120,CallSign={callsign},Coalition={coalition},"
                f"Color={'Red' if coalition == 'Enemies' else 'Blue'},Speed={480 - 20 * progress:.1f},"
                f"LaunchType=AUTO,Target={target},MissileToTargetDistance={60000 * (1 - progress):.1f},"
                f"Launcher={launcher},Commander={launcher},TimeSinceCreation={step - launch_time + 1}.0"
            )
    return ("\n".join(lines) + "\n").encode()
