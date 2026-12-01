"""拍動時の「ピッ」音。

短いサイン波の WAV を起動時に一時フォルダへ生成し、QSoundEffect で鳴らす
（非同期再生なので GUI スレッドをブロックしない）。
"""

from __future__ import annotations

import io
import math
import struct
import tempfile
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QSoundEffect

BEEP_FREQ_HZ = 1000.0
BEEP_DURATION_S = 0.06


def make_beep_wav(
    freq: float = BEEP_FREQ_HZ,
    duration: float = BEEP_DURATION_S,
    rate: int = 44100,
    amplitude: float = 0.6,
) -> bytes:
    """モノラル 16bit のサイン波 WAV を返す。クリックノイズ防止に前後 5ms をフェード。"""
    n = int(rate * duration)
    fade = max(1, int(rate * 0.005))
    frames = bytearray()
    for i in range(n):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        v = int(32767 * amplitude * env * math.sin(2 * math.pi * freq * i / rate))
        frames += struct.pack("<h", v)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class Beeper(QObject):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.enabled = True
        self._tmpdir = tempfile.TemporaryDirectory(prefix="m5heartrate_", ignore_cleanup_errors=True)
        path = Path(self._tmpdir.name) / "beep.wav"
        path.write_bytes(make_beep_wav())
        self._effect = QSoundEffect(self)
        self._effect.setSource(QUrl.fromLocalFile(str(path)))
        self._effect.setVolume(0.5)

    def set_volume(self, volume: float) -> None:
        """0.0〜1.0"""
        self._effect.setVolume(min(max(volume, 0.0), 1.0))

    def play(self) -> None:
        if self.enabled:
            self._effect.play()
