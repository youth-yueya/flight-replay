import csv
from io import StringIO
from math import isfinite
from sqlite3 import Connection


MAX_CSV_BYTES = 2 * 1024 * 1024
REQUIRED_COLUMNS = {"version", "match_id", "match_no", "elo_after"}

# 赛事 ELO 规则（见《成电BVR空战Agent挑战赛_入门介绍》）。
DEFAULT_ELO = 1500.0
ELO_K = 32.0


def expected_score(my_elo: float, opponent_elo: float) -> float:
    """E = 1 / (1 + 10^((对手ELO - 我的ELO) / 400))"""
    return 1.0 / (1.0 + 10 ** ((opponent_elo - my_elo) / 400.0))


def margin_multiplier(outcome: str, a_remaining, b_remaining) -> float:
    """幅度系数：2:0 完胜 ×1.5，小胜(1:0/2:1) ×1.0，平局 ×0.5。"""
    if outcome == "draw":
        return 0.5
    if (a_remaining, b_remaining) in ((2, 0), (0, 2)):
        return 1.5
    return 1.0


def apply_round(elo_a: float, elo_b: float, outcome: str, a_remaining, b_remaining):
    """按赛事 ELO 规则计算一局后双方的新分，返回 (new_a, new_b, delta_a)。

    S = 胜 1 / 平 0.5 / 负 0；ΔELO = 32 × 幅度系数 × (S − E)；双方同时更新。
    """
    score_a = {"A_win": 1.0, "draw": 0.5, "B_win": 0.0}[outcome]
    delta_a = ELO_K * margin_multiplier(outcome, a_remaining, b_remaining) * (
        score_a - expected_score(elo_a, elo_b)
    )
    return elo_a + delta_a, elo_b - delta_a, delta_a


class EloCsvError(ValueError):
    pass


def prepare_elo_table(connection: Connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS elo_record (
            version TEXT NOT NULL,
            match_id TEXT NOT NULL,
            match_no INTEGER NOT NULL CHECK (match_no > 0),
            elo_before REAL,
            elo_after REAL NOT NULL,
            PRIMARY KEY (version, match_id),
            UNIQUE (version, match_no)
        )
        """
    )


def read_history(connection: Connection, versions: list[str] | None):
    query = "SELECT version, match_id, match_no, elo_before, elo_after FROM elo_record"
    if versions:
        placeholders = ", ".join("?" for _ in versions)
        query += f" WHERE version IN ({placeholders})"
    series = {}
    for version, match_id, match_no, before, after in connection.execute(
        query + " ORDER BY version, match_no", versions or ()
    ):
        series.setdefault(version, []).append({
            "match_id": match_id,
            "match_no": match_no,
            "elo_before": before,
            "elo_after": after,
        })
    return [{"version": version, "points": points} for version, points in series.items()]


def _round_from_match_id(match_id: str) -> int | None:
    """从 eval_id#rNNN 形式的 match_id 解出本场比赛内的局号；非该形式返回 None。"""
    marker = "#r"
    if marker not in match_id:
        return None
    suffix = match_id.rsplit(marker, 1)[1]
    return int(suffix) if suffix.isdigit() else None


def read_matchups(connection: Connection) -> list[dict]:
    """按「比赛」（evaluation，即一次 A vs B 的头对头）分组读取 Elo。

    每场比赛返回两侧（strategy_a / strategy_b）各自的逐局 Elo 序列，局号取自
    match_id 里的 #rNNN（即该场比赛内的第 N 局，而非跨比赛的 match_no 累计）。
    """
    evaluations = connection.execute(
        "SELECT id, name, strategy_a, strategy_b, rounds, created_at "
        "FROM evaluation ORDER BY created_at DESC"
    ).fetchall()
    matchups = []
    for eval_id, name, strategy_a, strategy_b, rounds, created_at in evaluations:
        rows = connection.execute(
            "SELECT version, match_id, elo_before, elo_after FROM elo_record "
            "WHERE match_id LIKE ? ORDER BY match_id",
            (f"{eval_id}#%",),
        ).fetchall()
        series: dict[str, list[dict]] = {}
        for version, match_id, before, after in rows:
            round_no = _round_from_match_id(match_id)
            if round_no is None:
                continue
            series.setdefault(version, []).append({
                "round": round_no, "elo_before": before, "elo_after": after,
            })
        for points in series.values():
            points.sort(key=lambda point: point["round"])
        ordered = []
        for version in (strategy_a, strategy_b):
            if version in series:
                ordered.append({"version": version, "points": series.pop(version)})
        ordered.extend(
            {"version": version, "points": points} for version, points in series.items()
        )
        matchups.append({
            "id": eval_id, "name": name, "strategy_a": strategy_a,
            "strategy_b": strategy_b, "rounds": rounds, "created_at": created_at,
            "series": ordered,
        })
    return matchups


def score(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise ValueError("Elo 须为有效数字。") from None
    if not isfinite(number) or abs(number) > 1_000_000_000:
        raise ValueError("Elo 须为有限数字，且绝对值不超过 10 亿。")
    return number


def parse_row(row):
    version = (row.get("version") or "").strip()
    match_id = (row.get("match_id") or "").strip()
    if not version or len(version) > 24:
        raise ValueError("策略不能为空，且最多 24 个字符。")
    if not match_id or len(match_id) > 120:
        raise ValueError("对局编号不能为空，且最多 120 个字符。")
    number = (row.get("match_no") or "").strip()
    if not number.isascii() or not number.isdecimal() or len(number) > 10:
        raise ValueError("计分局序号须为正整数。")
    match_no = int(number)
    if not 1 <= match_no <= 2_147_483_647:
        raise ValueError("计分局序号超出有效范围。")
    before = (row.get("elo_before") or "").strip()
    return version, match_id, match_no, score(before) if before else None, score(row.get("elo_after") or "")


def import_history(connection: Connection, raw: bytes):
    try:
        source = StringIO(raw.decode("utf-8-sig"), newline="")
    except UnicodeDecodeError as error:
        raise EloCsvError("请将评分文件保存为 UTF-8 CSV。") from error

    reader = csv.reader(source, strict=True)
    report = {"inserted": 0, "duplicates": 0, "failed": 0, "errors": []}
    pending = []

    def reject(line, message):
        report["failed"] += 1
        if len(report["errors"]) < 20:
            report["errors"].append({"line": line, "message": message})

    line = 1
    try:
        headers = [name.strip() for name in next(reader, [])]
        if not REQUIRED_COLUMNS.issubset(headers) or len(headers) != len(set(headers)):
            raise EloCsvError("CSV 表头须包含 version、match_id、match_no、elo_after，且列名不能重复。")
        while True:
            line = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if not values or (len(values) == 1 and not values[0].strip()):
                continue
            try:
                if len(values) > len(headers):
                    raise ValueError("该行的字段数多于表头。")
                pending.append((line, parse_row(dict(zip(headers, values)))))
            except ValueError as error:
                reject(line, str(error))
    except csv.Error as error:
        raise EloCsvError(f"CSV 格式错误，请检查第 {line} 行附近。") from error
    if not pending and not report["failed"]:
        raise EloCsvError("CSV 只有表头，请至少填写一条逐局评分。")

    connection.execute("BEGIN IMMEDIATE")
    for line, record in pending:
        version, match_id, match_no, before, after = record
        existing = connection.execute(
            "SELECT match_no, elo_before, elo_after FROM elo_record WHERE version = ? AND match_id = ?",
            (version, match_id),
        ).fetchone()
        if existing == (match_no, before, after):
            report["duplicates"] += 1
        elif existing:
            reject(line, "相同策略和对局编号已有不同内容。")
        elif connection.execute(
            "SELECT 1 FROM elo_record WHERE version = ? AND match_no = ?", (version, match_no)
        ).fetchone():
            reject(line, "该策略的计分局序号已被另一场对局使用。")
        else:
            connection.execute(
                "INSERT INTO elo_record (version, match_id, match_no, elo_before, elo_after) VALUES (?, ?, ?, ?, ?)",
                record,
            )
            report["inserted"] += 1
    return report
