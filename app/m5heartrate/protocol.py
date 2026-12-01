"""M5 → PC 通信プロトコル（JSON Lines）のパース。仕様は notes/仕様.md §5。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

MESSAGE_TYPES = ("raw", "vital", "beat", "info")


@dataclass(slots=True)
class Message:
    type: str
    t: int  # M5 起動からの経過ミリ秒
    pc_time: float  # PC で受信した時刻（time.time()）
    bpm: float | None = None
    spo2: int | None = None
    ir: int | None = None
    red: int | None = None
    finger: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    return None


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def parse_line(line: str | bytes, pc_time: float) -> Message | None:
    """1 行をパースする。不正な行は None を返す。"""
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    line = line.strip()
    if not line:
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    mtype = obj.get("type")
    if mtype not in MESSAGE_TYPES:
        return None
    t = _to_int(obj.get("t", 0))
    if t is None:
        return None

    msg = Message(type=mtype, t=t, pc_time=pc_time)
    if mtype == "raw":
        msg.ir = _to_int(obj.get("ir"))
        msg.red = _to_int(obj.get("red"))
        if msg.ir is None or msg.red is None:
            return None
    elif mtype == "vital":
        msg.bpm = _to_float(obj.get("bpm"))
        msg.spo2 = _to_int(obj.get("spo2"))
        msg.finger = _to_int(obj.get("finger"))
        if msg.bpm is None:
            return None
    elif mtype == "info":
        msg.extra = {k: v for k, v in obj.items() if k not in ("t", "type")}
    return msg
