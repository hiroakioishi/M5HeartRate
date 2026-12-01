"""拍動時の「ピッ」音。

短いサイン波の WAV を一時フォルダへ生成して非同期再生する（GUI スレッドをブロックしない）。
- Windows: winsound.PlaySound（OS 標準の再生）。QSoundEffect は Windows で短い音が
  「ポポッ」と崩れて聞こえることがあったため使わない。winsound には音量指定が無いので、
  音量は WAV の振幅に焼き込み、音量変更時に WAV を作り直す。
- その他の OS: QSoundEffect。
"""

from __future__ import annotations

import io
import itertools
import logging
import math
import struct
import sys
import tempfile
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    import winsound
else:
    from PySide6.QtMultimedia import QSoundEffect

log = logging.getLogger(__name__)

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
    MAX_AMPLITUDE = 0.9

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.enabled = True
        self._volume = 0.5
        self._tmpdir = tempfile.TemporaryDirectory(prefix="m5heartrate_", ignore_cleanup_errors=True)
        self._serial = itertools.count()
        self._path: Path | None = None

        if IS_WINDOWS:
            # 音量スライダー操作中に WAV を作り直し続けないよう、少し待ってから反映
            self._regen_timer = QTimer(self, singleShot=True, interval=150, timeout=self._write_wav)
            self._write_wav()
        else:
            self._path = Path(self._tmpdir.name) / "beep.wav"
            self._path.write_bytes(make_beep_wav(amplitude=self.MAX_AMPLITUDE))
            self._effect = QSoundEffect(self)
            self._effect.setSource(QUrl.fromLocalFile(str(self._path)))
            self._effect.setVolume(self._volume)

    def _write_wav(self) -> None:
        # 再生中のファイルを上書きしないよう、毎回別名で書き出して古いものを消す
        old = self._path
        path = Path(self._tmpdir.name) / f"beep_{next(self._serial)}.wav"
        path.write_bytes(make_beep_wav(amplitude=self.MAX_AMPLITUDE * self._volume))
        self._path = path
        if old is not None:
            try:
                old.unlink()
            except OSError:
                pass  # 再生中などで消せなければ終了時にまとめて削除される

    def set_volume(self, volume: float) -> None:
        """0.0〜1.0"""
        self._volume = min(max(volume, 0.0), 1.0)
        if IS_WINDOWS:
            self._regen_timer.start()
        else:
            self._effect.setVolume(self._volume)

    def play(self, force: bool = False) -> None:
        """拍動時に呼ぶ。force=True なら OFF でも鳴らす（試聴用）。"""
        if not (self.enabled or force):
            return
        if IS_WINDOWS:
            if self._regen_timer.isActive():  # 音量変更の反映待ちなら先に反映
                self._regen_timer.stop()
                self._write_wav()
            try:
                winsound.PlaySound(
                    str(self._path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
                )
            except RuntimeError as e:
                log.warning("ビープを再生できません: %s", e)
        else:
            self._effect.play()
