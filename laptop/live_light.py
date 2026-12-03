#!/usr/bin/env python3
# live_light.py  -  P11 freezing detector, light-robust version  ·  runs on the LAPTOP
# =============================================================================
# WHAT IT DOES
#   Like live.py, but for board/light_log.py. It shows, live, how much of the
#   frame changed, counted two ways, and what the board made of it:
#
#   12.4 s  raw  8.80%  corrected  0.04% [#|----------]  light -6%  LIGHT   FREEZING  now 3.2 s  total  9.1 s  bouts 2
#
#     raw        % of the frame's pixels that changed, as is (board row rawchg)
#     corrected  % that changed after removing the light change of the whole
#                frame (board row changed). The bar and its "|" (= MOVE_PCT)
#                show this one: right of the "|" = moving.
#     light      change of the mean brightness since the previous frame
#     still / LIGHT / MOVING   the board's class for this frame
#
#   A line is printed every time freezing starts or ends.
#   With a file name, every CSV row is also saved (same format as live.py).
#   Ctrl-C stops the board and prints a summary that COMPARES two rules:
#     - light corrected (the board's rule): light changes do not break freezing
#     - raw pixels: what you would get if every light change counted as movement
#
#   MOVE_PCT, PIX_T and MIN_BOUT_MS are read from board/light_log.py, so they
#   match the board - as long as that file is uploaded (MicroPico: Upload project).
#
# BEFORE YOU RUN IT
#   MicroPico: Upload project   (puts board/light_log.py on the board)
#   MicroPico: Disconnect       (only one program can hold the serial port)
#
# RUN
#   python laptop\live_light.py COM9                        live view only
#   python laptop\live_light.py COM9 data\light_run1.csv    live view + save the log
# =============================================================================

import os
import re
import statistics
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is missing - run:  pip install pyserial")

BOARD_PROGRAM = "light_log.py"
BAUD = 115200
HEADER = "timestamp_ms,sensor,value"
ROW = re.compile(r"^(\d+),([A-Za-z_]\w*),(-?\d+(?:\.\d+)?)$")
HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_FILE = os.path.join(HERE, "..", "board", BOARD_PROGRAM)
N_PIX = 96 * 96               # pixels in one frame
BAR_LEN = 16
BAR_AT_THRESHOLD = 4          # the "|" sits here; full bar = 4x MOVE_PCT

STILL, LIGHT, MOVING = 0, 1, 2
GREEN, YELLOW, CYAN, BOLD, RESET = "\033[92m", "\033[93m", "\033[96m", "\033[1m", "\033[0m"


def read_setting(name, default):
    # Read e.g. MOVE_PCT = 0.3 from board/light_log.py
    try:
        with open(BOARD_FILE, encoding="utf-8") as f:
            for line in f:
                m = re.match(r'^\s*%s\s*=\s*("[^"]*"|[0-9.]+)' % name, line)
                if m:
                    v = m.group(1)
                    if v.startswith('"'):
                        return v.strip('"')
                    return float(v) if "." in v else int(v)
    except OSError:
        pass
    return default


MOVE_PCT = read_setting("MOVE_PCT", 0.1)
PIX_T = read_setting("PIX_T", 20)
MIN_BOUT_MS = read_setting("MIN_BOUT_MS", 2000)
MOVE_PX = max(1, int(N_PIX * MOVE_PCT / 100 + 0.5))   # same rounding as the board


def pct(px):
    return 100.0 * px / N_PIX


def bar(value, limit):
    n = int(round(value / limit * BAR_AT_THRESHOLD))
    n = max(0, min(BAR_LEN, n))
    cells = ["#" if i < n else "-" for i in range(BAR_LEN)]
    cells.insert(BAR_AT_THRESHOLD, "|")
    return "".join(cells)


def freezing_bouts(frames):
    # frames: list of (t_ms, is_still). Same rule as the board: still for at
    # least MIN_BOUT_MS = freezing; the first not-still frame ends the bout.
    # Returns (finished bout lengths in ms, length of a bout still running at the end).
    bouts = []
    still_since = None
    state = 0
    for t, still in frames:
        if still:
            if still_since is None:
                still_since = t
            if state == 0 and t - still_since >= MIN_BOUT_MS:
                state = 1
        else:
            if state == 1:
                bouts.append(t - still_since)
                state = 0
            still_since = None
    ongoing = frames[-1][0] - still_since if state == 1 and frames else 0
    return bouts, ongoing


def wait_for_prompt(ser):
    # Opening the port resets this board; wait until MicroPython answers ">>>".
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
            sys.exit("No MicroPython prompt after 15 s. Press RST, check MicroPico is disconnected, try again.")


def main():
    if os.name == "nt":
        os.system("")            # switch on colours in the Windows console
    if len(sys.argv) < 2:
        sys.exit("usage:  python laptop\\live_light.py COM9 [data\\name.csv]")
    port = sys.argv[1]
    outfile = sys.argv[2] if len(sys.argv) > 2 else None

    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, BAUD, 0.5
    ser.dtr = False
    ser.rts = False
    try:
        ser.open()
    except serial.SerialException as e:
        sys.exit("cannot open {}: {}\nIs MicroPico still connected? Disconnect it first.".format(port, e))

    print("light_log: moving = at least {}% of the frame ({} px) changed by > {} grey levels "
          "after removing the light change; MIN_BOUT_MS = {} (from board/{})".format(
              MOVE_PCT, MOVE_PX, PIX_T, MIN_BOUT_MS, BOARD_PROGRAM))
    print("starting the board (about 5 s: boot + 3 s camera warm-up) ...")
    wait_for_prompt(ser)
    time.sleep(0.3)
    ser.reset_input_buffer()
    ser.write("exec(open('{}').read())\r".format(BOARD_PROGRAM).encode())

    f = None
    if outfile:
        os.makedirs(os.path.dirname(outfile) or ".", exist_ok=True)
        f = open(outfile, "w", newline="")
        f.write(HEADER + "\n")
        print("saving to " + outfile)
    print("Ctrl-C to stop\n")

    state = 0
    freeze_start = None          # ms when the current freezing bout began
    bouts = []                   # finished bout lengths reported by the board, ms
    frames = []                  # one entry per frame: (t, rawchg, changed, cls)
    t = 0
    bright = prev_bright = None
    raw = local = 0
    cls = STILL
    light_in_freezing = 0        # light changes that happened during a freezing bout
    last_cls = STILL
    try:
        while True:
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if not line:
                continue
            m = ROW.match(line)
            if not m:
                if line in (HEADER, ">>>", "stopped") or "exec(open(" in line:
                    continue
                print("\n[board] " + line)
                continue
            if f:
                f.write(line + "\n")
            t, sensor, value = int(m.group(1)), m.group(2), float(m.group(3))

            if sensor == "bright":
                prev_bright, bright = bright, value
            elif sensor == "rawchg":
                raw = value
            elif sensor == "changed":
                local = value
            elif sensor == "cls":
                cls = int(value)
                frames.append((t, raw, local, cls))
                if cls == LIGHT and last_cls != LIGHT and state == 1:
                    light_in_freezing += 1
                last_cls = cls
            elif sensor == "state" and value == 1:
                state = 1
                freeze_start = t - MIN_BOUT_MS
                print("\r\033[2K{}{:7.1f} s  >>> FREEZING (still since {:.1f} s){}".format(
                    GREEN, t / 1000, freeze_start / 1000, RESET))
            elif sensor == "state" and value == 0:
                state = 0
            elif sensor == "bout_ms":
                bouts.append(value)
                freeze_start = None
                print("\r\033[2K{}{:7.1f} s  <<< moving again - freezing bout lasted {:.1f} s{}".format(
                    YELLOW, t / 1000, value / 1000, RESET))

            if sensor in ("cls", "state", "bout_ms"):
                now = (t - freeze_start) / 1000 if state and freeze_start is not None else 0.0
                total = (sum(bouts) / 1000) + now
                if bright and prev_bright:
                    dlight = "{:+3.0f}%".format(100.0 * (bright - prev_bright) / prev_bright)
                else:
                    dlight = "  - "
                kind = {STILL: "still ", LIGHT: CYAN + "LIGHT " + RESET, MOVING: "MOVING"}.get(cls, "?     ")
                label = GREEN + "FREEZING" + RESET if state else "moving  "
                sys.stdout.write("\r\033[2K{:6.1f} s  raw {:5.2f}%  corrected {:5.2f}% [{}]  light {}  {}  {}  now {:4.1f} s  total {:5.1f} s  bouts {} ".format(
                    t / 1000, pct(raw), pct(local), bar(local, MOVE_PX), dlight, kind, label,
                    now, total, len(bouts)))
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        if f:
            f.close()

    ser.write(b"\x03")
    time.sleep(0.5)
    ser.close()

    # ---- summary ---------------------------------------------------------
    duration = t / 1000
    ongoing = (t - freeze_start) if state and freeze_start is not None else 0
    all_bouts = bouts + ([ongoing] if ongoing else [])
    total = sum(all_bouts) / 1000
    print("\n\n" + BOLD + "Session summary" + RESET)
    print("  recording length     {:.1f} s ({} frames)".format(duration, len(frames)))
    print("  rule                 moving = corrected change >= {}% of the frame ({} px), "
          "minimum bout {:.1f} s".format(MOVE_PCT, MOVE_PX, MIN_BOUT_MS / 1000))
    print("  freezing bouts       {}{}".format(len(all_bouts), " (last one still running at stop)" if ongoing else ""))
    if all_bouts:
        print("  bout lengths (s)     " + ", ".join("{:.1f}".format(b / 1000) for b in all_bouts))
        print("  median bout          {:.1f} s".format(statistics.median(all_bouts) / 1000))
    print("  total freezing       {:.1f} s = {:.0f}% of the recording".format(
        total, 100 * total / duration if duration else 0))

    if len(frames) > 2:
        times = [fr[0] for fr in frames]
        gaps = [b - a for a, b in zip(times, times[1:])]
        med = statistics.median(gaps)
        print("  frame interval       median {:.0f} ms (min {}, max {}) = {:.1f} frames/s".format(
            med, min(gaps), max(gaps), 1000 / med))
        late = sum(1 for g in gaps if g > 1.5 * med)
        if late:
            print("                       {} gap(s) longer than 1.5x the median: frames were missed".format(late))

    if frames:
        n = len(frames)
        counts = [sum(1 for fr in frames if fr[3] == c) for c in (STILL, LIGHT, MOVING)]
        print("  frame classes        still {} ({:.0f}%), light {} ({:.0f}%), moving {} ({:.0f}%)".format(
            counts[0], 100 * counts[0] / n, counts[1], 100 * counts[1] / n, counts[2], 100 * counts[2] / n))
        raws = [fr[1] for fr in frames]
        locs = [fr[2] for fr in frames]
        print("  changed pixels       raw: median {:.2f}%, max {:.2f}%   corrected: median {:.2f}%, max {:.2f}%".format(
            pct(statistics.median(raws)), pct(max(raws)), pct(statistics.median(locs)), pct(max(locs))))
        light_frames = [fr for fr in frames if fr[3] == LIGHT]
        if light_frames:
            print("  light frames         raw change up to {:.2f}%, left after correction up to {:.2f}%".format(
                pct(max(fr[1] for fr in light_frames)), pct(max(fr[2] for fr in light_frames))))
        print("  light changes during freezing: {} (freezing went on through them)".format(light_in_freezing))

        # ---- the same recording, two rules ----
        robust_b, robust_on = freezing_bouts([(fr[0], fr[3] != MOVING) for fr in frames])
        raw_b, raw_on = freezing_bouts([(fr[0], fr[1] < MOVE_PX) for fr in frames])
        print("\n" + BOLD + "Same recording, two rules" + RESET)
        for name, b, on in (("light corrected (board)", robust_b, robust_on),
                            ("raw pixels             ", raw_b, raw_on)):
            allb = b + ([on] if on else [])
            tot = sum(allb) / 1000
            print("  {}  freezing {:6.1f} s = {:3.0f}%   bouts {:2d}   median bout {}".format(
                name, tot, 100 * tot / duration if duration else 0, len(allb),
                "{:.1f} s".format(statistics.median(allb) / 1000) if allb else "-"))
        print("  (raw pixels = every light change counted as movement)")
    if outfile:
        print("\n  log saved            " + outfile)


if __name__ == "__main__":
    main()
