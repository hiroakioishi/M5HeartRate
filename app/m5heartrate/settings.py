"""設定の保存・復元（settings.json）。仕様は notes/仕様.md §6.4。"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .osc_sender import DEFAULT_ADDRESSES, VALUE_KEYS, OscTarget

log = logging.getLogger(__name__)

SOURCES = ("serial", "udp", "simulator")


@dataclass
class ValueSetting:
    osc: bool = True
    graph: bool = True
    address: str = ""


def _default_values() -> dict[str, ValueSetting]:
    return {k: ValueSetting(address=DEFAULT_ADDRESSES[k]) for k in VALUE_KEYS}


@dataclass
class AppSettings:
    source: str = "serial"
    serial_port: str = ""
    baudrate: int = 115200
    udp_port: int = 12000
    values: dict[str, ValueSetting] = field(default_factory=_default_values)
    osc_targets: list[OscTarget] = field(default_factory=lambda: [OscTarget()])
    osc_raw_max_hz: float = 50.0
    save_dir: str = field(default_factory=lambda: str(Path.home() / "Documents" / "M5HeartRate"))
    graph_window: int = 30
    beep_enabled: bool = True
    beep_volume: int = 50  # 0〜100

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> AppSettings:
        s = cls()
        path = Path(path)
        if not path.exists():
            return s
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            log.warning("設定ファイルを読めませんでした（既定値を使用）: %s", e)
            return s

        if data.get("source") in SOURCES:
            s.source = data["source"]
        for key in ("serial_port", "save_dir"):
            if isinstance(data.get(key), str):
                setattr(s, key, data[key])
        for key in ("baudrate", "udp_port", "graph_window", "beep_volume"):
            if isinstance(data.get(key), int) and not isinstance(data.get(key), bool):
                setattr(s, key, data[key])
        if isinstance(data.get("beep_enabled"), bool):
            s.beep_enabled = data["beep_enabled"]
        if isinstance(data.get("osc_raw_max_hz"), (int, float)):
            s.osc_raw_max_hz = float(data["osc_raw_max_hz"])

        values = data.get("values")
        if isinstance(values, dict):
            for k in VALUE_KEYS:
                v = values.get(k)
                if isinstance(v, dict):
                    s.values[k] = ValueSetting(
                        osc=bool(v.get("osc", True)),
                        graph=bool(v.get("graph", True)),
                        address=str(v.get("address") or DEFAULT_ADDRESSES[k]),
                    )

        targets = data.get("osc_targets")
        if isinstance(targets, list):
            s.osc_targets = [
                OscTarget(host=str(t.get("host", "")), port=int(t.get("port", 9000)), enabled=bool(t.get("enabled", True)))
                for t in targets
                if isinstance(t, dict)
            ]
        return s
