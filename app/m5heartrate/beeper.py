"""拍動時の「ピッ」音。

音声出力ストリーム（sounddevice / PortAudio）を起動中ずっと開いたままにし、
普段は無音を流して、拍動時だけビープ波形を混ぜる。

経緯: QSoundEffect や winsound は再生のたびにオーディオデバイスを開閉するため、
開始・終了時に「プツッ」というノイズが出た（QSoundEffect では「ポポッ」と重なって聞こえた）。
ストリームを開きっぱなしにすることでデバイス開閉ノイズを避けている。
"""

from __future__ import annotations

import io
import logging
import math
import threading
import wave

import numpy as np

log = logging.getLogger(__name__)

BEEP_FREQ_HZ = 1000.0
BEEP_DURATION_S = 0.06
BEEP_FADE_S = 0.008
MAX_AMPLITUDE = 0.8


def make_beep_samples(
    rate: int,
    freq: float = BEEP_FREQ_HZ,
    duration: float = BEEP_DURATION_S,
    fade: float = BEEP_FADE_S,
) -> np.ndarray:
    """振幅 1.0 のビープ波形（float32）。前後を Hann 窓の半分でなめらかにフェードする。"""
    n = int(rate * duration)
    t = np.arange(n) / rate
    wave_ = np.sin(2 * math.pi * freq * t)
    nf = max(1, min(int(rate * fade), n // 2))
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(nf) / nf)  # 0 → 1
    env = np.ones(n)
    env[:nf] = ramp
    env[n - nf :] = ramp[::-1]
    return (wave_ * env).astype(np.float32)


def make_beep_wav(rate: int = 44100, amplitude: float = 0.6) -> bytes:
    """ビープを 16bit モノラル WAV にしたもの（テスト・書き出し用）。"""
    pcm = (make_beep_samples(rate) * amplitude * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class Beeper:
    def __init__(self) -> None:
        self.enabled = True
        self._volume = 0.5
        self._lock = threading.Lock()
        self._pos: int | None = None  # 再生中の位置（None = 無音）
        self._stream = None
        self._samples = np.zeros(0, dtype=np.float32)
        try:
            import sounddevice as sd

            rate = int(sd.query_devices(kind="output")["default_samplerate"])
            self._samples = make_beep_samples(rate)
            self._stream = sd.OutputStream(
                samplerate=rate, channels=1, dtype="float32", latency="low", callback=self._callback
            )
            self._stream.start()
        except Exception as e:  # noqa: BLE001 - 出力デバイスが無くてもアプリは動かす
            log.warning("音声出力を開けませんでした（拍動音なし）: %s", e)
            self._stream = None

    @property
    def available(self) -> bool:
        return self._stream is not None

    def _callback(self, outdata, frames, _time, _status) -> None:
        # PortAudio のスレッドから呼ばれる
        outdata.fill(0)
        with self._lock:
            pos = self._pos
            if pos is None:
                return
            chunk = self._samples[pos : pos + frames]
            outdata[: len(chunk), 0] = chunk * (MAX_AMPLITUDE * self._volume)
            pos += len(chunk)
            self._pos = pos if pos < len(self._samples) else None

    def set_volume(self, volume: float) -> None:
        """0.0〜1.0"""
        with self._lock:
            self._volume = min(max(volume, 0.0), 1.0)

    def play(self, force: bool = False) -> None:
        """拍動時に呼ぶ。force=True なら OFF でも鳴らす（試聴用）。"""
        if not (self.enabled or force) or self._stream is None:
            return
        with self._lock:
            # 再生途中で次が来た場合（通常ありえない間隔）は途中から頭に戻さず無視してノイズを防ぐ
            if self._pos is None:
                self._pos = 0

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None
