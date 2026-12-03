# shadow_log.py  -  P11 freezing detector, shadow-robust tracking, runs on the ESP32-S3-CAM
# =============================================================================
# WHAT IT DOES
#   Same idea as motion_log.py with DETECT = "track" (find the dark object, follow
#   its centroid, freezing = object stays put for MIN_BOUT_MS), but the object is
#   found in a way that a shadow, e.g. of your arm, does not change.
#
#   WHY THE OLD MASK BREAKS
#     Old rule: object = every pixel darker than DARK_T (65). In the snapshots
#     of 2 Dec the object is 40-65, but other things are only a little brighter:
#     the dark strip at the top edge 68-85, the breadboard holes from about 90.
#     A shadow makes everything under it 30-50 % darker, so these drop below 65,
#     join the mask and pull the centroid away: a big "move" while the object
#     stands still.
#
#   FOUR CHANGES
#   1. Darker than its SURROUNDINGS, not darker than a fixed number.
#      A pixel belongs to the object if it is darker than REL_T x the mean of
#      the (2R+1) x (2R+1) square around it (and darker than DARK_MAX).
#      A shadow darkens a pixel AND its surroundings by the same factor, so this
#      ratio does not change: the object stays object, the breadboard holes and
#      the dark strip stay background, with or without a shadow. The same holds
#      for the lamp and for auto-exposure.
#   2. Only ONE blob is the object: the connected group of dark pixels nearest
#      to where the object was last seen (at the start: the darkest one).
#      It is searched within +-WIN px of the last position; other dark things
#      there (a sleeve, finger gaps) are ignored unless they touch the object.
#      If nothing is found there, the whole frame is searched.
#   3. Size check. The object's area (pixel count) is learned while tracking.
#      If the blob is much smaller or bigger than that (AREA_LOW, AREA_HIGH:
#      a hand covered part of it, or a sleeve touches it), the frame is not
#      trusted: the position is not updated and the freezing state is kept
#      ("held"), for at most HOLD_MAX_MS. After that the frame counts as not
#      still (we cannot see the object). The learned area is kept, so a hand
#      or a sleeve is never learned as the object; only after RELEARN_MS of
#      untrusted frames is the area learned again.
#   4. Still = stays within STAY_R px of the point where it stopped (the anchor),
#      not "moved less than 0.5 px since the last frame" as in motion_log.py.
#      When a shadow edge crosses the object, the centroid wobbles back and
#      forth around one point; that never adds up to STAY_R. Real movement adds
#      up, and slow creeping of less than 0.5 px per frame is caught too.
#      The centroid is also weighted by darkness: pixels that only just count
#      as object (e.g. at a shadow edge) hardly move it.
#
#   Rows, workshop format  timestamp_ms,sensor,value  (same as motion_log.py, plus flag):
#       1200,motion,18342   sum of |pixel difference| (kept for comparison and timing)
#       1200,bright,144     mean brightness 0-255
#       1200,x,43.21        object centroid (only when the frame is trusted)
#       1200,y,44.05
#       1200,move,0.12      centroid movement since the last trusted frame, px
#       1200,dist,0.40      distance from the anchor (where the object stopped), px
#       1200,flag,0         0 = ok, 1 = held (size check failed), 2 = object lost
#       1200,objpx,31       pixels in the object blob
#       5400,state,1        freezing started
#       9800,state,0        moving again
#       9800,bout_ms,6400   length of the freezing bout that just ended
#
# RUN
#   MicroPico: Upload project, MicroPico: Disconnect, then
#   python laptop\live_shadow.py COM9 data\<name>.csv
# =============================================================================

PERIOD_MS = 100          # one frame every 100 ms = 10 frames per second
WARMUP_MS = 3000         # frames thrown away for the first 3 s while exposure settles
MIN_BOUT_MS = 2000       # stillness must last this long to count as freezing
STAY_R = 1.5             # still = centroid within 1.5 px of where the object stopped

# --- finding the object ---------------------------------------------------------
R = 8                    # local mean over a 17 x 17 square (must be bigger than the object)
REL_T = 0.65             # object pixel: darker than 0.65 x its local mean.
                         # Snapshots 2 Dec: object 40-65 on ~115 (ratio ~0.35-0.55),
                         # breadboard holes ~0.8-0.9 of their surroundings.
DARK_MAX = 100           # and darker than this (keeps the bright texture out quickly)
MIN_OBJ_PX = 8           # fewer object pixels than this = object not found (lost)
WIN = 15                 # search +-15 px around the last position
X0, X1 = 3, 93           # region searched when the object is lost (pixels); leaves
Y0, Y1 = 3, 93           # out a 3-pixel border at the frame edges

# --- size check ----------------------------------------------------------------
AREA_LOW = 0.7           # blob smaller than 0.7 x the learned area = not trusted
AREA_HIGH = 1.6          # blob larger than 1.6 x the learned area = not trusted
                         # (the button's area varies by about +-10 % between frames)
HOLD_MAX_MS = 1000       # keep the state through untrusted frames for at most this long;
                         # after that the frame counts as "not still"
RELEARN_MS = 5000        # untrusted for this long: learn the object's area again

import array
import time
import micropython
from camera import Camera, PixelFormat, FrameSize

W = 96
REL_1024 = int(REL_T * 1024)
OK, HELD, LOST = 0, 1, 2


@micropython.viper
def frame_diff(a, b, n: int) -> int:
    # Sum of absolute differences between two frames (old motion score).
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
def integral(a, ii):
    # Integral image: ii[(y+1)*97 + x+1] = sum of all pixels above and left of
    # (x, y), inclusive. Row 0 and column 0 stay 0. With it, the sum of any
    # square is 4 lookups, so the local mean costs the same for any R.
    pa = ptr8(a)
    pi = ptr32(ii)
    w = int(W)
    w1 = w + 1
    for y in range(w):
        s = 0
        for x in range(w):
            s += int(pa[y * w + x])
            pi[(y + 1) * w1 + x + 1] = pi[y * w1 + x + 1] + s


@micropython.viper
def mask_px(a, ii, box, m) -> int:
    # Object candidates inside box = [x0, x1, y0, y1]: pixels darker than
    # DARK_MAX and darker than REL_T x the mean of the (2R+1)^2 square around
    # them. m[i] = weight: roughly how many grey levels darker than that limit
    # (1 or more); 0 = not object. Returns the number of candidate pixels.
    # (No / or % here: viper code on the board only uses + - * and shifts.)
    pa = ptr8(a)
    pi = ptr32(ii)
    pb = ptr32(box)
    pm = ptr16(m)
    w = int(W)
    w1 = w + 1
    r = int(R)
    rel = int(REL_1024)
    dmax = int(DARK_MAX)
    c = 0
    for y in range(pb[2], pb[3]):
        ya = y - r
        yb = y + r + 1
        if ya < 0:
            ya = 0
        if yb > w:
            yb = w
        for x in range(pb[0], pb[1]):
            i = y * w + x
            pm[i] = 0
            p = int(pa[i])
            if p < dmax:
                xa = x - r
                xb = x + r + 1
                if xa < 0:
                    xa = 0
                if xb > w:
                    xb = w
                area = (yb - ya) * (xb - xa)
                s = pi[yb * w1 + xb] - pi[ya * w1 + xb] - pi[yb * w1 + xa] + pi[ya * w1 + xa]
                # p < REL_T x s / area, without dividing:  p*area*1024 < rel*s
                d = rel * s - p * area * 1024
                if d > 0:
                    pm[i] = (d >> 18) + 1            # about how many grey levels darker than the limit
                    c += 1
    return c


@micropython.viper
def pick_seed(m, box, cx: int, cy: int) -> int:
    # The candidate pixel nearest to (cx, cy); with cx < 0, the darkest one.
    # Returns it packed as (y << 8) | x, or -1 if there is none.
    pm = ptr16(m)
    pb = ptr32(box)
    w = int(W)
    best = -1
    best_v = 0
    for y in range(pb[2], pb[3]):
        for x in range(pb[0], pb[1]):
            i = y * w + x
            v = pm[i]
            if v > 0:
                if cx < 0:
                    score = v                                 # darker = better
                else:
                    score = 100000 - (x - cx) * (x - cx) - (y - cy) * (y - cy)   # nearer = better
                if best < 0 or score > best_v:
                    best = (y << 8) | x
                    best_v = score
    return best


@micropython.viper
def blob_at(m, box, seed: int, stack, out):
    # The connected blob (8 neighbours) of candidates that contains seed
    # (packed (y << 8) | x, as from pick_seed).
    # Other dark things in the box that do not touch it are ignored.
    # Writes out = [pixel count, total weight, sum w*x, sum w*y].
    pm = ptr16(m)
    ps = ptr32(stack)
    pb = ptr32(box)
    po = ptr32(out)
    w = int(W)
    x0 = pb[0]
    x1 = pb[1]
    y0 = pb[2]
    y1 = pb[3]
    c = 0
    sw = 0
    sx = 0
    sy = 0
    top = 0
    x = seed & 255
    y = seed >> 8
    v = pm[y * w + x]
    pm[y * w + x] = 0            # 0 = taken
    c += 1
    sw += v
    sx += v * x
    sy += v * y
    ps[top] = seed
    top += 1
    while top > 0:
        top -= 1
        k = ps[top]
        x = k & 255
        y = k >> 8
        for dy in range(-1, 2):
            yy = y + dy
            if y0 <= yy and yy < y1:
                for dx in range(-1, 2):
                    xx = x + dx
                    if x0 <= xx and xx < x1:
                        j = yy * w + xx
                        v = pm[j]
                        if v > 0:
                            pm[j] = 0
                            c += 1
                            sw += v
                            sx += v * xx
                            sy += v * yy
                            ps[top] = (yy << 8) | xx
                            top += 1
    po[0] = c
    po[1] = sw
    po[2] = sx
    po[3] = sy


def grab(cam):
    img = bytes(cam.capture())   # copy out of the driver's buffer
    cam.free_buffer()
    return img


def set_box(box, pos):
    # Search window: +-WIN around pos, or the whole region if pos is None.
    if pos is None:
        box[0], box[1], box[2], box[3] = X0, X1, Y0, Y1
    else:
        cx, cy = int(pos[0]), int(pos[1])
        box[0] = max(X0, cx - WIN)
        box[1] = min(X1, cx + WIN + 1)
        box[2] = max(Y0, cy - WIN)
        box[3] = min(Y1, cy + WIN + 1)


def run():
    cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)
    blob = array.array("i", [0, 0, 0, 0])
    box = array.array("i", [X0, X1, Y0, Y1])
    ii = array.array("i", [0] * ((W + 1) * (W + 1)))
    m = array.array("H", [0] * (W * W))          # candidate weights
    stack = array.array("i", [0] * (W * W))      # for the flood fill
    try:
        t_warm = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t_warm) < WARMUP_MS:
            grab(cam)
        prev = grab(cam)
        n = len(prev)
        last_pos = None          # last trusted object position
        anchor = None            # position where the object stopped
        found_last = False       # was the object found near last_pos in the last frame?
        ref_area = None          # learned object area, px
        bad_since = None         # time the current run of untrusted frames began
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
            prev = img
            print("{},motion,{}".format(t, score))
            print("{},bright,{}".format(t, bright))

            # ---- find the object ----
            integral(img, ii)
            set_box(box, last_pos if found_last else None)
            cand = mask_px(img, ii, box, m)
            if cand == 0 and found_last:
                set_box(box, None)               # nothing near the last position: search everywhere
                cand = mask_px(img, ii, box, m)
            seed = -1
            if cand > 0:
                if last_pos is None:
                    seed = pick_seed(m, box, -1, -1)                       # start: darkest blob
                else:
                    seed = pick_seed(m, box, int(last_pos[0]), int(last_pos[1]))   # blob nearest to where it was
            if seed >= 0:
                blob_at(m, box, seed, stack, blob)
            else:
                blob[0] = blob[1] = blob[2] = blob[3] = 0
            obj = blob[0]

            if obj < MIN_OBJ_PX:
                flag = LOST
                found_last = False
            elif ref_area is not None and not (AREA_LOW * ref_area <= obj <= AREA_HIGH * ref_area):
                flag = HELD
                found_last = True
            else:
                flag = OK
                found_last = True

            move = None
            dist = None
            if flag == OK:
                x = blob[2] / blob[1]          # darkness-weighted centroid
                y = blob[3] / blob[1]
                if last_pos is not None:
                    move = ((x - last_pos[0]) ** 2 + (y - last_pos[1]) ** 2) ** 0.5
                last_pos = (x, y)
                if anchor is not None:
                    dist = ((x - anchor[0]) ** 2 + (y - anchor[1]) ** 2) ** 0.5
                ref_area = obj if ref_area is None else ref_area + (obj - ref_area) / 8
                print("{},x,{:.2f}".format(t, x))
                print("{},y,{:.2f}".format(t, y))
                if move is not None:
                    print("{},move,{:.3f}".format(t, move))
                if dist is not None:
                    print("{},dist,{:.3f}".format(t, dist))
            print("{},flag,{}".format(t, flag))
            print("{},objpx,{}".format(t, obj))

            # ---- still or not ----
            if flag == OK:
                bad_since = None
                if dist is not None and dist < STAY_R:
                    still = True
                else:
                    still = False
                    anchor = last_pos            # it moved: the next stop is measured from here
            else:
                if bad_since is None:
                    bad_since = t
                if t - bad_since < HOLD_MAX_MS:
                    still = None                 # not trusted: keep the state as it is
                else:
                    still = False                # cannot see the object for too long: not freezing
                if t - bad_since >= RELEARN_MS:
                    ref_area = None              # size wrong for a long time: learn it again

            if still is True:
                if still_since is None:
                    still_since = t
                if state == 0 and t - still_since >= MIN_BOUT_MS:
                    state = 1
                    print("{},state,1".format(t))
            elif still is False:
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
