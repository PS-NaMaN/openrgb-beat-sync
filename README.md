<p align="center"><img src="icon.png" width="128" alt="OpenRGB Beat Sync icon"></p>

# OpenRGB Beat Sync

Beat-reactive lighting for [OpenRGB](https://openrgb.org) on Windows. It listens to whatever your PC is playing and drives your RGB in time with the music:

- **New colour on every beat.** Each bass, kick or dhol hit jumps to a clearly different, fully saturated colour.
- **Flash and fade.** The lights flash to full brightness on the hit, then fade back to a soft glow between hits.
- **Brightness follows the bass.** Automatic gain adapts to each song's loudness, so quiet and loud tracks both work without retuning.
- **Rainbow breathing when idle.** When nothing is playing, the lights breathe slowly and cycle through the rainbow.
- **Settings window and system tray.** Pick the audio device and tune every parameter live. It can start with Windows and run quietly from the system tray.

It was tuned on drum-driven music such as Bollywood and Punjabi (dhol and kick, about 90â€“130 BPM), but it works with anything that has a beat.

---

## Why not the OpenRGB Effects plugin?

The Effects plugin's audio effects colour the LEDs by **frequency** or **level**. None of them switch to a new colour on each **beat**. Beat Sync detects the beats themselves, using onsets in the bass band, and changes colour on each one.

---

## How it works

```
 speakers â”€â”€(WASAPI loopback)â”€â”€â–º FFT (2048 pt, 20 ms hops)
                                   â”‚
                    bass energy 40â€“150 Hz
                                   â”‚
        onset = energy > recent average Ã— sensitivity, rising, gap â‰¥ min
                                   â”‚
        beat â”€â–º new hue + flash â”€â–º brightness envelope (fade, glow floor, gamma)
                                   â”‚
              OpenRGB SDK (TCP 6742): Direct mode, all LEDs, ~50 fps
```

- **Audio:** captured with [`soundcard`](https://github.com/bastibe/SoundCard). Output devices are recorded through WASAPI loopback, so no virtual cable is needed.
- **Lighting:** talks to the OpenRGB SDK server directly over its network protocol. No extra OpenRGB libraries are needed. Every device OpenRGB exposes is switched to **Direct** mode and updated together.

---

## Requirements

- Windows 10 or 11
- [Python](https://www.python.org/downloads/) 3.10 or newer, added to PATH
- [OpenRGB](https://openrgb.org) with the **SDK server** running on `127.0.0.1:6742`. Any of these works:
  - the OpenRGB **Windows service** (installer option), or
  - the OpenRGB app with **SDK Server â†’ Start Server**, or
  - OpenRGB started with `--server`.
- Your RGB devices must work in OpenRGB's **Direct** mode.

---

## Install

```powershell
git clone https://github.com/PS-NaMaN/openrgb-beat-sync.git
cd openrgb-beat-sync
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1` creates a local virtual environment (`.venv`), installs `numpy`, `soundcard`, `pystray` and `pillow`, and puts a **Beat Sync** shortcut on your desktop.

<details>
<summary>Manual install</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe beat_sync_ui.pyw
```
</details>

---

## Usage

1. Make sure OpenRGB's SDK server is running and **no OpenRGB Effects-plugin effect is active**. Two programs driving the same LEDs will flicker.
2. Open **Beat Sync** and pick your audio device. Choose the *Output* you listen on (speakers or headphones).
3. Click **Start** and play some music.

While it's running you get two ways to stop it:

| Button | What the lights do |
|---|---|
| **Static** | The effect stops and the lights hold the current colour, solid and at full brightness. Click **Start** to resume. |
| **Lights off** | The effect stops and the lights turn off completely. This works from Static too. |

The tray icon's right-click menu has the same options: **Start lights**, **Static colour** and **Lights off**. Devices you unticked aren't touched by either.

The preview square shows the colour being sent. Its outline flashes on each detected beat, and the status line shows the detected tempo.

Console version, with an optional live beat log:

```powershell
.\.venv\Scripts\python.exe beat_sync.py --debug
```

---

## Settings

All settings apply **live** and are saved to `settings.json` next to the script.

| Setting | Default | What it does |
|---|---|---|
| Beat sensitivity | 1.45 | A hit must be this many times louder than the recent bass average. **Lower = more beats.** |
| Min time between beats | 0.27 s | Ignores hits closer together than this, which prevents double triggers (about 220 BPM max). |
| Glow between beats | 0.15 | Brightness floor between hits. 0 = full blackout. |
| Fade speed | 2.2 | How fast the flash fades. Higher = snappier. |
| Colour jump (smallest / largest) | 0.17 / 0.42 | How far around the colour wheel each beat moves. Bigger = more contrast. |
| Bass range (low / high) | 40 / 150 Hz | Frequency band used for beat detection. 40â€“150 Hz suits kick and dhol. |
| Dimming curve (gamma) | 2.0 | Makes dim levels look properly dim on LEDs. |
| Rainbow cycle speed | 0.05 | Idle colour cycle, in colour-wheel turns per second (0.05 = one rainbow every 20 s). 0 turns it off. |
| Breathing brightness | 0.35 | Peak brightness of the idle breathing. |
| Breathing speed | 1.2 | Speed of the idle breathing. |

**App options**

| Option | Default | What it does |
|---|---|---|
| Start with Windows | off | Adds a shortcut to your Startup folder (`shell:startup`), so Beat Sync launches when you sign in. |
| Start minimized to the system tray | on | Opens straight to the system tray, with no window. |
| Start the lights automatically on launch | on | Starts the engine as soon as the app opens. |
| Detailed log file | off | Also logs start-up, devices and reconnects. Leave it off normally: by default only warnings, errors and crashes are written, so nothing touches the disk while running. |

Command-line flags for `beat_sync_ui.pyw`: `--minimized` and `--autostart`. `--startup` is used by the Startup shortcut.

---

### System tray

Beat Sync lives in the system tray, as a colour-wheel icon next to the clock. It may sit under the **^** overflow arrow.

- **Minimize or close the window:** it hides to the tray, and the lights keep running.
- **Double-click the tray icon, or choose Show Beat Sync:** opens the window.
- **Right-click → Start lights / Static colour / Lights off:** controls the effect.
- **Right-click → Quit:** exits completely.
- **Only one copy runs at a time.** Launching it again just brings up the existing window.

---

### Devices

Beat Sync drives **every device OpenRGB exposes**: motherboard, GPU, RAM, fans, strips and so on, all in sync.

- The **Devices** section lists them once the lights are running. **Untick a device** to leave it alone, so it keeps whatever OpenRGB effect you gave it. Your choice is remembered.
- **Per-device brightness:** some LEDs look dimmer than others (GPUs often do). Use a device's **Brightness** slider (0.5×–2×) to match them. Colours keep their hue when boosted: at full flash every device is already at maximum, so the boost lifts the glow and mid-brightness levels.
- **New devices are picked up automatically.** If OpenRGB rescans or detects new hardware (for example after a GPU upgrade), Beat Sync reconnects and adds it without a restart.
- **Graphics cards** (for example Gigabyte RTX 40-series via RGB Fusion) are controlled over I²C, which is slower than USB. Beat Sync only sends a frame when the colour actually changes, plus a once-a-second refresh, so slow devices keep up without lag.

---

## Running everything automatically

1. **OpenRGB:** install OpenRGB's Windows service, or set the OpenRGB app to start with Windows with its SDK server enabled.
2. **Beat Sync:** tick **Start with Windows** in the app.

Beat Sync keeps retrying until the OpenRGB server is up, so the start order doesn't matter.

---

## MSI motherboards (Mystic Light)

MSI Center's **Mystic Light** controls the same RGB controller as OpenRGB, and the two fight over it. What works reliably:

- **Stop** the Mystic Light services. Don't **disable** or **uninstall** them. Disabling them can make MSI Center remove the Mystic Light component, and that can leave the RGB controller stuck dark: it accepts commands but shows nothing until Mystic Light is reinstalled.
- `extras/install-msi-mystic-light-takeover.ps1` installs a scheduled task that, at every sign-in, stops `Mystic_Light_Service` and `LightKeeperService` and then starts the OpenRGB service:

  ```powershell
  # elevated PowerShell
  powershell -ExecutionPolicy Bypass -File .\extras\install-msi-mystic-light-takeover.ps1
  # remove again
  powershell -ExecutionPolicy Bypass -File .\extras\install-msi-mystic-light-takeover.ps1 -Uninstall
  ```

- **If your lights go dark and nothing brings them back,** reinstall Mystic Light in MSI Center (Features â†’ Mystic Light). That resets the controller. Then let the takeover task, or a manual stop of the services, hand control to OpenRGB again.
- **ARGB headers (JRAINBOW):** set them to the real LED count in OpenRGB (Devices â†’ zone â†’ **Resize**). A zone with 0 LEDs never lights.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Status says "OpenRGB not ready" | Start the OpenRGB service, or enable the SDK server in the OpenRGB app (port 6742). |
| Lights don't react, status shows "silence" | Wrong audio device. Pick the *Output* that's actually playing, then Refresh. |
| Too many or random colour changes | Raise **Beat sensitivity** or **Min time between beats**. |
| Misses obvious beats | Lower **Beat sensitivity**. For deep 808s, lower **Bass range â€“ low**. |
| Flicker or fighting | Stop any OpenRGB Effects-plugin effect and vendor RGB software. |
| Beat Sync stopped by itself | Check `beat_sync.log` next to the script: errors and crashes are always logged there (turn on **Detailed log file** for more). The file is capped at 256 KB. After an error, the engine retries every 10 s on its own. |
| Saved audio device disappeared (driver or GPU change) | Beat Sync finds it again by name. If it's really gone, it uses the Windows default output. Pick the right one in the list. |
| Lights stay on one colour after closing | Expected: the last colour stays. Pick any mode in OpenRGB to change it. |

---

## Project layout

| File | Purpose |
|---|---|
| `beat_sync.py` | Engine: audio capture, beat detection, OpenRGB SDK client. Also runs on its own as a console app. |
| `beat_sync_ui.pyw` | Tkinter settings window. |
| `setup.ps1` | One-time setup: venv, dependencies, desktop shortcut. |
| `make_icon.py`, `icon.ico`, `icon.png` | App icon (window, taskbar, tray, shortcuts) and the script that draws it. |
| `Start Beat Sync.bat` | Console launcher. |
| `extras/install-msi-mystic-light-takeover.ps1` | Optional MSI helper (see above). |

---

## Contributing

Issues and pull requests are welcome. Good ideas for next steps:
- per-zone effects (e.g. ripple along a fan ring)
- selectable colour palettes
- mid and high band effects

## License

[MIT](LICENSE) Â© PS-NaMaN
