"""受信データの記録と CSV 保存・読込。仕様は notes/仕様.md §6.3。"""

from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

from .protocol import Message

CSV_COLUMNS = ["pc_time", "m5_t", "type", "bpm", "spo2", "ir", "red", "finger"]
RECORDED_TYPES = ("raw", "vital", "beat")


def default_filename(when: datetime | None = None) -> str:
    when = when or datetime.now()
    return f"heartrate_{when:%Y%m%d_%H%M%S}.csv"


class Recorder:
    def __init__(self) -> None:
        self._rows: list[Message] = []
        self.recording = False
        self.started_at: float | None = None
        self.stopped_at: float | None = None

    def start(self) -> None:
        self._rows = []
        self.recording = True
        self.started_at = time.time()
        self.stopped_at = None

    def stop(self) -> None:
        self.recording = False
        self.stopped_at = time.time()

    def add(self, msg: Message) -> None:
        if self.recording and msg.type in RECORDED_TYPES:
            self._rows.append(msg)

    @property
    def sample_count(self) -> int:
        return len(self._rows)

    @property
    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        end = time.time() if self.recording else (self.stopped_at or time.time())
        return end - self.started_at

    def save_csv(self, path: str | Path) -> Path:
        return save_csv(self._rows, path)


def _fmt(value: object) -> str:
    return "" if value is None else str(value)


def save_csv(messages: list[Message], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for m in messages:
            w.writerow(
                [
                    datetime.fromtimestamp(m.pc_time).isoformat(timespec="milliseconds"),
                    m.t,
                    m.type,
                    _fmt(m.bpm),
                    _fmt(m.spo2),
                    _fmt(m.ir),
                    _fmt(m.red),
                    _fmt(m.finger),
                ]
            )
    return path


def _opt(value: str, conv):
    return conv(value) if value != "" else None


def load_csv(path: str | Path) -> list[Message]:
    messages: list[Message] = []
    with Path(path).open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            messages.append(
                Message(
                    type=row["type"],
                    t=int(row["m5_t"]),
                    pc_time=datetime.fromisoformat(row["pc_time"]).timestamp(),
                    bpm=_opt(row["bpm"], float),
                    spo2=_opt(row["spo2"], int),
                    ir=_opt(row["ir"], int),
                    red=_opt(row["red"], int),
                    finger=_opt(row["finger"], int),
                )
            )
    return messages
