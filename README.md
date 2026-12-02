# P11 · ESP-CAM freezing detector (Group 4)

Wired for Neuroscience workshop, Bar-Ilan University.
Board: GOOUUU ESP32-S3-CAM V1.5 (camera built in, USB-C).

## Folders

| Folder | What goes there |
|---|---|
| `board/` | MicroPython code that runs on the ESP32-S3-CAM. MicroPico uploads only this folder. |
| `laptop/` | Python scripts that run on the laptop (log capture, plots). |
| `data/` | CSV logs saved on the laptop. |
| `firmware/` | MicroPython firmware with camera support (cnadler86 camera API v0.6.2, MicroPython 1.27, Freenove ESP32-S3 CAM build). |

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
