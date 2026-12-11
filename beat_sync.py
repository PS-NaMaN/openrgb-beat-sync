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

import colorsys, logging, logging.handlers, random, select, socket, struct, sys, threading, time, warnings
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
KEEPALIVE = 1.0                            # resend an unchanged colour at least this often (s)

# Log file next to the script, so a silent stop (pythonw has no console) leaves a trace.
# By default only warnings, errors and crashes are written: nothing touches the disk during
# normal running (the file is not even created until something goes wrong). The detailed
# log (start-up, devices, reconnects) is opt-in via set_detailed_log(). Size is capped.
logger = logging.getLogger("beat_sync")
if not logger.handlers:
    try:
        _h = logging.handlers.RotatingFileHandler(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "beat_sync.log"),
            maxBytes=256 * 1024, backupCount=1, encoding="utf-8", delay=True)
        _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(_h)
    except OSError:
        pass
    logger.setLevel(logging.WARNING)
    logger.propagate = False


def set_detailed_log(on):
    logger.setLevel(logging.INFO if on else logging.WARNING)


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


def static_rgb(hue):
    """Solid, full-brightness version of a hue."""
    return tuple(int(255 * c) for c in colorsys.hsv_to_rgb(hue, 1.0, 1.0))


def set_lights(r, g, b, excluded=(), gains=None):
    """One-shot: set every enabled OpenRGB device to a colour (used for 'Lights off' while stopped)."""
    rgb = OpenRGB()
    try:
        rgb.connect()
        rgb.set_all(r, g, b, excluded, gains)
        time.sleep(0.2)                      # let the server flush before we disconnect
    finally:
        rgb.close()


def scale_rgb(r, g, b, gain):
    """Brighten/dim a colour without changing its hue: if a channel would clip,
    the whole colour is scaled down together instead."""
    if gain == 1.0:
        return r, g, b
    r, g, b = r * gain, g * gain, b * gain
    peak = max(r, g, b)
    if peak > 255:
        k = 255 / peak
        r, g, b = r * k, g * k, b * k
    return int(round(r)), int(round(g)), int(round(b))


# ---------------------------------------------------------------- OpenRGB SDK client
class OpenRGB:
    PROTO = 3

    def __init__(self):
        self.s = None
        self.devices = []          # [(index, led_count, name)]
        self.in_direct = set()     # device indexes already switched to Direct mode
        self.list_changed = False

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
        self._recv_reply(40)
        self.s.sendall(self._pkt(0, 0))
        d = self._recv_reply(0)
        count = struct.unpack("<I", d[:4])[0]
        self.devices = []
        self.in_direct = set()
        for i in range(count):
            self.s.sendall(self._pkt(i, 1, struct.pack("<I", self.PROTO)))
            name, leds = self._parse(self._recv_reply(1))
            if leds:
                self.devices.append((i, leds, name))
        self.list_changed = False
        if not self.devices:
            raise ConnectionError("no RGB devices found in OpenRGB")

    def _recv_reply(self, want_pid):
        """Read until the reply we asked for; note device-list-changed notifications on the way."""
        while True:
            pid, d = self._recv()
            if pid == 100:                       # NET_PACKET_ID_DEVICE_LIST_UPDATED
                self.list_changed = True
                continue
            if pid == want_pid:
                return d

    def poll(self):
        """Non-blocking: True if OpenRGB reported that its device list changed (e.g. a rescan)."""
        while select.select([self.s], [], [], 0)[0]:
            pid, _ = self._recv()
            if pid == 100:
                self.list_changed = True
        return self.list_changed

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

    def set_all(self, r, g, b, excluded=(), gains=None):
        """Send one colour to every enabled device. Excluded devices are left as they are.
        `gains` maps device name -> brightness multiplier, to match LEDs that run dimmer."""
        for i, n, name in self.devices:
            if name in excluded:
                self.in_direct.discard(i)
                continue
            if i not in self.in_direct:
                self.s.sendall(self._pkt(i, 1100))      # switch to Direct mode first
                self.in_direct.add(i)
            px = bytes([*scale_rgb(r, g, b, (gains or {}).get(name, 1.0)), 0])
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
        self._ui_log = log
        self.stop_event = threading.Event()
        self.excluded = set()      # device names to leave alone (set live by a UI)
        self.gains = {}            # device name -> brightness multiplier (set live by a UI)
        # live status for a UI
        self.status = "starting"
        self.rgb = (0, 0, 0)
        self.bpm = 0
        self.beat_time = 0.0
        self.level = 0.0
        self.controlled = []
        self.device_names = []     # every OpenRGB device with LEDs, in OpenRGB's order
        self.end_mode = "keep"
        self.hue = 0.0

    def log(self, msg, level=logging.INFO):
        logger.log(level, msg)
        try:
            self._ui_log(msg)
        except Exception:
            pass

    def stop(self, end="keep"):
        """Stop the effect. end: 'keep' = leave the last frame, 'static' = hold the current
        colour at full brightness, 'off' = turn the lights off."""
        self.end_mode = end
        self.stop_event.set()

    def _connect(self, rgb):
        while not self.stop_event.is_set():
            try:
                self.status = "connecting to OpenRGB"
                rgb.connect()
                self.device_names = [n for _, _, n in rgb.devices]
                self.controlled = [f"{n} ({c} LEDs)" for _, c, n in rgb.devices]
                self.log("devices: " + ", ".join(self.controlled))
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
            logger.exception("engine stopped with an error")
            self.log(self.status, logging.ERROR)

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
        sent_rgb, sent_excl, last_real_send, last_poll = None, None, 0.0, 0.0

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
                self.hue = hue

                if now - last_send >= frame_dt:
                    try:
                        if now - last_poll > 1.0:                 # new/removed devices (e.g. OpenRGB rescan)?
                            last_poll = now
                            if rgb.poll():
                                self.log("OpenRGB device list changed, reconnecting")
                                if not self._connect(rgb):
                                    break
                                sent_rgb = None
                        excl = (frozenset(self.excluded), tuple(sorted(self.gains.items())))
                        # Only send when something changed (slow I2C devices such as GPUs
                        # benefit), plus a keep-alive so nothing else can leave a stale colour.
                        if (r, g, b) != sent_rgb or excl != sent_excl or now - last_real_send >= KEEPALIVE:
                            rgb.set_all(r, g, b, excl[0], dict(excl[1]))
                            sent_rgb, sent_excl, last_real_send = (r, g, b), excl, now
                    except Exception as ex:
                        self.log(f"lost OpenRGB connection ({ex}), reconnecting", logging.WARNING)
                        if not self._connect(rgb):
                            break
                        sent_rgb = None
                    last_send = now
        try:
            if self.end_mode == "off":
                rgb.set_all(0, 0, 0, frozenset(self.excluded))
                self.rgb = (0, 0, 0)
            elif self.end_mode == "static":
                r, g, b = static_rgb(self.hue)
                rgb.set_all(r, g, b, frozenset(self.excluded), dict(self.gains))
                self.rgb = (r, g, b)
            if self.end_mode in ("off", "static"):
                time.sleep(0.15)                 # let the server apply it before we disconnect
        except Exception as ex:
            self.log(f"could not apply final colour ({ex})", logging.WARNING)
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
