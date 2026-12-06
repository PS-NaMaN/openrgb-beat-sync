"""
OpenRGB Beat Sync - bass-driven lighting engine for OpenRGB.

  * New vivid colour on every bass / dhol / kick hit
  * Flash to full brightness on the hit, then fade to a soft glow
  * Brightness follows bass loudness; auto-adjusts to each song's volume
  * Gentle slow breathing when nothing is playing

Needs the OpenRGB service (or OpenRGB app with SDK server) on 127.0.0.1:6742.
Stop any OpenRGB Effects-plugin effect first, or the two will fight.

GUI:  beat_sync_ui.pyw
CLI:  beat_sync.py [--debug]
"""
import os
# numpy's BLAS would start one idle worker thread per CPU core and reserve hundreds of MB;
# Beat Sync only uses numpy's FFT (pocketfft, not BLAS), so one thread loses nothing.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import colorsys, random, socket, struct, sys, threading, time, warnings
import numpy as np
import soundcard as sc

DEFAULTS = {
    "min_brightness": 0.15,   # glow level between beats (0..1)
    "fade_per_sec":   2.2,    # how fast it dims after a hit (higher = snappier)
    "bass_low_hz":    40,     # bass band used for beat detection
    "bass_high_hz":   150,
    "sensitivity":    1.45,   # beat must be this many x the recent average (lower = more beats)
    "min_beat_gap":   0.27,   # seconds; ignores hits closer than this (~220 BPM max)
    "hue_jump_min":   0.17,   # how far the colour moves on each beat (fraction of colour wheel)
    "hue_jump_max":   0.42,
    "gamma":          2.0,    # makes the dim parts look properly dim on LEDs
    "idle_cycle_speed": 0.05, # silence: rainbow cycle speed (colour-wheel turns per second, 0 = off)
    "idle_brightness":  0.35, # silence: peak of the slow breathing
    "idle_breath_speed": 1.2, # silence: breathing speed
}
FPS = 50
HOST, PORT = "127.0.0.1", 6742
RATE, HOP, WIN = 48000, 960, 2048          # 20 ms hops, ~43 ms FFT window
warnings.filterwarnings("ignore")          # soundcard "data discontinuity" noise


# ---------------------------------------------------------------- audio devices
def list_devices():
    """[(label, kind, id)] - speakers are captured via loopback."""
    out = []
    default = sc.default_speaker()
    for s in sc.all_speakers():
        tag = " (default)" if s.id == default.id else ""
        out.append((f"Output: {s.name}{tag}", "loopback", s.id))
    for m in sc.all_microphones(include_loopback=False):
        out.append((f"Input: {m.name}", "input", m.id))
    return out


def open_device(kind, dev_id):
    if kind == "input":
        return sc.get_microphone(dev_id)
    if dev_id is None:
        dev_id = sc.default_speaker().id
    return sc.get_microphone(dev_id, include_loopback=True)


# ---------------------------------------------------------------- OpenRGB SDK client
class OpenRGB:
    PROTO = 3

    def __init__(self):
        self.s = None
        self.devices = []          # [(index, led_count, name)]

    def _pkt(self, dev, pid, data=b""):
        return b"ORGB" + struct.pack("<III", dev, pid, len(data)) + data

    def _rx(self, n):
        b = b""
        while len(b) < n:
            c = self.s.recv(n - len(b))
            if not c:
                raise ConnectionError("server closed")
            b += c
        return b

    def _recv(self):
        _, dev, pid, size = struct.unpack("<4sIII", self._rx(16))
        return pid, self._rx(size)

    def connect(self):
        self.close()
        self.s = socket.create_connection((HOST, PORT), timeout=5)
        self.s.sendall(self._pkt(0, 50, b"Beat Sync\x00"))
        self.s.sendall(self._pkt(0, 40, struct.pack("<I", self.PROTO)))
        self._recv()
        self.s.sendall(self._pkt(0, 0))
        _, d = self._recv()
        count = struct.unpack("<I", d[:4])[0]
        self.devices = []
        for i in range(count):
            self.s.sendall(self._pkt(i, 1, struct.pack("<I", self.PROTO)))
            _, d = self._recv()
            name, leds = self._parse(d)
            if leds:
                self.devices.append((i, leds, name))
                self.s.sendall(self._pkt(i, 1100))      # switch to Direct mode
        if not self.devices:
            raise ConnectionError("no RGB devices found in OpenRGB")

    @staticmethod
    def _parse(d):
        o = 8
        def s():
            nonlocal o
            n = struct.unpack_from("<H", d, o)[0]; o += 2
            v = d[o:o + n].rstrip(b"\x00").decode(errors="replace"); o += n
            return v
        name = s(); s(); s(); s(); s(); s()
        nmodes = struct.unpack_from("<H", d, o)[0]; o += 2 + 4
        for _ in range(nmodes):
            s(); o += 4 * 12
            nc = struct.unpack_from("<H", d, o)[0]; o += 2 + 4 * nc
        nz = struct.unpack_from("<H", d, o)[0]; o += 2
        total = 0
        for _ in range(nz):
            s(); o += 4 * 3
            total += struct.unpack_from("<I", d, o)[0]; o += 4
            ml = struct.unpack_from("<H", d, o)[0]; o += 2 + ml
        return name, total

    def set_all(self, r, g, b):
        px = bytes([r, g, b, 0])
        for i, n, _ in self.devices:
            body = struct.pack("<H", n) + px * n
            self.s.sendall(self._pkt(i, 1050, struct.pack("<I", 4 + len(body)) + body))

    def close(self):
        if self.s:
            try: self.s.close()
            except Exception: pass
        self.s = None


# ---------------------------------------------------------------- beat analysis
class BeatTracker:
    def __init__(self):
        self.freqs = np.fft.rfftfreq(WIN, 1 / RATE)
        self.window = np.hanning(WIN).astype(np.float32)
        self.buf = np.zeros(WIN, np.float32)
        self.hist = []                 # recent bass energies (~0.8 s)
        self.peak = 1e-6               # auto-gain reference
        self.last_beat = 0.0
        self.prev = 0.0

    def feed(self, mono, now, cfg):
        self.buf = np.concatenate([self.buf[len(mono):], mono])
        spec = np.abs(np.fft.rfft(self.buf * self.window))
        band = (self.freqs >= cfg["bass_low_hz"]) & (self.freqs <= cfg["bass_high_hz"])
        e = float(np.sum(spec[band] ** 2))
        rms = float(np.sqrt(np.mean(mono ** 2)))

        self.hist.append(e)
        if len(self.hist) > 40:
            self.hist.pop(0)
        avg = float(np.mean(self.hist)) + 1e-9

        self.peak = max(e, self.peak * 0.9993)          # slow auto-gain (~25 s memory)
        level = min(1.0, (e / self.peak) ** 0.5)

        rising = e > self.prev * 1.08
        self.prev = e
        beat = (e > avg * cfg["sensitivity"] and rising and level > 0.25
                and now - self.last_beat > cfg["min_beat_gap"] and rms > 0.003)
        if beat:
            self.last_beat = now
        return beat, level, rms


# ---------------------------------------------------------------- engine
class Engine(threading.Thread):
    """Runs capture + analysis + LED output. `settings` is read live every frame."""

    def __init__(self, settings, device=("loopback", None), log=print):
        super().__init__(daemon=True)
        self.settings = settings
        self.device = device
        self.log = log
        self.stop_event = threading.Event()
        # live status for a UI
        self.status = "starting"
        self.rgb = (0, 0, 0)
        self.bpm = 0
        self.beat_time = 0.0
        self.level = 0.0
        self.controlled = []

    def stop(self):
        self.stop_event.set()

    def _connect(self, rgb):
        while not self.stop_event.is_set():
            try:
                self.status = "connecting to OpenRGB"
                rgb.connect()
                self.controlled = [f"{n} ({c} LEDs)" for _, c, n in rgb.devices]
                self.log("controlling: " + ", ".join(self.controlled))
                return True
            except Exception as ex:
                self.status = f"OpenRGB not ready ({ex}) - retrying"
                self.stop_event.wait(3)
        return False

    def run(self):
        try:
            self._run()
        except Exception as ex:
            self.status = f"error: {ex}"
            self.log(self.status)

    def _run(self):
        mic = open_device(*self.device)
        self.log(f"listening to: {mic.name}")
        rgb = OpenRGB()
        if not self._connect(rgb):
            return
        tracker = BeatTracker()
        hue, env, silent_since = random.random(), 0.0, time.time()
        beat_times = []
        frame_dt, last_send = 1.0 / FPS, 0.0

        with mic.recorder(samplerate=RATE, channels=2, blocksize=HOP) as rec:
            self.status = "running"
            last = time.time()
            while not self.stop_event.is_set():
                cfg = self.settings
                data = rec.record(numframes=HOP)
                now = time.time(); dt = now - last; last = now
                mono = data.mean(axis=1).astype(np.float32) if data.ndim > 1 else data.astype(np.float32)
                beat, level, rms = tracker.feed(mono, now, cfg)
                self.level = level

                if beat:
                    lo, hi = sorted((cfg["hue_jump_min"], cfg["hue_jump_max"]))
                    hue = (hue + random.uniform(lo, hi)) % 1.0
                    env = 1.0
                    self.beat_time = now
                    beat_times.append(now)
                else:
                    env = max(level * 0.85, env - cfg["fade_per_sec"] * dt)
                beat_times = [t for t in beat_times if now - t < 6]
                self.bpm = int(len(beat_times) * 10)

                if rms < 0.002:                                   # silence -> slow breathing
                    if now - silent_since > 2:
                        env = (0.5 + 0.5 * np.sin(now * cfg["idle_breath_speed"])) * cfg["idle_brightness"]
                        hue = (hue + cfg["idle_cycle_speed"] * dt) % 1.0      # slow rainbow cycle
                        self.status = "running (silence)"
                else:
                    silent_since = now
                    self.status = "running"

                mb = cfg["min_brightness"]
                bright = (mb + (1 - mb) * max(0.0, min(1.0, env))) ** cfg["gamma"]
                r, g, b = (int(255 * c * bright) for c in colorsys.hsv_to_rgb(hue, 1.0, 1.0))
                self.rgb = (r, g, b)

                if now - last_send >= frame_dt:
                    try:
                        rgb.set_all(r, g, b)
                    except Exception:
                        self.log("lost OpenRGB connection, reconnecting")
                        if not self._connect(rgb):
                            break
                    last_send = now
        rgb.close()
        self.status = "stopped"


def main():
    debug = "--debug" in sys.argv
    eng = Engine(dict(DEFAULTS))
    eng.start()
    print("Running - press Ctrl+C to stop.")
    last_beat = 0
    try:
        while eng.is_alive():
            time.sleep(0.05)
            if debug and eng.beat_time != last_beat:
                last_beat = eng.beat_time
                print(f"  beat  ~{eng.bpm} bpm  rgb={eng.rgb}")
    except KeyboardInterrupt:
        eng.stop(); eng.join(2)
        print("Stopped.")


if __name__ == "__main__":
    main()
