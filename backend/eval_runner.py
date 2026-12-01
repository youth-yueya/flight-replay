"""bvr_env 官方评测运行器（由 bvr_env 解释器以子进程方式执行）。

不再依赖队友的 bvr_checker：直接用 bvr_env.runner.run_match 跑 A/B 对局，
在 output 目录生成 summary.json / matches.json / round_NNN/replays/*.acmi，
供 import_evaluation_folder 导入。通过 stdout 的 JSON 行回报进度：
start / round_end / done / failed。

用法：<bvr_env_python> -B eval_runner.py '<json_args>'
json_args 字段：a, b, rounds, host, port, output, timeout(可选), max_steps(可选)。
"""
from __future__ import annotations

import json
import sys
import time
import zipfile
from pathlib import Path

try:
    from bvr_env import runner as bvr_runner  # noqa: F401 - 在 bvr_env venv 内可用
    from bvr_env.runner import run_match
except Exception:  # noqa: BLE001 - 解释器不对时给清晰报错，而非直接崩
    bvr_runner = None
    run_match = None  # type: ignore[assignment]


def _install_player_isolation() -> None:
    """两个 Player 若用同名包（例如都是 selective62_core），同进程加载会共享 sys.modules
    里的包，导致第二个 Player 直接复用第一个的缓存、双方实际跑同一份代码，镜像对称成平局。

    这里 monkey-patch bvr_env.runner.load_player：每次加载前先清掉上一个 Player 引入的模块，
    让每个 Player 都重新导入自己的那份；Player 实例已持有对旧模块对象的引用，不受影响。
    """
    if bvr_runner is None:
        return
    original = bvr_runner.load_player
    state = {"previous": set()}

    def isolated(player_file: str, label: str):
        for name in state["previous"]:
            sys.modules.pop(name, None)
        before = set(sys.modules)
        try:
            return original(player_file, label)
        finally:
            state["previous"] = set(sys.modules) - before

    bvr_runner.load_player = isolated


def _prepare_player(source: str, workdir: Path) -> str:
    """把 .py 或 .zip 策略解析为可被 bvr_env.runner 加载的 player.py 路径。

    .py 直接用原路径；.zip 解压到 workdir 下（保留目录结构、防目录穿越），
    优先返回根层 player.py，否则返回任意（按路径排序）第一个 player.py。
    """
    source = Path(source)
    if source.suffix.lower() == ".py":
        if not source.is_file():
            raise RuntimeError(f"策略文件不存在: {source}")
        return str(source.resolve())

    if source.suffix.lower() != ".zip":
        raise RuntimeError(f"不支持的策略文件类型（需 .py 或 .zip）: {source}")
    if not source.is_file():
        raise RuntimeError(f"策略文件不存在: {source}")

    target = workdir / source.stem
    if target.exists():
        import shutil

        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            rel = info.filename.replace("\\", "/").lstrip("/")
            parts = [part for part in rel.split("/") if part not in ("", ".", "..")]
            clean = "/".join(parts)
            if not clean or clean != rel:
                continue  # 跳过目录穿越 / 绝对路径 / 非法条目
            if info.is_dir():
                (target / clean).mkdir(parents=True, exist_ok=True)
            else:
                (target / clean).parent.mkdir(parents=True, exist_ok=True)
                (target / clean).write_bytes(archive.read(info))

    root_py = target / "player.py"
    if root_py.is_file():
        return str(root_py.resolve())
    candidates = sorted(target.rglob("player.py"))
    if not candidates:
        raise RuntimeError(f"zip 内未找到 player.py: {source}")
    return str(candidates[0].resolve())


def _outcome_from_result(result: str, a_side: str) -> str:
    """run_match 的 result（red_win/blue_win/draw）→ A/B 视角 outcome。"""
    if result == "draw":
        return "draw"
    red_win = result == "red_win"
    if a_side == "red":
        return "A_win" if red_win else "B_win"
    return "B_win" if red_win else "A_win"


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def main() -> int:
    if len(sys.argv) < 2:
        _emit({"type": "failed", "error": "缺少运行参数。"})
        return 1
    try:
        args = json.loads(sys.argv[1])
    except ValueError as error:
        _emit({"type": "failed", "error": f"运行参数不是合法 JSON: {error}"})
        return 1

    if run_match is None:
        _emit({"type": "failed",
               "error": "当前解释器缺少 bvr_env/gymnasium，请在 data/bvr_checker_config.json 配置正确的 venv python。"})
        return 1

    _install_player_isolation()

    output = Path(args["output"])
    output.mkdir(parents=True, exist_ok=True)
    workdir = output / "_work"
    workdir.mkdir(parents=True, exist_ok=True)

    rounds = int(args.get("rounds", 20))
    host = args.get("host", "127.0.0.1")
    port = int(args.get("port", 19920))
    timeout = float(args.get("timeout", 900.0))
    max_steps = int(args.get("max_steps", 900))

    name_a = Path(args["a"]).stem
    name_b = Path(args["b"]).stem

    try:
        player_a = _prepare_player(args["a"], workdir)
        player_b = _prepare_player(args["b"], workdir)
    except RuntimeError as error:
        _emit({"type": "failed", "error": str(error)})
        return 1

    summary = {
        "strategies": {"A": {"name": name_a}, "B": {"name": name_b}},
        "requested": rounds,
        "status": "completed",
    }
    _emit({"type": "start", "folder": str(output), "summary": summary})

    matches: list[dict] = []
    a_score = {"wins": 0, "losses": 0, "draws": 0, "win_rate": None, "score_rate": None, "valid_games": 0}
    by_a_side = {
        "red": {"completed": 0, "A_wins": 0, "B_wins": 0, "draws": 0},
        "blue": {"completed": 0, "A_wins": 0, "B_wins": 0, "draws": 0},
    }

    try:
        for i in range(1, rounds + 1):
            a_side = "red" if i % 2 == 1 else "blue"
            red_file = player_a if a_side == "red" else player_b
            blue_file = player_b if a_side == "red" else player_a
            replay_dir = output / f"round_{i:03d}" / "replays"
            replay_dir.mkdir(parents=True, exist_ok=True)

            wall_start = time.monotonic()
            result = run_match(
                red_file, blue_file,
                ip=host, port=port, max_steps=max_steps,
                replay_dir=str(replay_dir), timeout_s=timeout,
            )
            wall_seconds = time.monotonic() - wall_start

            if result.get("error"):
                row = {
                    "round": i, "a_side": a_side, "status": "failed", "outcome": None,
                    "a_remaining": None, "b_remaining": None,
                    "steps": None, "sim_time": None,
                    "wall_seconds": round(wall_seconds, 3),
                    "termination_reason": result["error"], "replay": None,
                }
                matches.append(row)
                # 首局即失败，通常是环境问题（mission 未启动/连不上），快速失败而非空转 rounds 次。
                if i == 1:
                    _emit({"type": "failed", "error": result["error"]})
                    return 1
            else:
                red_rem = int(result.get("red_remaining", 0))
                blue_rem = int(result.get("blue_remaining", 0))
                a_rem, b_rem = (red_rem, blue_rem) if a_side == "red" else (blue_rem, red_rem)
                outcome = _outcome_from_result(result.get("result", "draw"), a_side)
                steps = result.get("steps")
                row = {
                    "round": i, "a_side": a_side, "status": "completed", "outcome": outcome,
                    "a_remaining": a_rem, "b_remaining": b_rem,
                    "steps": steps, "sim_time": result.get("sim_time"),
                    "wall_seconds": round(wall_seconds, 3),
                    "termination_reason": "max_steps" if steps is not None and steps >= max_steps else "terminal",
                    "replay": result.get("replay"),
                }
                a_score["valid_games"] += 1
                if outcome == "A_win":
                    a_score["wins"] += 1
                    by_a_side[a_side]["A_wins"] += 1
                elif outcome == "B_win":
                    a_score["losses"] += 1
                    by_a_side[a_side]["B_wins"] += 1
                else:
                    a_score["draws"] += 1
                    by_a_side[a_side]["draws"] += 1
                by_a_side[a_side]["completed"] += 1
            matches.append(row)
            _emit({"type": "round_end", "summary": {"completed": i, "requested": rounds}})
    except Exception as error:  # noqa: BLE001
        _emit({"type": "failed", "error": str(error)})
        return 1

    valid = a_score["valid_games"]
    if valid:
        a_score["win_rate"] = a_score["wins"] / valid
        a_score["score_rate"] = (a_score["wins"] * 2 + a_score["draws"]) / (valid * 2)
    b_score = {
        "wins": a_score["losses"], "losses": a_score["wins"], "draws": a_score["draws"],
        "win_rate": (a_score["losses"] / valid) if valid else None,
        "score_rate": ((a_score["losses"] * 2 + a_score["draws"]) / (valid * 2)) if valid else None,
        "valid_games": valid,
    }
    summary.update({
        "completed": valid,
        "A": a_score,
        "B": b_score,
        "by_a_side": by_a_side,
        "unique_trajectories": len({m.get("replay") for m in matches if m.get("replay")}),
    })
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "matches.json").write_text(json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"type": "done", "folder": str(output), "summary": summary})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
