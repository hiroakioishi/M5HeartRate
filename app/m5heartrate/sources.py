"""入力ソース（USB Serial / UDP / シミュレーター）。

各ソースは別スレッドで動作し、コールバックでメッセージと状態を通知する。
GUI へは ui 側で Qt Signal に変換して渡す（GUI スレッドをブロックしない）。
"""

from __future__ import annotations

import json
import logging
import math
import random
import socket
import threading
import time
from abc import ABC, abstractmethod
from typing import Callable

from .protocol import Message, parse_line

log = logging.getLogger(__name__)

MessageCallback = Callable[[Message], None]
# kind: "connected" / "disconnected" / "error"
StatusCallback = Callable[[str, str], None]


class Source(ABC):
    def __init__(self, on_message: MessageCallback, on_status: StatusCallback) -> None:
        self._on_message = on_message
        self._on_status = on_status
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.invalid_lines = 0

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_wrapper, name=type(self).__name__, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run_wrapper(self) -> None:
        try:
            self._run()
        except Exception as e:  # noqa: BLE001 - 受信スレッドの例外はすべて GUI へ通知
            log.exception("source error")
            self._on_status("error", str(e))
        finally:
            self._on_status("disconnected", "")

    def _emit_line(self, line: str | bytes) -> None:
        msg = parse_line(line, time.time())
        if msg is None:
            if line.strip():
                self.invalid_lines += 1
            return
        self._on_message(msg)

    @abstractmethod
    def _run(self) -> None: ...


class SerialSource(Source):
    def __init__(self, port: str, baudrate: int, on_message: MessageCallback, on_status: StatusCallback) -> None:
        super().__init__(on_message, on_status)
        self.port = port
        self.baudrate = baudrate

    def _run(self) -> None:
        import serial  # pyserial

        ser = serial.Serial()
        ser.port = self.port
        ser.baudrate = self.baudrate
        ser.timeout = 0.2
        # DTR/RTS を落としたまま開き、ESP32 の自動リセットを避ける
        ser.dtr = False
        ser.rts = False
        ser.open()
        self._on_status("connected", f"{self.port} @ {self.baudrate}")
        buf = b""
        try:
            while not self._stop.is_set():
                data = ser.read(ser.in_waiting or 1)
                if not data:
                    continue
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._emit_line(line)
                if len(buf) > 4096:  # 改行が来ないゴミデータ対策
                    buf = b""
        finally:
            ser.close()


class UdpSource(Source):
    def __init__(self, port: int, on_message: MessageCallback, on_status: StatusCallback) -> None:
        super().__init__(on_message, on_status)
        self.port = port

    def _run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", self.port))
            sock.settimeout(0.2)
            self._on_status("connected", f"UDP :{self.port} 待受中")
            while not self._stop.is_set():
                try:
                    data, _addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                for line in data.split(b"\n"):
                    self._emit_line(line)
        finally:
            sock.close()


def _ppg_shape(phase: float) -> float:
    """1 拍分の脈波形（0..1 の位相）。収縮期ピーク + 重複切痕。"""
    systolic = math.exp(-((phase - 0.15) ** 2) / (2 * 0.05**2))
    dicrotic = 0.35 * math.exp(-((phase - 0.45) ** 2) / (2 * 0.07**2))
    return systolic + dicrotic


class SimulatorSource(Source):
    """ハードウェアなしで動作確認するためのダミーデータ生成（M5 と同じ JSON 行を生成）。"""

    SAMPLE_RATE = 100  # MAX30100 と同じ
    RAW_DECIMATION = 2

    def __init__(self, on_message: MessageCallback, on_status: StatusCallback, base_bpm: float = 70.0) -> None:
        super().__init__(on_message, on_status)
        self.base_bpm = base_bpm

    def _run(self) -> None:
        rng = random.Random()
        dt = 1.0 / self.SAMPLE_RATE
        self._emit_line(json.dumps({"t": 0, "type": "info", "fw": "simulator", "mode": "simulator"}))
        self._on_status("connected", "シミュレーター")

        start = time.perf_counter()
        n = 0
        phase = 0.0
        bpm = self.base_bpm
        next_vital_ms = 1000
        while not self._stop.is_set():
            wait = start + n * dt - time.perf_counter()
            if wait > 0:
                self._stop.wait(wait)
                continue
            t_ms = n * 1000 // self.SAMPLE_RATE

            bpm += rng.gauss(0, 0.05) + (self.base_bpm - bpm) * 0.002
            bpm = min(max(bpm, 45.0), 150.0)
            phase += bpm / 60.0 * dt
            beat = phase >= 1.0
            if beat:
                phase -= 1.0

            pulse = _ppg_shape(phase)
            if n % self.RAW_DECIMATION == 0:
                ir = int(40000 - 1200 * pulse + rng.gauss(0, 30))
                red = int(32000 - 700 * pulse + rng.gauss(0, 30))
                self._emit_line(json.dumps({"t": t_ms, "type": "raw", "ir": ir, "red": red}))
            if beat:
                self._emit_line(json.dumps({"t": t_ms, "type": "beat"}))
            if t_ms >= next_vital_ms:
                next_vital_ms += 1000
                spo2 = rng.choice((96, 97, 97, 98))
                self._emit_line(
                    json.dumps({"t": t_ms, "type": "vital", "bpm": round(bpm, 1), "spo2": spo2, "finger": 1})
                )
            n += 1


def list_serial_ports() -> list[tuple[str, str]]:
    """(デバイス名, 説明) の一覧。"""
    from serial.tools import list_ports

    return [(p.device, p.description or p.device) for p in sorted(list_ports.comports(), key=lambda p: p.device)]
