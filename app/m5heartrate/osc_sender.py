"""OSC 送信。仕様は notes/仕様.md §6.2。"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from pythonosc.udp_client import SimpleUDPClient

from .protocol import Message

log = logging.getLogger(__name__)

VALUE_KEYS = ("bpm", "spo2", "ir", "red", "beat", "finger")
DEFAULT_ADDRESSES = {k: f"/heart/{k}" for k in VALUE_KEYS}
TEST_ADDRESS = "/heart/test"


@dataclass
class OscTarget:
    host: str = "127.0.0.1"
    port: int = 9000
    enabled: bool = True


class OscSender:
    def __init__(self) -> None:
        self._clients: list[SimpleUDPClient] = []
        self.addresses: dict[str, str] = dict(DEFAULT_ADDRESSES)
        self.enabled: dict[str, bool] = {k: True for k in VALUE_KEYS}
        self.raw_max_hz: float = 50.0  # 0 以下で無制限
        self._last_raw_sent = 0.0
        self.sent_count = 0
        self.error_count = 0
        self.last_error = ""

    def set_targets(self, targets: list[OscTarget]) -> None:
        clients = []
        for tgt in targets:
            if not tgt.enabled or not tgt.host:
                continue
            try:
                clients.append(SimpleUDPClient(tgt.host, int(tgt.port)))
            except (OSError, ValueError) as e:
                self._record_error(f"{tgt.host}:{tgt.port}: {e}")
        self._clients = clients

    @property
    def target_count(self) -> int:
        return len(self._clients)

    def handle(self, msg: Message) -> None:
        if not self._clients:
            return
        if msg.type == "raw":
            if self.raw_max_hz > 0:
                now = time.monotonic()
                if now - self._last_raw_sent < 1.0 / self.raw_max_hz:
                    return
                self._last_raw_sent = now
            self._send("ir", int(msg.ir or 0))
            self._send("red", int(msg.red or 0))
        elif msg.type == "vital":
            self._send("bpm", float(msg.bpm or 0.0))
            self._send("spo2", int(msg.spo2 or 0))
            self._send("finger", int(msg.finger or 0))
        elif msg.type == "beat":
            self._send("beat", 1)

    def send_test(self) -> None:
        for client in self._clients:
            self._send_raw(client, TEST_ADDRESS, 1)

    def _send(self, key: str, value: int | float) -> None:
        if not self.enabled.get(key, False):
            return
        address = self.addresses.get(key) or DEFAULT_ADDRESSES[key]
        for client in self._clients:
            self._send_raw(client, address, value)

    def _send_raw(self, client: SimpleUDPClient, address: str, value: int | float) -> None:
        try:
            client.send_message(address, value)
            self.sent_count += 1
        except OSError as e:
            self._record_error(str(e))

    def _record_error(self, text: str) -> None:
        self.error_count += 1
        if text != self.last_error:
            log.warning("OSC: %s", text)
        self.last_error = text
