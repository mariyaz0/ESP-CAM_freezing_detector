#!/usr/bin/env python3
# arena_live.py  -  P11 freezing detector  ·  runs on the LAPTOP
# =============================================================================
# WHAT IT DOES
#   Live video from the ESP32-S3-CAM, so you can set up the arena and draw its
#   border line. The picture is turned the same way as the game screen
#   (FLIP_X / FLIP_Y / SWAP_XY are read from cat_cheese_web.py), and on top of it:
#     green square   = ARENA from cat_cheese_web.py: the cheese only appears in
#                      here, so this is where the border line should go
#     yellow pixels  = the dark spot that looks like the mouse (the tracker follows it)
#     red pixels     = OTHER dark spots the tracker could mix up with the mouse.
#                      Your border line must NOT turn red: if it does, it is too
#                      dark - draw it lighter (pencil, light colour) or further out.
#   The dark test is the same one board/shadow_log.py uses (darker than 0.65 x
#   the mean of the 17 x 17 square around it, and darker than 100).
#
#   Nothing needs to be uploaded: the script sends the camera code to the board.
#   Use it for setting up only - the game needs the camera port for itself.
#
# BEFORE YOU RUN IT
#   Stop the game (Ctrl-C) and MicroPico: Disconnect (one program per port).
#
# RUN
#   python laptop\arena_live.py            finds the camera port by itself
#   python laptop\arena_live.py COM9       or name it
#   python laptop\arena_live.py --fast     48 x 48 picture, about 3x more frames per second
#
# KEYS (click the picture window first)
#   m = dark-spot colours on/off     g = grid on/off
#   s = save a picture to data\      q = quit
#
# SPEED
#   The camera board's serial line runs at 115200 baud, so a full 96 x 96 frame
#   (16 grey levels) takes about half a second: ~2 frames/s. --fast gives ~6.
# =============================================================================

import base64
import os
import re
import sys
import threading
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial is missing - run:  pip install pyserial")
try:
    import numpy as np
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation
    from matplotlib.patches import Rectangle
except ImportError:
    sys.exit("matplotlib is missing - run:  pip install matplotlib")

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.normpath(os.path.join(HERE, "..", "data"))
BAUD = 115200
FRAME = 96
MOUSE_MAX_SIDE = 25     # px: a dark spot longer than this is not the mouse

# Game settings: taken from cat_cheese_web.py so this window always matches the game.
ARENA, FLIP_X, FLIP_Y, SWAP_XY = (10, 86), False, True, False
try:
    sys.path.insert(0, HERE)
    import cat_cheese_web as game
    ARENA, FLIP_X, FLIP_Y, SWAP_XY = game.ARENA, game.FLIP_X, game.FLIP_Y, game.SWAP_XY
except Exception as e:
    print("(could not read cat_cheese_web.py, using default settings: {})".format(e))

# Tracker settings: read from board/shadow_log.py so the colours match the tracker.
R, REL_T, DARK_MAX = 8, 0.65, 100
try:
    src = open(os.path.join(HERE, "..", "board", "shadow_log.py"), encoding="utf-8").read()
    R = int(re.search(r"^R = (\d+)", src, re.M).group(1))
    REL_T = float(re.search(r"^REL_T = ([\d.]+)", src, re.M).group(1))
    DARK_MAX = int(re.search(r"^DARK_MAX = (\d+)", src, re.M).group(1))
except Exception:
    pass

BOARD_CODE = """
import sys, time, ubinascii, micropython
from camera import Camera, PixelFormat, FrameSize
STEP = {step}
try:
    cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)
except Exception as e:
    print('ERR camera: ' + str(e))
    raise
out = bytearray((96 // STEP) * (96 // STEP) // 2)

@micropython.viper
def pack(src, dst, step: int):
    # two pixels per byte: the top 4 bits of each = 16 grey levels
    s = ptr8(src)
    d = ptr8(dst)
    j = 0
    y = 0
    while y < 96:
        x = 0
        while x < 96:
            i = y * 96 + x
            d[j] = (s[i] & 0xF0) | (s[i + step] >> 4)
            j += 1
            x += 2 * step
        y += step

t = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t) < 2000:   # let the exposure settle
    cam.capture()
    cam.free_buffer()
while True:
    img = bytes(cam.capture())
    cam.free_buffer()
    pack(img, out, STEP)
    print('F' + ubinascii.b2a_base64(out).decode().strip())
"""


def find_camera_port():
    for p in list_ports.comports():
        info = "{} {}".format(p.description or "", p.hwid or "").upper()
        if "CH340" in info or "1A86:7523" in info:
            return p.device
    return None


def to_screen_image(a):
    # Same turn as to_screen() in cat_cheese_web.py, for a whole picture.
    if SWAP_XY:
        a = a.T
    if FLIP_X:
        a = a[:, ::-1]
    if FLIP_Y:
        a = a[::-1, :]
    return a


def dark_mask(img):
    # Object candidates, the same test as mask_px() in board/shadow_log.py.
    ii = np.zeros((FRAME + 1, FRAME + 1))
    ii[1:, 1:] = img.cumsum(0).cumsum(1)
    idx = np.arange(FRAME)
    lo = np.clip(idx - R, 0, FRAME)
    hi = np.clip(idx + R + 1, 0, FRAME)
    y0, y1 = lo[:, None], hi[:, None]
    x0, x1 = lo[None, :], hi[None, :]
    total = ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0]
    mean = total / ((y1 - y0) * (x1 - x0))
    return (img < REL_T * mean) & (img < DARK_MAX)


def mouse_blob(mask):
    # 8-connected dark spots; returns a mask of the one that looks like the mouse:
    # the biggest spot no longer than MOUSE_MAX_SIDE px (a long border line is not a mouse).
    seen = np.zeros_like(mask)
    blobs = []
    ys, xs = np.nonzero(mask)
    for y, x in zip(ys, xs):
        if seen[y, x]:
            continue
        seen[y, x] = True
        stack, blob = [(y, x)], []
        while stack:
            cy, cx = stack.pop()
            blob.append((cy, cx))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < FRAME and 0 <= nx < FRAME and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        blobs.append(blob)
    small = [b for b in blobs
             if max(p[0] for p in b) - min(p[0] for p in b) < MOUSE_MAX_SIDE
             and max(p[1] for p in b) - min(p[1] for p in b) < MOUSE_MAX_SIDE]
    best = max(small or blobs, key=len, default=[])
    out = np.zeros_like(mask)
    for y, x in best:
        out[y, x] = True
    return out


class Camera:
    # Talks to the camera board and keeps the newest frame.
    def __init__(self, port, step):
        self.step = step
        self.n = FRAME // step
        self.frame = None
        self.count = 0
        self.error = None
        self.running = True
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, BAUD, 0.2
        self.ser.dtr = False
        self.ser.rts = False
        try:
            self.ser.open()
        except serial.SerialException as e:
            sys.exit("cannot open {}: {}\nStop the game and click MicroPico: Disconnect first.".format(port, e))
        self.start_board()
        self.thread = threading.Thread(target=self.read_loop, daemon=True)
        self.thread.start()

    def start_board(self):
        ser = self.ser
        boot = ""
        deadline = time.time() + 15
        while ">>>" not in boot:
            if time.time() > deadline:
                print("Board said:\n" + (boot.strip() or "(nothing at all)"))
                sys.exit("No MicroPython prompt after 15 s. Press RST on the camera board and try again.")
            ser.write(b"\x03\x02")
            time.sleep(0.5)
            boot += ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace")
        ser.reset_input_buffer()
        ser.write(b"\x01")                    # raw REPL: the code goes in without echo
        time.sleep(0.5)
        ser.read(ser.in_waiting or 1)
        data = BOARD_CODE.format(step=self.step).encode()
        for i in range(0, len(data), 32):     # small pieces: the board drops characters otherwise
            ser.write(data[i:i + 32])
            ser.flush()
            time.sleep(0.02)
        ser.write(b"\x04")                    # Ctrl-D = run it

    def read_loop(self):
        buf = b""
        need = self.n * self.n // 2
        said = []
        while self.running:
            try:
                buf += self.ser.read(self.ser.in_waiting or 1)
            except serial.SerialException as e:
                self.error = "serial port lost: {}".format(e)
                return
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip().lstrip(b"OK\x04>")
                if line.startswith(b"F"):
                    try:
                        raw = base64.b64decode(line[1:])
                    except Exception:
                        continue
                    if len(raw) != need:
                        continue
                    b = np.frombuffer(raw, dtype=np.uint8)
                    px = np.empty(self.n * self.n, dtype=np.uint8)
                    px[0::2] = b >> 4
                    px[1::2] = b & 0x0F
                    img = px.reshape(self.n, self.n).astype(float) * 16 + 8
                    if self.step > 1:
                        img = np.repeat(np.repeat(img, self.step, 0), self.step, 1)
                    self.frame = img
                    self.count += 1
                elif line:
                    text = line.decode("utf-8", errors="replace")
                    said.append(text)
                    if "Error" in text or "ERR" in text:
                        self.error = " | ".join(said[-4:])

    def close(self):
        self.running = False
        try:
            self.ser.write(b"\x03")           # stop the loop on the board
            time.sleep(0.3)
            self.ser.write(b"\x02")           # back to the normal REPL
            time.sleep(0.1)
            self.ser.close()
        except Exception:
            pass


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    step = 2 if "--fast" in sys.argv else 1
    port = args[0] if args else find_camera_port()
    if not port:
        sys.exit("Camera board (CH340 chip) not found. Check its USB cable, or name the port: "
                 "python laptop\\arena_live.py COM9")
    print("camera on {}  ({} x {} picture). Starting...".format(port, FRAME // step, FRAME // step))
    cam = Camera(port, step)

    fig, ax = plt.subplots(figsize=(7, 7.6))
    fig.canvas.manager.set_window_title("Arena live view")
    blank = np.full((FRAME, FRAME), 128.0)
    im = ax.imshow(blank, cmap="gray", vmin=0, vmax=255, interpolation="nearest")
    over = ax.imshow(np.zeros((FRAME, FRAME, 4)), interpolation="nearest")
    a0, a1 = ARENA
    ax.add_patch(Rectangle((a0, a0), a1 - a0, a1 - a0, fill=False, ec="lime", lw=2, ls="--"))
    ax.text(a0 + 1, a0 + 2.5, "ARENA (cheese area)", color="lime", fontsize=9)
    dot, = ax.plot([], [], "o", ms=9, mfc="none", mec="yellow", mew=2)
    ax.set_xticks(range(0, FRAME + 1, 10))
    ax.set_yticks(range(0, FRAME + 1, 10))
    ax.tick_params(labelsize=7)
    ax.grid(False)
    title = ax.set_title("waiting for the camera...", fontsize=10)
    info = fig.text(0.5, 0.02, "", ha="center", fontsize=9)
    state = {"mask": True, "grid": False, "t0": time.time(), "n0": 0, "fps": 0.0, "last": -1}

    def on_key(event):
        if event.key == "m":
            state["mask"] = not state["mask"]
        elif event.key == "g":
            state["grid"] = not state["grid"]
            ax.grid(state["grid"], color="cyan", alpha=0.35, lw=0.6)
        elif event.key == "s":
            os.makedirs(DATA_DIR, exist_ok=True)
            name = os.path.join(DATA_DIR, time.strftime("arena_%H%M%S.png"))
            fig.savefig(name, dpi=150, bbox_inches="tight")
            print("saved " + name)
        elif event.key == "q":
            plt.close(fig)

    def update(_):
        if cam.error:
            title.set_text("ERROR: " + cam.error)
            title.set_color("red")
        if cam.frame is None or cam.count == state["last"]:
            return im, over, dot, title, info
        state["last"] = cam.count
        now = time.time()
        if now - state["t0"] >= 2:
            state["fps"] = (cam.count - state["n0"]) / (now - state["t0"])
            state["t0"], state["n0"] = now, cam.count
        img = to_screen_image(cam.frame)
        im.set_data(img)

        mask = dark_mask(img)
        mouse = mouse_blob(mask)
        other = mask & ~mouse
        rgba = np.zeros((FRAME, FRAME, 4))
        if state["mask"]:
            rgba[mouse] = (1.0, 0.85, 0.0, 0.75)    # yellow = the mouse
            rgba[other] = (1.0, 0.1, 0.1, 0.85)     # red = could be mixed up with the mouse
        over.set_data(rgba)
        if mouse.any():
            ys, xs = np.nonzero(mouse)
            dot.set_data([xs.mean()], [ys.mean()])
        else:
            dot.set_data([], [])

        inside = other[a0:a1 + 1, a0:a1 + 1].sum()
        bright = (img >= 248).sum()
        title.set_color("black")
        title.set_text("{:.1f} frames/s   mean brightness {:.0f}   mouse {} px".format(
            state["fps"], img.mean(), int(mouse.sum())))
        if other.sum() == 0:
            msg, col = "OK: no other dark spots - the tracker will only see the mouse", "green"
        else:
            msg = "RED: {} dark pixels besides the mouse ({} inside ARENA) - make them lighter or move them out".format(
                int(other.sum()), int(inside))
            col = "red"
        if bright > 20:
            msg += "\n{} pixels are pure white: glare from the lamp?".format(int(bright))
        info.set_text(msg + "\nkeys: m = colours, g = grid, s = save picture, q = quit")
        info.set_color(col)
        return im, over, dot, title, info

    fig.canvas.mpl_connect("key_press_event", on_key)
    anim = FuncAnimation(fig, update, interval=100, blit=False, cache_frame_data=False)
    plt.subplots_adjust(bottom=0.12, top=0.94)
    try:
        plt.show()
    finally:
        cam.close()
    del anim


if __name__ == "__main__":
    main()
