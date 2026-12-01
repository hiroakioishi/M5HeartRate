"""GUI 以外のモジュールのテスト。"""

from __future__ import annotations

import math
import threading
import time

import pytest
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import ThreadingOSCUDPServer

from m5heartrate.buffer import TimeSeriesBuffer
from m5heartrate.osc_sender import OscSender, OscTarget
from m5heartrate.protocol import Message, parse_line
from m5heartrate.recorder import Recorder, load_csv
from m5heartrate.settings import AppSettings
from m5heartrate.sources import SimulatorSource


# --- protocol --------------------------------------------------------------
def test_parse_raw():
    m = parse_line('{"t":123,"type":"raw","ir":51234,"red":40321}\r\n', 1.0)
    assert m is not None and m.type == "raw" and m.t == 123 and m.ir == 51234 and m.red == 40321


def test_parse_vital_and_beat_and_info():
    m = parse_line(b'{"t":5,"type":"vital","bpm":72.4,"spo2":97,"finger":1}', 1.0)
    assert m.bpm == pytest.approx(72.4) and m.spo2 == 97 and m.finger == 1
    assert parse_line('{"t":6,"type":"beat"}', 1.0).type == "beat"
    info = parse_line('{"t":0,"type":"info","fw":"0.1.0","mode":"serial"}', 1.0)
    assert info.extra == {"fw": "0.1.0", "mode": "serial"}


@pytest.mark.parametrize(
    "line",
    ["", "garbage", "[1,2]", '{"type":"unknown"}', '{"t":1,"type":"raw","ir":1}', '{"t":"x","type":"beat"}',
     '{"t":1,"type":"vital"}', '{"t":1,"type":"raw", "ir":'],
)
def test_parse_invalid(line):
    assert parse_line(line, 1.0) is None


# --- buffer ----------------------------------------------------------------
def test_buffer_wraps_and_slices():
    buf = TimeSeriesBuffer(5, columns=2)
    for i in range(8):
        buf.append(float(i), i * 10, i * 100)
    t, v = buf.ordered()
    assert list(t) == [3, 4, 5, 6, 7]
    assert list(v[:, 1]) == [300, 400, 500, 600, 700]
    t, _ = buf.since(5.0)
    assert list(t) == [5, 6, 7]


# --- recorder --------------------------------------------------------------
def test_recorder_roundtrip(tmp_path):
    rec = Recorder()
    rec.add(Message("raw", 0, time.time(), ir=1, red=2))  # 記録前は無視
    rec.start()
    now = time.time()
    rec.add(Message("raw", 10, now, ir=100, red=200))
    rec.add(Message("vital", 20, now + 0.5, bpm=70.5, spo2=98, finger=1))
    rec.add(Message("beat", 30, now + 0.6))
    rec.add(Message("info", 0, now + 0.7))  # info は記録しない
    rec.stop()
    assert rec.sample_count == 3

    path = rec.save_csv(tmp_path / "sub" / "rec.csv")
    loaded = load_csv(path)
    assert [m.type for m in loaded] == ["raw", "vital", "beat"]
    assert loaded[0].ir == 100 and loaded[0].red == 200 and loaded[0].bpm is None
    assert loaded[1].bpm == pytest.approx(70.5) and loaded[1].spo2 == 98
    assert loaded[0].pc_time == pytest.approx(now, abs=0.002)


# --- settings --------------------------------------------------------------
def test_settings_roundtrip(tmp_path):
    s = AppSettings()
    s.source = "udp"
    s.udp_port = 12345
    s.values["ir"].osc = False
    s.values["bpm"].address = "/my/bpm"
    s.osc_targets = [OscTarget("10.0.0.2", 7000, False)]
    path = tmp_path / "settings.json"
    s.save(path)

    loaded = AppSettings.load(path)
    assert loaded.source == "udp" and loaded.udp_port == 12345
    assert loaded.values["ir"].osc is False and loaded.values["bpm"].address == "/my/bpm"
    assert loaded.osc_targets == [OscTarget("10.0.0.2", 7000, False)]


def test_settings_broken_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{broken", encoding="utf-8")
    assert AppSettings.load(path).source == "serial"


# --- OSC -------------------------------------------------------------------
@pytest.fixture
def osc_server():
    received: list[tuple[str, tuple]] = []
    dispatcher = Dispatcher()
    dispatcher.set_default_handler(lambda addr, *args: received.append((addr, args)))
    server = ThreadingOSCUDPServer(("127.0.0.1", 0), dispatcher)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], received
    server.shutdown()


def _wait_for(cond, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_osc_sender_sends_enabled_values(osc_server):
    port, received = osc_server
    sender = OscSender()
    sender.set_targets([OscTarget("127.0.0.1", port, True), OscTarget("127.0.0.1", port + 1, False)])
    sender.enabled["spo2"] = False
    sender.addresses["bpm"] = "/custom/bpm"
    sender.raw_max_hz = 0

    sender.handle(Message("vital", 0, 0.0, bpm=72.0, spo2=97, finger=1))
    sender.handle(Message("beat", 0, 0.0))
    sender.handle(Message("raw", 0, 0.0, ir=500, red=400))

    assert _wait_for(lambda: len(received) >= 5)
    got = dict(received)
    assert got["/custom/bpm"] == (72.0,)
    assert "/heart/spo2" not in got
    assert got["/heart/finger"] == (1,)
    assert got["/heart/beat"] == (1,)
    assert got["/heart/ir"] == (500,) and got["/heart/red"] == (400,)


def test_osc_raw_rate_limit(osc_server):
    port, received = osc_server
    sender = OscSender()
    sender.set_targets([OscTarget("127.0.0.1", port)])
    sender.raw_max_hz = 10  # 0.1 秒に 1 回
    for _ in range(20):
        sender.handle(Message("raw", 0, 0.0, ir=1, red=2))
    time.sleep(0.2)
    assert sum(1 for addr, _ in received if addr == "/heart/ir") == 1


# --- beep ------------------------------------------------------------------
def test_beep_wav():
    import io
    import wave

    from m5heartrate.beeper import BEEP_DURATION_S, make_beep_samples, make_beep_wav

    n = int(8000 * BEEP_DURATION_S)
    with wave.open(io.BytesIO(make_beep_wav(rate=8000))) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 8000
        assert w.getnframes() == n

    s = make_beep_samples(48000)
    # フェードにより先頭は無音、末尾もほぼ無音（プツッというノイズを出さない）
    assert s[0] == 0 and abs(s[-1]) < 0.01
    assert 0.9 < abs(s).max() <= 1.0
    # フェード部分で急な段差がない
    assert abs(float(s[1]) - float(s[0])) < 0.01


def test_settings_beep_roundtrip(tmp_path):
    s = AppSettings()
    s.beep_enabled = False
    s.beep_volume = 80
    s.save(tmp_path / "s.json")
    loaded = AppSettings.load(tmp_path / "s.json")
    assert loaded.beep_enabled is False and loaded.beep_volume == 80


# --- simulator -------------------------------------------------------------
def test_simulator_produces_all_types():
    messages: list[Message] = []
    statuses: list[str] = []
    sim = SimulatorSource(messages.append, lambda kind, _d: statuses.append(kind), base_bpm=120)
    sim.start()
    time.sleep(1.3)
    sim.stop()
    types = {m.type for m in messages}
    assert {"info", "raw", "beat", "vital"} <= types
    assert statuses[0] == "connected" and statuses[-1] == "disconnected"
    vital = next(m for m in messages if m.type == "vital")
    assert 45 <= vital.bpm <= 150 and not math.isnan(vital.bpm)
    assert sim.invalid_lines == 0
