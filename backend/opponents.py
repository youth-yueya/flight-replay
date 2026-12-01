"""测试对手清单：读取 data/opponents.json，供入库前选择对手做试跑。

配置格式：[{"name": 显示名, "path": player.py 或 zip 路径}, ...]
可在 data/opponents.json 里增删；Entry54 / Guardian / CR8.x 等其它对手补上路径即可出现。
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter

router = APIRouter(prefix="/api/opponents")
ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / "data" / "opponents.json"


def list_opponents():
    if not CONFIG_FILE.is_file():
        return []
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    result = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        path = str(item.get("path", "")).strip()
        if name and path:
            result.append({"name": name, "path": path})
    return result


@router.get("")
def get_opponents():
    return list_opponents()
