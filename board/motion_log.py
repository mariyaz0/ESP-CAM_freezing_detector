# motion_log.py  -  P11 freezing detector, runs on the ESP32-S3-CAM
# =============================================================================
# WHAT IT DOES
#   Every PERIOD_MS it grabs a 96x96 greyscale frame and prints CSV rows in the
#   workshop format  timestamp_ms,sensor,value :
#
#       1200,motion,18342   sum of |pixel difference| vs the previous frame (old measure)
#       1200,bright,144     mean brightness of the frame (0-255)
#       1200,changed,85     pixels that changed by > PIX_T grey levels after removing
#                           the change in mean brightness (light-robust change measure)
#       1200,x,43.21        object position: centroid of the pixels darker than DARK_T
#       1200,y,44.05        (only printed when the object is found)
#       1200,move,0.12      how far the object's centroid moved since the last frame, px
#       1200,objpx,63       number of object pixels (0 = object not found)
#
#   Freezing (DETECT = "track"):
#       the object is found AND its centroid moves less than MOVE_T px per frame,
#       continuously for at least MIN_BOUT_MS.
#   A hand or a shadow does not count as movement: they are not as dark as the
#   object, so they are not in the object mask and do not move its centroid.
#   (DETECT = "motion" switches back to the old pixel-sum rule with THRESHOLD.)
#
#       5400,state,1        freezing started
#       9800,state,0        moving again
#       9800,bout_ms,6400   length of the freezing bout that just ended
#
# RUN
#   Live view + log:  MicroPico: Upload project, MicroPico: Disconnect, then
#                     python laptop\live.py COM9 data\<name>.csv
# =============================================================================

PERIOD_MS = 100          # one frame every 100 ms = 10 frames per second
WARMUP_MS = 3000         # frames thrown away for the first 3 s while exposure settles
MIN_BOUT_MS = 2000       # stillness must last this long to count as freezing

DETECT = "track"         # "track" = object position (default), "motion" = old pixel-sum score

# --- object tracking (DETECT = "track") --------------------------------------
DARK_T = 65              # pixel darker than this = object. Snapshots 2 Dec: floor ~145,
                         # hand shadow on the floor 80-100, black object 40-60.
MIN_OBJ_PX = 8           # fewer object pixels than this = object not found (lost)
MOVE_T = 0.5             # centroid moving less than this (px per frame) = still.
                         # Starting value: check it with a recording of the still object.
X0, X1 = 3, 93           # region searched for the object (pixels), leaves out a
Y0, Y1 = 3, 93           # 3-pixel border at the frame edges

# --- old measures (kept in the log for comparison) ---------------------------
THRESHOLD = 5000         # DETECT = "motion": motion score below this = still
PIX_T = 20               # "changed": a pixel counts if it changed by more than this

import array
import time
import micropython
from camera import Camera, PixelFormat, FrameSize

W = 96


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
def changed_px(a, b, n: int, offset: int) -> int:
    # Number of pixels whose change, after removing the change in mean
    # brightness (offset), is larger than PIX_T grey levels.
    pa = ptr8(a)
    pb = ptr8(b)
    lim = int(PIX_T)
    c = 0
    for i in range(n):
        d = int(pa[i]) - int(pb[i]) - offset
        if d < 0:
            d = -d
        if d > lim:
            c += 1
    return c


@micropython.viper
def frame_sum(a, n: int) -> int:
    pa = ptr8(a)
    s = 0
    for i in range(n):
        s += int(pa[i])
    return s


@micropython.viper
def dark_blob(a, out):
    # Object mask = pixels darker than DARK_T inside the search region.
    # Writes into out: [pixel count, sum of x, sum of y].
    pa = ptr8(a)
    po = ptr32(out)
    lim = int(DARK_T)
    x0 = int(X0)
    x1 = int(X1)
    y0 = int(Y0)
    y1 = int(Y1)
    w = int(W)
    c = 0
    sx = 0
    sy = 0
    for y in range(y0, y1):
        row = y * w
        for x in range(x0, x1):
            if int(pa[row + x]) < lim:
                c += 1
                sx += x
                sy += y
    po[0] = c
    po[1] = sx
    po[2] = sy


def grab(cam):
    img = bytes(cam.capture())   # copy out of the driver's buffer
    cam.free_buffer()
    return img


def run():
    cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)
    blob = array.array("i", [0, 0, 0])
    try:
        t_warm = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t_warm) < WARMUP_MS:
            grab(cam)
        prev = grab(cam)
        n = len(prev)
        prev_bright = frame_sum(prev, n) // n
        prev_xy = None           # last known object position
        t0 = time.ticks_ms()
        next_t = t0
        state = 0                # 0 = moving, 1 = freezing
        still_since = None       # time the object first became still
        print("timestamp_ms,sensor,value")
        while True:
            next_t = time.ticks_add(next_t, PERIOD_MS)
            img = grab(cam)
            t = time.ticks_diff(time.ticks_ms(), t0)

            score = frame_diff(img, prev, n)
            bright = frame_sum(img, n) // n
            changed = changed_px(img, prev, n, bright - prev_bright)
            prev = img
            prev_bright = bright
            print("{},motion,{}".format(t, score))
            print("{},bright,{}".format(t, bright))
            print("{},changed,{}".format(t, changed))

            dark_blob(img, blob)
            obj = blob[0]
            move = None
            if obj >= MIN_OBJ_PX:
                x = blob[1] / obj
                y = blob[2] / obj
                if prev_xy is not None:
                    move = ((x - prev_xy[0]) ** 2 + (y - prev_xy[1]) ** 2) ** 0.5
                prev_xy = (x, y)
                print("{},x,{:.2f}".format(t, x))
                print("{},y,{:.2f}".format(t, y))
                if move is not None:
                    print("{},move,{:.3f}".format(t, move))
            else:
                prev_xy = None
            print("{},objpx,{}".format(t, obj))

            if DETECT == "track":
                still = move is not None and move < MOVE_T
            else:
                still = score < THRESHOLD

            if still:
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
