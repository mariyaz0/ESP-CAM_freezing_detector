#!/usr/bin/env python3
# snapshot.py  -  P11 freezing detector  ·  runs on the LAPTOP
# =============================================================================
# WHAT IT DOES
#   Takes one 96x96 greyscale picture with the ESP32-S3-CAM and shows it on the
#   laptop, so you can check the framing (is the whole arena in view?), the
#   lighting (any white glare?) and the contrast of the object.
#   The picture is also saved as data/snapshot_<time>.png.
#
#   Nothing needs to be uploaded: the script sends the few lines of camera code
#   to the board itself.
#
# BEFORE YOU RUN IT
#   MicroPico: Disconnect  (only one program can hold the serial port)
#   pip install pyserial matplotlib
#
# RUN
#   python laptop\snapshot.py COM9
# =============================================================================

import os
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is missing - run:  pip install pyserial")
try:
    import matplotlib.pyplot as plt
except ImportError:
    sys.exit("matplotlib is missing - run:  pip install matplotlib")

BAUD = 115200
W = H = 96

BOARD_CODE = """
import time, ubinascii
from camera import Camera, PixelFormat, FrameSize
cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)
t = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t) < 3000:
    cam.capture()
    cam.free_buffer()
img = bytes(cam.capture())
cam.free_buffer()
try:
    cam.deinit()
except Exception:
    pass
print('IMG:' + ubinascii.hexlify(img).decode())
"""


def wait_for_prompt(ser):
    # Opening the port resets this board; wait until MicroPython answers.
    boot = ""
    deadline = time.time() + 15
    while True:
        ser.write(b"\x03\x02")
        time.sleep(0.5)
        boot += ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace")
        if ">>>" in boot:
            return
        if time.time() > deadline:
            print("Board said:\n" + (boot.strip() or "(nothing at all)"))
            sys.exit("No MicroPython prompt after 15 s. Press RST and try again.")


def main():
    if len(sys.argv) < 2:
        sys.exit("usage:  python laptop\\snapshot.py COM9")
    port = sys.argv[1]

    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, BAUD, 0.5
    ser.dtr = False
    ser.rts = False
    try:
        ser.open()
    except serial.SerialException as e:
        sys.exit("cannot open {}: {}\nIs MicroPico still connected? Disconnect it first.".format(port, e))

    wait_for_prompt(ser)
    ser.reset_input_buffer()
    ser.write(b"\x01")                     # raw REPL: send code without echo/indent issues
    time.sleep(0.5)
    hello = ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace")
    if "raw REPL" not in hello:
        print("Board did not enter raw REPL, it said: " + repr(hello))
    # Send the code in small pieces: the board's serial input drops characters
    # if a few hundred arrive at once.
    data = BOARD_CODE.encode()
    for i in range(0, len(data), 32):
        ser.write(data[i:i + 32])
        ser.flush()
        time.sleep(0.02)
    ser.write(b"\x04")                     # Ctrl-D = run the code

    img_hex = None
    out = ""
    deadline = time.time() + 20
    while time.time() < deadline and img_hex is None:
        chunk = ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace")
        out += chunk
        if "IMG:" in out:
            rest = out.split("IMG:", 1)[1]
            if len(rest) >= W * H * 2:
                img_hex = rest[:W * H * 2]
        if "Traceback" in out and "\x04" in out.split("Traceback", 1)[1]:
            break
    ser.write(b"\x02")                     # back to the normal REPL
    ser.close()

    if img_hex is None:
        print("Board said:\n" + out.replace("\x04", "").strip())
        sys.exit("No picture received.")

    pix = bytes.fromhex(img_hex)
    rows = [list(pix[r * W:(r + 1) * W]) for r in range(H)]
    print("min / max / mean: {} / {} / {:.0f}".format(min(pix), max(pix), sum(pix) / len(pix)))
    saturated = sum(1 for p in pix if p >= 255)
    if saturated:
        print("{} pixels are pure white (255): glare in view?".format(saturated))

    os.makedirs("data", exist_ok=True)
    name = os.path.join("data", time.strftime("snapshot_%H%M%S.png"))
    plt.figure(figsize=(5, 5))
    plt.imshow(rows, cmap="gray", vmin=0, vmax=255, interpolation="nearest")
    plt.title("ESP32-S3-CAM 96x96, mean {:.0f}".format(sum(pix) / len(pix)))
    plt.axis("off")
    plt.savefig(name, dpi=150, bbox_inches="tight")
    print("saved " + name)
    plt.show()


if __name__ == "__main__":
    main()
