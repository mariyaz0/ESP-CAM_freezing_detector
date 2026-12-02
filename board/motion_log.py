# motion_log.py  -  P11 freezing detector, runs on the ESP32-S3-CAM
# =============================================================================
# WHAT IT DOES (M1: core signal path alive and logging)
#   Every PERIOD_MS it grabs a 96x96 greyscale frame, compares it with the
#   previous frame, and prints CSV rows in the workshop format:
#
#       timestamp_ms,sensor,value
#       1200,motion,18342     sum of |pixel difference| vs the previous frame
#       1200,bright,121       mean brightness of the frame (0-255)
#
#   "bright" lets us spot lighting changes: if bright jumps at the same moment
#   as motion, it was the light, not the object.
#
#   When THRESHOLD is set (M2), it also prints the state:
#       5400,state,1          freezing started (score below THRESHOLD for MIN_BOUT_MS)
#       9800,state,0          moving again
#       9800,bout_ms,6400     length of the freezing bout that just ended
#
# RUN
#   Live:     open this file in VS Code, MicroPico: Run current file. Ctrl-C stops.
#   Logging:  MicroPico: Upload project, MicroPico: Disconnect, then on the laptop:
#             python laptop\capture.py COM8 data\<name>.csv
# =============================================================================

PERIOD_MS = 100          # one frame every 100 ms = 10 frames per second (if the camera keeps up)
WARMUP_MS = 3000         # frames thrown away for the first 3 s while exposure settles
THRESHOLD = 5000         # motion score below this = still. Empty arena in the final
                         # setup (2 Dec, data/arena_empty_1min.csv), steady part
                         # after 30 s: median 1,860, max 2,285 -> about 2x the max.
MIN_BOUT_MS = 2000       # stillness must last this long to count as freezing.
                         # Set it from your test runs (M2/M3).

import time
import micropython
from camera import Camera, PixelFormat, FrameSize


@micropython.viper
def frame_diff(a, b, n: int) -> int:
    # Sum of absolute differences between two frames, compiled to machine code.
    pa = ptr8(a)
    pb = ptr8(b)
    s = 0
    for i in range(n):
        d = int(pa[i]) - int(pb[i])
        if d < 0:
            d = -d
        s += d
    return s


@micropython.viper
def frame_sum(a, n: int) -> int:
    pa = ptr8(a)
    s = 0
    for i in range(n):
        s += int(pa[i])
    return s


def grab(cam):
    img = bytes(cam.capture())   # copy out of the driver's buffer
    cam.free_buffer()
    return img


def run():
    cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)
    try:
        t_warm = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t_warm) < WARMUP_MS:
            grab(cam)
        prev = grab(cam)
        n = len(prev)
        t0 = time.ticks_ms()
        next_t = t0
        state = 0                # 0 = moving, 1 = freezing
        still_since = None       # time the score first dropped below THRESHOLD
        print("timestamp_ms,sensor,value")
        while True:
            next_t = time.ticks_add(next_t, PERIOD_MS)
            img = grab(cam)
            t = time.ticks_diff(time.ticks_ms(), t0)
            score = frame_diff(img, prev, n)
            bright = frame_sum(img, n) // n
            prev = img
            print("{},motion,{}".format(t, score))
            print("{},bright,{}".format(t, bright))

            if THRESHOLD is not None:
                if score < THRESHOLD:
                    if still_since is None:
                        still_since = t
                    if state == 0 and t - still_since >= MIN_BOUT_MS:
                        state = 1
                        print("{},state,1".format(t))
                else:
                    if state == 1:
                        state = 0
                        print("{},state,0".format(t))
                        print("{},bout_ms,{}".format(t, t - still_since))
                    still_since = None

            wait = time.ticks_diff(next_t, time.ticks_ms())
            if wait > 0:
                time.sleep_ms(wait)
            else:
                next_t = time.ticks_ms()   # we fell behind; do not try to catch up
    except KeyboardInterrupt:
        print("stopped")
    finally:
        try:
            cam.deinit()
        except Exception:
            pass


run()
