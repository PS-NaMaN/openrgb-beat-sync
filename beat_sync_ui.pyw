"""OpenRGB Beat Sync - settings window."""
import json, os, queue, site, subprocess, sys, threading, time, tkinter as tk
from tkinter import ttk

_HERE = os.path.dirname(os.path.abspath(__file__))
# Shortcuts start the real pythonw.exe directly (no venv launcher process), so add the
# venv's packages ourselves when we are not already running inside it.
_VENV_SITE = os.path.join(_HERE, ".venv", "Lib", "site-packages")
if os.path.isdir(_VENV_SITE) and os.path.normcase(sys.prefix) != os.path.normcase(os.path.join(_HERE, ".venv")):
    site.addsitedir(_VENV_SITE)
    sys.path.remove(_VENV_SITE)
    sys.path.insert(0, _VENV_SITE)          # venv packages win over the base install
sys.path.insert(0, _HERE)
import beat_sync as bs

try:                                   # system tray support (optional)
    import pystray
    from PIL import Image, ImageDraw
except Exception:
    pystray = None


def app_icon_path():
    try:
        from make_icon import ensure_icon
        return ensure_icon()
    except Exception:
        return None


def tray_image(size=64):
    """App icon for the tray (falls back to a drawn colour wheel)."""
    png = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
    if os.path.exists(png):
        return Image.open(png).resize((size, size), Image.LANCZOS)
    import colorsys
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    steps = 36
    for i in range(steps):
        r, g, b = (int(255 * c) for c in colorsys.hsv_to_rgb(i / steps, 1, 1))
        d.pieslice([2, 2, size - 2, size - 2], i * 360 / steps - 90, (i + 1) * 360 / steps - 90 + 1, fill=(r, g, b, 255))
    m = size // 4
    d.ellipse([m, m, size - m, size - m], fill=(22, 24, 29, 255))
    return img

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")

# key, label, min, max, step, hint
SLIDERS = [
    ("sensitivity",    "Beat sensitivity",          1.10, 2.20, 0.01, "lower = reacts to more beats"),
    ("min_beat_gap",   "Min time between beats (s)", 0.12, 0.60, 0.01, "stops double-triggers on fast drums"),
    ("min_brightness", "Glow between beats",        0.00, 0.60, 0.01, "0 = full blackout between hits"),
    ("fade_per_sec",   "Fade speed",                0.50, 6.00, 0.05, "higher = snappier flashes"),
    ("hue_jump_min",   "Colour jump - smallest",    0.02, 0.50, 0.01, "how different the next colour is"),
    ("hue_jump_max",   "Colour jump - largest",     0.02, 0.50, 0.01, ""),
    ("bass_low_hz",    "Bass range - low (Hz)",     20,   120,  1,    "40-150 suits dhol / kick drums"),
    ("bass_high_hz",   "Bass range - high (Hz)",    60,   400,  1,    ""),
    ("gamma",          "Dimming curve",             1.00, 3.00, 0.05, "higher = darker dim parts"),
    (None, "When no sound is playing", 0, 0, 0, ""),
    ("idle_cycle_speed",  "Rainbow cycle speed",    0.00, 0.30, 0.01, "0 = off; 0.05 = full rainbow every 20 s"),
    ("idle_brightness",   "Breathing brightness",   0.05, 1.00, 0.01, ""),
    ("idle_breath_speed", "Breathing speed",        0.20, 4.00, 0.05, "higher = faster breathing"),
]

BG, PANEL, FG, MUTED, ACCENT = "#16181d", "#20232a", "#e8e8ea", "#9a9ca3", "#7c5cff"


APP_DEFAULTS = {"start_with_windows": False, "start_minimized": True, "autostart_lights": True,
                "detailed_log": False}
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                           "OpenRGB Beat Sync.lnk")


def load_settings():
    s = dict(bs.DEFAULTS)
    app = dict(APP_DEFAULTS)
    dev = None
    excluded = []
    try:
        with open(SETTINGS_FILE) as f:
            saved = json.load(f)
        s.update({k: v for k, v in saved.get("settings", {}).items() if k in s})
        app.update({k: v for k, v in saved.get("app", {}).items() if k in app})
        dev = saved.get("device")
        excluded = list(saved.get("excluded_devices", []))
        gains = {k: float(v) for k, v in saved.get("device_brightness", {}).items()}
    except Exception:
        gains = {}
    app["start_with_windows"] = os.path.exists(STARTUP_LNK)
    return s, app, dev, excluded, gains


def pythonw_path():
    """The base interpreter's pythonw.exe (skips the venv launcher, which is an extra process)."""
    for base in (sys.base_prefix, os.path.dirname(sys.executable)):
        cand = os.path.join(base, "pythonw.exe")
        if os.path.exists(cand):
            return cand
    return sys.executable


def set_startup(enabled):
    """Create/remove a shortcut in the user's Startup folder (runs at sign-in, minimized)."""
    if not enabled:
        if os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
        return
    script = os.path.abspath(__file__)
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        "$s.TargetPath=$env:TGT;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:WD;"
        "$s.Description='OpenRGB Beat Sync';if($env:ICO){$s.IconLocation=$env:ICO};$s.Save()"
    )
    env = dict(os.environ, LNK=STARTUP_LNK, TGT=pythonw_path(), ARGS=f'"{script}" --startup', WD=HERE,
               ICO=app_icon_path() or "")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)


class App:
    def __init__(self, root):
        self.root = root
        self.settings, self.app_opts, self.saved_device, excluded, self.gains = load_settings()
        bs.set_detailed_log(self.app_opts["detailed_log"])
        self.excluded = set(excluded)      # OpenRGB device names Beat Sync leaves alone
        self.dev_checks = {}               # name -> BooleanVar
        self.shown_devices = []
        self.restart_at = 0.0              # auto-restart time after an engine error
        self.engine = None
        self.devices = []
        self.vars = {}
        self.save_job = None

        root.title("OpenRGB Beat Sync")
        ico = app_icon_path()
        if ico:
            try: root.iconbitmap(default=ico)        # window + taskbar icon
            except Exception: pass
        root.configure(bg=BG)
        root.minsize(520, 0)
        st = ttk.Style(root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL)
        st.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 10))
        st.configure("Muted.TLabel", foreground=MUTED, font=("Segoe UI", 8))
        st.configure("Head.TLabel", font=("Segoe UI Semibold", 11))
        st.configure("Val.TLabel", font=("Consolas", 10), foreground=FG)
        st.configure("TButton", background=PANEL, foreground=FG, padding=(12, 6), borderwidth=0)
        st.map("TButton", background=[("active", "#2c3038")])
        st.configure("Accent.TButton", background=ACCENT, foreground="white")
        st.map("Accent.TButton", background=[("active", "#6a4cf0")])
        st.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG)
        st.configure("Horizontal.TScale", background=BG, troughcolor=PANEL)

        pad = {"padx": 14}
        frm = ttk.Frame(root); frm.pack(fill="both", expand=True, pady=12)
        frm.columnconfigure(1, weight=1)

        # --- live preview row
        top = ttk.Frame(frm); top.grid(row=0, column=0, columnspan=3, sticky="ew", **pad)
        self.swatch = tk.Canvas(top, width=64, height=64, bg=BG, highlightthickness=0)
        self.swatch.pack(side="left")
        self.sw_rect = self.swatch.create_rectangle(4, 4, 60, 60, fill="#000000", outline="#333")
        info = ttk.Frame(top); info.pack(side="left", padx=12, fill="x", expand=True)
        self.status_lbl = ttk.Label(info, text="Stopped", style="Head.TLabel"); self.status_lbl.pack(anchor="w")
        self.bpm_lbl = ttk.Label(info, text="", style="Muted.TLabel"); self.bpm_lbl.pack(anchor="w")
        self.dev_lbl = ttk.Label(info, text="", style="Muted.TLabel"); self.dev_lbl.pack(anchor="w")
        btns = ttk.Frame(top); btns.pack(side="right")
        # running: [Static] [Lights off]   stopped: [Start] [Lights off]
        self.start_btn = ttk.Button(btns, text="Start", style="Accent.TButton", command=self.toggle)
        self.start_btn.pack(side="left")
        self.off_btn = ttk.Button(btns, text="Lights off", command=self.lights_off)
        self.off_btn.pack(side="left", padx=(8, 0))

        # --- audio device
        ttk.Label(frm, text="Audio device", style="Head.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(16, 4), **pad)
        drow = ttk.Frame(frm); drow.grid(row=2, column=0, columnspan=3, sticky="ew", **pad)
        self.dev_var = tk.StringVar()
        self.dev_box = ttk.Combobox(drow, textvariable=self.dev_var, state="readonly")
        self.dev_box.pack(side="left", fill="x", expand=True)
        self.dev_box.bind("<<ComboboxSelected>>", lambda e: self.device_changed())
        ttk.Button(drow, text="Refresh", command=self.refresh_devices).pack(side="left", padx=(8, 0))
        ttk.Label(frm, text="Pick the Output you listen on (speakers/headphones) to sync to anything playing on the PC.",
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=3, sticky="w", **pad)

        # --- sliders
        ttk.Label(frm, text="Settings", style="Head.TLabel").grid(row=4, column=0, columnspan=3, sticky="w", pady=(16, 4), **pad)
        r = 5
        for key, label, lo, hi, step, hint in SLIDERS:
            if key is None:
                ttk.Label(frm, text=label, style="Head.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(12, 4), **pad)
                r += 1
                continue
            ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", **pad)
            var = tk.DoubleVar(value=self.settings[key])
            val = ttk.Label(frm, style="Val.TLabel", width=6, anchor="e")
            sc_ = ttk.Scale(frm, from_=lo, to=hi, variable=var,
                            command=lambda v, k=key, s=step, w=val, vv=var: self.slider(k, s, w, vv))
            sc_.grid(row=r, column=1, sticky="ew", padx=(0, 8))
            val.grid(row=r, column=2, sticky="e", padx=(0, 14))
            self.vars[key] = (var, val, step)
            self.show_val(key)
            r += 1
            if hint:
                ttk.Label(frm, text=hint, style="Muted.TLabel").grid(row=r, column=0, columnspan=2, sticky="w", padx=(14, 0), pady=(0, 6))
                r += 1

        st.configure("TCheckbutton", background=BG, foreground=FG, font=("Segoe UI", 10))
        st.map("TCheckbutton", background=[("active", BG)])

        # --- devices (filled in once the engine has connected to OpenRGB)
        ttk.Label(frm, text="Devices", style="Head.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(12, 4), **pad)
        r += 1
        self.dev_frame = ttk.Frame(frm)
        self.dev_frame.grid(row=r, column=0, columnspan=3, sticky="ew", **pad)
        ttk.Label(self.dev_frame, text="Start the lights to list your OpenRGB devices.", style="Muted.TLabel").pack(anchor="w")
        r += 1
        ttk.Label(frm, text="Unticked devices are left alone (keep their own OpenRGB effect). New devices are added automatically.",
                  style="Muted.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", **pad)
        r += 1

        # --- app options
        ttk.Label(frm, text="App", style="Head.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(12, 4), **pad)
        r += 1
        self.opt_vars = {}
        for key, label in [("start_with_windows", "Start with Windows (when you sign in)"),
                           ("start_minimized", "Start minimized to the system tray"),
                           ("autostart_lights", "Start the lights automatically on launch"),
                           ("detailed_log", "Detailed log file, for troubleshooting (errors are always logged)")]:
            v = tk.BooleanVar(value=self.app_opts[key])
            ttk.Checkbutton(frm, text=label, variable=v, command=lambda k=key: self.option_changed(k)) \
                .grid(row=r, column=0, columnspan=3, sticky="w", **pad)
            self.opt_vars[key] = v
            r += 1

        bot = ttk.Frame(frm); bot.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(12, 0), **pad)
        ttk.Button(bot, text="Reset to defaults", command=self.reset).pack(side="left")
        ttk.Label(bot, text="Changes apply instantly and are saved automatically.", style="Muted.TLabel").pack(side="right")

        self.refresh_devices()
        self.cmdq = queue.Queue()
        self.tray = None
        self.setup_tray()
        # minimize and close both send the window to the tray (Quit is in the tray menu)
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray if self.tray else self.quit)
        root.bind("<Unmap>", self.on_unmap)
        self.tick()

    # ---------- system tray
    def setup_tray(self):
        if not pystray:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Show Beat Sync", lambda i, it: self.cmdq.put("show"), default=True),
            pystray.MenuItem(lambda it: "Static colour (stop effect)" if self.engine else "Start lights",
                             lambda i, it: self.cmdq.put("toggle")),
            pystray.MenuItem("Lights off", lambda i, it: self.cmdq.put("off")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda i, it: self.cmdq.put("quit")),
        )
        try:
            self.tray = pystray.Icon("openrgb_beat_sync", tray_image(), "OpenRGB Beat Sync", menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def on_unmap(self, event):
        if self.tray and event.widget is self.root and self.root.state() == "iconic":
            self.root.after(10, self.hide_to_tray)

    def hide_to_tray(self):
        if self.tray:
            self.root.withdraw()
        else:
            self.root.iconify()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    # ---------- settings
    def fmt(self, key, v):
        step = self.vars[key][2]
        return f"{int(round(v))}" if step >= 1 else f"{v:.2f}"

    def show_val(self, key):
        var, lbl, step = self.vars[key]
        lbl.config(text=self.fmt(key, self.settings[key]))

    def slider(self, key, step, lbl, var):
        v = round(float(var.get()) / step) * step
        if step >= 1:
            v = int(v)
        self.settings[key] = v
        if key == "bass_low_hz" and v >= self.settings["bass_high_hz"]:
            self.settings["bass_high_hz"] = v + 10; self.vars["bass_high_hz"][0].set(v + 10); self.show_val("bass_high_hz")
        if key == "bass_high_hz" and v <= self.settings["bass_low_hz"]:
            self.settings["bass_low_hz"] = max(20, v - 10); self.vars["bass_low_hz"][0].set(self.settings["bass_low_hz"]); self.show_val("bass_low_hz")
        lbl.config(text=self.fmt(key, v))
        self.schedule_save()

    def reset(self):
        for k, v in bs.DEFAULTS.items():
            self.settings[k] = v
            self.vars[k][0].set(v)
            self.show_val(k)
        self.schedule_save()

    def option_changed(self, key):
        val = self.opt_vars[key].get()
        if key == "start_with_windows":
            try:
                set_startup(val)
            except Exception as ex:
                self.opt_vars[key].set(not val)
                self.status_lbl.config(text=f"Could not change startup: {ex}")
                return
        self.app_opts[key] = val
        if key == "detailed_log":
            bs.set_detailed_log(val)
        self.save()

    def schedule_save(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(500, self.save)

    def save(self):
        self.save_job = None
        dev = self.current_device()
        data = {"settings": self.settings, "app": self.app_opts, "excluded_devices": sorted(self.excluded),
                "device_brightness": self.gains, "device": {"kind": dev[1], "id": dev[2], "label": dev[0]} if dev else None}
        try:
            with open(SETTINGS_FILE, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    # ---------- devices
    def refresh_devices(self):
        try:
            self.devices = bs.list_devices()
        except Exception as ex:
            self.devices = []
            self.status_lbl.config(text=f"Audio error: {ex}")
        labels = [d[0] for d in self.devices]
        self.dev_box["values"] = labels
        want = self.saved_device or {}
        strip = lambda s: (s or "").replace(" (default)", "")

        def find(pred):
            return next((i for i, d in enumerate(self.devices) if pred(d)), None)

        # 1) same device id  2) same name (Windows re-creates ids after driver/GPU changes)
        # 3) the Windows default output  4) first entry
        pick = None
        if want:
            pick = find(lambda d: d[1] == want.get("kind") and d[2] == want.get("id"))
            if pick is None and want.get("label"):
                pick = find(lambda d: d[1] == want.get("kind") and strip(d[0]) == strip(want["label"]))
            if pick is not None:
                d = self.devices[pick]
                self.saved_device = {"kind": d[1], "id": d[2], "label": d[0]}   # refresh a changed id
            else:
                bs.logger.warning("saved audio device %r not found; using the default output", want.get("label"))
        if pick is None:
            pick = find(lambda d: d[0].endswith("(default)"))
        if labels:
            self.dev_box.current(pick or 0)

    def current_device(self):
        i = self.dev_box.current()
        return self.devices[i] if 0 <= i < len(self.devices) else None

    def device_changed(self):
        d = self.current_device()
        self.saved_device = {"kind": d[1], "id": d[2], "label": d[0]} if d else None
        self.save()
        if self.engine:            # restart on the new device
            self.stop(); self.start()

    # ---------- engine control
    def toggle(self):
        self.stop("static") if self.engine else self.start()

    def start(self):
        d = self.current_device()
        dev = (d[1], d[2]) if d else ("loopback", None)
        self.engine = bs.Engine(self.settings, dev, log=lambda m: None)
        self.engine.excluded = set(self.excluded)
        self.engine.gains = dict(self.gains)
        self.engine.start()
        self.restart_at = 0.0
        self.start_btn.config(text="Static")

    # ---------- devices
    def rebuild_devices(self, names):
        """Show one checkbox per OpenRGB device; keeps choices for devices seen before."""
        self.shown_devices = list(names)
        for w in self.dev_frame.winfo_children():
            w.destroy()
        self.dev_checks = {}
        if not names:
            ttk.Label(self.dev_frame, text="No OpenRGB devices found.", style="Muted.TLabel").pack(anchor="w")
            return
        self.dev_frame.columnconfigure(2, weight=1)
        for row, n in enumerate(names):
            v = tk.BooleanVar(value=n not in self.excluded)
            ttk.Checkbutton(self.dev_frame, text=n, variable=v,
                            command=lambda name=n: self.device_toggled(name)).grid(row=row, column=0, sticky="w")
            self.dev_checks[n] = v
            # per-device brightness, to match LEDs that look dimmer than the rest
            ttk.Label(self.dev_frame, text="Brightness", style="Muted.TLabel").grid(row=row, column=1, padx=(16, 6))
            g = tk.DoubleVar(value=self.gains.get(n, 1.0))
            val = ttk.Label(self.dev_frame, style="Val.TLabel", width=5, anchor="e",
                            text=f"{self.gains.get(n, 1.0):.2f}x")
            ttk.Scale(self.dev_frame, from_=0.5, to=2.0, variable=g, length=140,
                      command=lambda _v, name=n, var=g, lbl=val: self.gain_changed(name, var, lbl)) \
                .grid(row=row, column=2, sticky="ew")
            val.grid(row=row, column=3, padx=(6, 0))

    def gain_changed(self, name, var, lbl):
        g = round(float(var.get()) / 0.05) * 0.05
        if abs(g - 1.0) < 1e-6:
            self.gains.pop(name, None)
        else:
            self.gains[name] = round(g, 2)
        lbl.config(text=f"{g:.2f}x")
        if self.engine:
            self.engine.gains = dict(self.gains)          # applies on the next frame
        self.schedule_save()

    def device_toggled(self, name):
        if self.dev_checks[name].get():
            self.excluded.discard(name)
        else:
            self.excluded.add(name)
        if self.engine:
            self.engine.excluded = set(self.excluded)      # applies on the next frame
        self.save()

    def stop(self, end="keep"):
        """end: 'keep' (leave last frame), 'static' (hold colour), 'off' (lights off)."""
        self.restart_at = 0.0
        final = None
        if self.engine:
            self.engine.stop(end); self.engine.join(3)
            final = self.engine.rgb
        self.engine = None
        self.start_btn.config(text="Start")
        status = {"static": "Static colour", "off": "Lights off"}.get(end, "Stopped")
        self.status_lbl.config(text=status); self.bpm_lbl.config(text=""); self.dev_lbl.config(text="")
        r, g, b = final if (final and end == "static") else (0, 0, 0)
        self.swatch.itemconfig(self.sw_rect, fill=f"#{r:02x}{g:02x}{b:02x}", outline="#333")

    def lights_off(self):
        if self.engine:
            self.stop("off")
            return
        # already stopped (e.g. showing a static colour): switch the LEDs off directly
        self.status_lbl.config(text="Turning lights off ...")
        excl, done = frozenset(self.excluded), []

        def work():
            try:
                bs.set_lights(0, 0, 0, excl)
                done.append("Lights off")
            except Exception as ex:
                done.append(f"Could not reach OpenRGB ({ex})")

        threading.Thread(target=work, daemon=True).start()

        def check():
            if done:
                self.status_lbl.config(text=done[0])
                self.swatch.itemconfig(self.sw_rect, fill="#000000")
            else:
                self.root.after(100, check)
        check()

    def tick(self):
        while True:                                      # commands from the tray thread
            try:
                cmd = self.cmdq.get_nowait()
            except queue.Empty:
                break
            if cmd == "show":
                self.show_window()
            elif cmd == "toggle":
                self.toggle()
            elif cmd == "off":
                self.lights_off()
            elif cmd == "quit":
                self.quit()
                return
        e = self.engine
        hidden = self.root.state() in ("withdrawn", "iconic")
        now = time.time()
        if self.restart_at and now >= self.restart_at and not self.engine:
            bs.logger.info("auto-restarting after an error")
            self.start()                                 # e.g. audio device unplugged and back
        if e:
            if e.device_names != self.shown_devices:     # first connect, or OpenRGB found new devices
                self.rebuild_devices(e.device_names)
            if not e.is_alive() and e.status not in ("stopped",):
                self.status_lbl.config(text=e.status.capitalize() + " - retrying in 10 s")
                self.start_btn.config(text="Start"); self.engine = None
                self.restart_at = now + 10               # recover on its own instead of staying off
            elif not hidden:                             # no redraws while in the tray
                r, g, b = e.rgb
                self.swatch.itemconfig(self.sw_rect, fill=f"#{r:02x}{g:02x}{b:02x}",
                                       outline="white" if time.time() - e.beat_time < 0.1 else "#333")
                self.status_lbl.config(text=e.status.capitalize())
                self.bpm_lbl.config(text=f"~{e.bpm} beats/min" if e.status.startswith("running") else "")
                self.dev_lbl.config(text=", ".join(e.controlled))
        self.root.after(250 if hidden else 33, self.tick)   # 4 Hz housekeeping when hidden, 30 fps when shown

    def quit(self):
        bs.logger.info("app quit")
        self.stop()
        self.save()
        if self.tray:
            try: self.tray.stop()
            except Exception: pass
        self.root.destroy()


MUTEX_NAME = "Local\\OpenRGBBeatSync.Instance"
SHOW_EVENT = "Local\\OpenRGBBeatSync.Show"


def claim_single_instance():
    """Return a 'show' event handle if we are the first instance; otherwise signal it and return None."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = k32.CreateEventW.restype = k32.OpenEventW.restype = ctypes.c_void_p
    mutex = k32.CreateMutexW(None, True, MUTEX_NAME)
    if ctypes.get_last_error() == 183:            # ERROR_ALREADY_EXISTS
        ev = k32.OpenEventW(0x0002, False, SHOW_EVENT)   # EVENT_MODIFY_STATE
        if ev:
            k32.SetEvent(ctypes.c_void_p(ev))
        return None
    globals()["_instance_mutex"] = mutex          # keep it alive for the process lifetime
    return k32.CreateEventW(None, False, False, SHOW_EVENT)


def watch_show_event(app, ev):
    import ctypes
    if ctypes.windll.kernel32.WaitForSingleObject(ctypes.c_void_p(ev), 0) == 0:
        app.cmdq.put("show")
    app.root.after(300, watch_show_event, app, ev)


if __name__ == "__main__":
    ev = claim_single_instance()
    if ev is None:
        sys.exit(0)                # already running: the existing window was asked to show
    try:                           # own taskbar identity, so Windows shows our icon instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PSNaMaN.OpenRGBBeatSync")
    except Exception:
        pass
    bs.logger.info("app start (args: %s)", " ".join(sys.argv[1:]) or "-")
    sys.excepthook = lambda t, v, tb: bs.logger.critical("crash", exc_info=(t, v, tb))
    root = tk.Tk()
    root.report_callback_exception = lambda t, v, tb: bs.logger.error("UI error", exc_info=(t, v, tb))
    app = App(root)
    watch_show_event(app, ev)
    launched_at_startup = "--startup" in sys.argv
    if "--minimized" in sys.argv or app.app_opts["start_minimized"]:
        app.hide_to_tray()
    if "--autostart" in sys.argv or app.app_opts["autostart_lights"]:
        # at sign-in, give the OpenRGB service time to come up (the engine also retries)
        root.after(5000 if launched_at_startup else 300, app.start)
    root.mainloop()
