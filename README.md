# P11 · ESP-CAM freezing detector (Group 4)

**Made by Mariya and Mansi.**

Wired for Neuroscience workshop, Bar-Ilan University.
Board: GOOUUU ESP32-S3-CAM V1.5 (camera built in, USB-C).

## Folders

| Folder | What goes there |
|---|---|
| `board/` | MicroPython code that runs on the ESP32-S3-CAM. MicroPico uploads only this folder. |
| `laptop/` | Python scripts that run on the laptop: live views, logs, plots and the game. |
| `data/` | CSV logs saved on the laptop. |
| `firmware/` | MicroPython firmware with camera support (cnadler86 camera API v0.6.2, MicroPython 1.27, Freenove ESP32-S3 CAM build). |
| `start_game.bat`, `start_game_sim.bat` | Double-click to start the Cat & Mouse game (with boards / without boards). |

## One-time setup (VS Code terminal, in this folder)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install esptool pyserial
```

## Flash the camera firmware (once per board)

1. Disconnect MicroPico (click its status at the bottom of VS Code).
2. Plug the USB-C cable into the board's **TTL** port.
3. Find the COM port (unplug and run again if unsure which one is the board):

```powershell
.\.venv\Scripts\python.exe -m serial.tools.list_ports -v
```

4. Flash (replace COM7 with your port):

```powershell
.\.venv\Scripts\python.exe -m esptool --chip esp32s3 --port COM7 erase_flash
.\.venv\Scripts\python.exe -m esptool --chip esp32s3 --port COM7 write_flash 0x0 firmware\firmware-esp32s3-cam.bin
```

If it says "Failed to connect": hold BOOT, press and release RST, release BOOT, run again.

5. Press RST, reconnect MicroPico, open `board/camera_test.py` and run it.
   Expected output: `bytes: 9216`. If there is no REPL on the TTL port, move the cable to OTG.

## Which program to run

Each detector has two files: one runs on the camera board, one on the laptop. The laptop script starts the board program by itself.

| What you want | Camera board (`board/`) | Laptop (`laptop/`) |
|---|---|---|
| Basic detector (motion score) | `motion_log.py` | `live.py` |
| Ignore changes of the light (lamp, auto-exposure) | `light_log.py` | `live_light.py` |
| Ignore the shadow of a hand (object tracker, used in the game) | `shadow_log.py` | `live_shadow.py` |

## Run a detector

1. In VS Code, connect MicroPico to the camera board and run **MicroPico: Upload project** (uploads the `board/` folder).
2. Run **MicroPico: Disconnect**. Only one program can use the serial port.
3. Find the port: `python -m serial.tools.list_ports -v`
4. Start the laptop script with your port, and a CSV name if you want to save the log:

```powershell
python laptop\live_light.py COM9 data\light_run1.csv
python laptop\live_shadow.py COM9 data\shadow_run1.csv
```

The live line updates every frame, and a line is printed whenever freezing starts or ends. **Ctrl-C** stops the board and prints a session summary. The log format is `timestamp_ms,sensor,value`.

### Light changes: `board/light_log.py`

A lamp or the camera's auto-exposure multiplies every pixel by the same factor, so the whole frame changes at once and looks like movement.

- The board estimates that factor from the mean brightness: `g = mean(now) / mean(before)`.
- A pixel counts as changed if `|now − g · before| > 20` grey levels.
- **Moving:** at least 0.1 % of the frame (9 px) changed after this correction. **Light:** only the uncorrected count is that high. **Still:** neither.
- A "light" frame counts as still, so a light change does not break a freezing bout.
- Ctrl-C in `live_light.py` compares the light-corrected rule with the raw rule on the same recording.

**Test:** keep the object still and switch a lamp on and off. You should see `LIGHT` while FREEZING goes on; then move the object and you should see `MOVING`.

**Limit:** only a change of the whole frame is removed. For a local shadow use `shadow_log.py`.

### Hand shadows: `board/shadow_log.py`

A hand's shadow darkens only part of the frame, so the board follows the object itself.

1. **Local contrast:** a pixel belongs to the object if it is darker than 0.65 × the mean of the 17×17 square around it. A shadow darkens a pixel and its neighbours by the same factor, so the ratio does not change. An integral image makes these means fast enough for 10 frames per second.
2. **One blob:** only the dark blob nearest to the last position (within ±15 px) is the object, so a sleeve or finger gaps nearby are ignored.
3. **Size check:** if the blob suddenly gets much smaller or bigger (a hand covers or touches it), the frame is marked HELD: the position is not updated and the state is kept for up to 1 s.
4. **Still = within 1.5 px of where the object stopped**, for at least 2 s = FREEZING. A shadow edge only makes the centre wobble around one point, so it never adds up to 1.5 px.

**Before you start:** only the paper mouse should be in view, because the board learns the object from the darkest blob in the first frames.

**Test:** keep the object still and wave your hand over it. FREEZING should go on, sometimes with HELD. Then move the object and you should see `moving`.

## Cat & Mouse game

The camera board watches the paper mouse; the main ESP32-S3 is the cat (servo, buzzer, lights, START button); the laptop runs the game and the game screen in the browser.

### Wiring on the main ESP32-S3

| Part | Pin |
|---|---|
| Micro servo (cat head) | orange → GPIO21; red → +5 V of the power module; brown → GND |
| Piezo buzzer | GPIO7 → 100 Ω → piezo → GND |
| Red LED | GPIO5 → 220–330 Ω → LED → GND |
| START button | GPIO4 → button → GND (internal pull-up) |
| RGB LED, 4 legs (common cathode) | red leg → 220–330 Ω → GPIO17; green → GPIO16; blue → GPIO15; long (common) leg → GND |
| The board's own RGB LED | GPIO48, nothing to wire |

Join the power module's GND to the board's GND. Never connect the module's 5 V to the board's 3V3.

### Start the game

1. **Camera board:** `board/shadow_log.py` uploaded (MicroPico: Upload project).
2. **Main board:** `board/cat_box_rgb.py` uploaded (connect MicroPico to the main board, Upload project).
3. Plug both boards into the laptop and run **MicroPico: Disconnect**.
4. Double-click **`start_game.bat`** in this folder, or in a terminal:

```powershell
python laptop\cat_cheese_web.py              # finds both boards by their USB chips (camera CH340, cat CH343)
python laptop\cat_cheese_web.py COM9 COM10   # or give the ports: camera first, then the cat
```

5. The game opens in the browser at http://localhost:8765 (F11 = full screen). Type a name (optional) and press the **START button** on the cat box.

**Without the boards:** double-click `start_game_sim.bat` (or `python laptop\cat_cheese_web.py --sim`). The computer mouse is the paper mouse, and Space is the START button.

### Rules

- 3 rounds. The cat sleeps (green light): move the mouse to the virtual cheese, +10 each.
- A warning tone means FREEZE. The warning gets shorter every round: 0.7 s, 0.5 s, 0.3 s.
- The cat turns and watches (red light). Move more than 2 px and you are caught; stay still and you get +20.
- The tricky cat sometimes looks back a second time, or peeks for half a second, without a tone.
- Survive all 3 rounds to win. Leaderboard: winners first, then points, then time.

### Settings and files

- At the top of `laptop/cat_cheese_web.py`: `CAT_AWAY_DEG` / `CAT_WATCH_DEG` (servo angles), `CATCH_R` (how strict the cat is), `FLIP_X` / `FLIP_Y` / `SWAP_XY` (if the dot moves the wrong way on the screen).
- `data\cheese_leaderboard.csv` keeps all games; each game also saves `data\cheese_<date_time>_camera.csv` (every camera row) and `data\cheese_<date_time>_events.csv` (tones, looks, cheese, catches, freeze latencies).
