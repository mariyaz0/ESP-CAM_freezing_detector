# light_log.py  -  P11 freezing detector, light-robust version, runs on the ESP32-S3-CAM
# =============================================================================
# WHAT IT DOES
#   Same camera loop as motion_log.py, but freezing is decided from the NUMBER
#   OF CHANGED PIXELS, and a change of the light is told apart from movement.
#
#   Every frame is compared with the previous one (PERIOD_MS earlier). It
#   counts the pixels that changed by more than PIX_T grey levels, twice:
#
#     rawchg   counted as is.
#              A light change (lamp, auto-exposure, a cloud) changes almost
#              every pixel at once, so rawchg jumps to a large part of the frame.
#
#     changed  counted after removing the light change of the WHOLE frame.
#              Pixel value = light x surface, so when the light changes, every
#              pixel changes by the same FACTOR: the factor by which the mean
#              brightness of the frame changed. Each pixel of the previous frame
#              is multiplied by that factor before comparing. A light change
#              then leaves almost nothing; a moving object changes only its own
#              pixels, and those stay.
#
#   Each frame gets a class:
#     moving (2)  changed >= MOVE_PCT % of the frame      something moved locally
#     light  (1)  changed <  MOVE_PCT, rawchg >= MOVE_PCT  the frame changed, but
#                                                         only as a whole = light
#     still  (0)  both below MOVE_PCT
#
#   Freezing = no "moving" frame for at least MIN_BOUT_MS. A "light" frame
#   counts as still, so a light change does not break a freezing bout.
#
#   Rows, workshop format  timestamp_ms,sensor,value :
#       1200,motion,18342   sum of |pixel difference| (old measure, for comparison)
#       1200,bright,144     mean brightness of the frame (0-255)
#       1200,rawchg,812     pixels changed by > PIX_T, as is
#       1200,changed,3      pixels changed by > PIX_T after removing the light change
#       1200,cls,1          0 = still, 1 = light, 2 = moving
#       5400,state,1        freezing started
#       9800,state,0        moving again
#       9800,bout_ms,6400   length of the freezing bout that just ended
#
# LIMIT
#   Only a change of the WHOLE frame is removed. A local shadow (a hand over
#   part of the arena) changes only part of the frame and still counts as
#   moving. For shadows, motion_log.py with DETECT = "track" is better.
#
# RUN
#   MicroPico: Upload project, MicroPico: Disconnect, then
#   python laptop\live_light.py COM9 data\<name>.csv
# =============================================================================

PERIOD_MS = 100          # one frame every 100 ms = 10 frames per second
WARMUP_MS = 3000         # frames thrown away for the first 3 s while exposure settles
MIN_BOUT_MS = 2000       # stillness must last this long to count as freezing

PIX_T = 20               # a pixel counts as changed if it changed by more than this
                         # many grey levels (same value as in motion_log.py)
MOVE_PCT = 0.1           # changed >= this % of the frame = moving.
                         # 0.1 % of 9,216 = 9 px. A dark 8x8 px object moving 1 px
                         # changes about 16 px; still frames in the light test of
                         # 2 Dec changed 0 px. Starting value: check it with your
                         # own still/move recording.

import time
import micropython
from camera import Camera, PixelFormat, FrameSize

STILL, LIGHT, MOVING = 0, 1, 2


@micropython.viper
def frame_diff(a, b, n: int) -> int:
    # Sum of absolute differences between two frames (the old motion score).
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


@micropython.viper
def changed_px(a, b, n: int, g: int) -> int:
    # Number of pixels that differ by more than PIX_T from the previous frame
    # multiplied by g / 1024.  g = 1024: compared as is (rawchg).
    # g = 1024 x (mean now / mean before): light change removed (changed).
    pa = ptr8(a)
    pb = ptr8(b)
    lim = int(PIX_T)
    c = 0
    for i in range(n):
        d = int(pa[i]) - ((int(pb[i]) * g) >> 10)
        if d < 0:
            d = -d
        if d > lim:
            c += 1
    return c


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
        prev_sum = frame_sum(prev, n)
        move_px = max(1, int(n * MOVE_PCT / 100 + 0.5))   # MOVE_PCT as a pixel count
        t0 = time.ticks_ms()
        next_t = t0
        state = 0                # 0 = moving, 1 = freezing
        still_since = None       # time the frame first stopped changing
        print("timestamp_ms,sensor,value")
        while True:
            next_t = time.ticks_add(next_t, PERIOD_MS)
            img = grab(cam)
            t = time.ticks_diff(time.ticks_ms(), t0)

            s = frame_sum(img, n)
            gain = (s * 1024 + prev_sum // 2) // max(prev_sum, 1)   # light factor x 1024
            score = frame_diff(img, prev, n)
            raw = changed_px(img, prev, n, 1024)
            local = changed_px(img, prev, n, gain)
            prev = img
            prev_sum = s

            if local >= move_px:
                cls = MOVING
            elif raw >= move_px:
                cls = LIGHT
            else:
                cls = STILL

            print("{},motion,{}".format(t, score))
            print("{},bright,{}".format(t, s // n))
            print("{},rawchg,{}".format(t, raw))
            print("{},changed,{}".format(t, local))
            print("{},cls,{}".format(t, cls))

            if cls != MOVING:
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
