#!/usr/bin/env python3
# live_shadow.py  -  P11 freezing detector, shadow-robust tracking  ·  runs on the LAPTOP
# =============================================================================
# WHAT IT DOES
#   Like live.py, but for board/shadow_log.py. It shows, live:
#
#     12.4 s  x  43.6 y  43.1  dist  0.31 px [#|-----------]  ok    FREEZING  now 3.2 s  total 9.1 s  bouts 2
#
#     x, y   object position (darkness-weighted centroid)
#     dist   distance from where the object stopped (the anchor). The "|" in the
#            bar is STAY_R: left of it = still, right of it = moving.
#     ok / HELD / LOST   ok = frame trusted; HELD = the object's mask suddenly got
#            much bigger or smaller (an arm or its shadow touched it), so the
#            frame is ignored and the state kept; LOST = object not found.
#
#   A line is printed every time freezing starts or ends.
#   With a file name, every CSV row is also saved (same format as live.py).
#   Ctrl-C stops the board and prints a summary, including how many frames
#   were held or lost.
#
#   STAY_R, MIN_BOUT_MS and HOLD_MAX_MS are read from board/shadow_log.py, so
#   they match the board - as long as that file is uploaded (MicroPico: Upload project).
#
# BEFORE YOU RUN IT
#   MicroPico: Upload project   (puts board/shadow_log.py on the board)
#   MicroPico: Disconnect       (only one program can hold the serial port)
#
# RUN
#   python laptop\live_shadow.py COM9                          live view only
#   python laptop\live_shadow.py COM9 data\shadow_run1.csv     live view + save the log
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

BOARD_PROGRAM = "shadow_log.py"
BAUD = 115200
HEADER = "timestamp_ms,sensor,value"
ROW = re.compile(r"^(\d+),([A-Za-z_]\w*),(-?\d+(?:\.\d+)?)$")
HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_FILE = os.path.join(HERE, "..", "board", BOARD_PROGRAM)
BAR_LEN = 16
BAR_AT_LIMIT = 4              # the "|" sits here; full bar = 4x STAY_R

GREEN, YELLOW, BOLD, RESET = "\033[92m", "\033[93m", "\033[1m", "\033[0m"


def read_setting(name, default):
    # Read e.g. STAY_R = 1.5 from board/shadow_log.py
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


MIN_BOUT_MS = read_setting("MIN_BOUT_MS", 2000)
STAY_R = read_setting("STAY_R", 1.5)
HOLD_MAX_MS = read_setting("HOLD_MAX_MS", 1000)
OK, HELD, LOST = 0, 1, 2


def bar(score, limit):
    n = int(round(score / limit * BAR_AT_LIMIT))
    n = max(0, min(BAR_LEN, n))
    cells = ["#" if i < n else "-" for i in range(BAR_LEN)]
    cells.insert(BAR_AT_LIMIT, "|")
    return "".join(cells)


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
        sys.exit("usage:  python laptop\\live_shadow.py COM9 [data\\name.csv]")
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

    print("shadow_log: still = object within {} px of where it stopped, MIN_BOUT_MS = {}, "
          "untrusted frames held for up to {} ms (from board/{})".format(STAY_R, MIN_BOUT_MS, HOLD_MAX_MS, BOARD_PROGRAM))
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
    bouts = []                   # finished bout lengths, ms
    motions = []
    frame_times = []             # board timestamp of every frame, ms
    t = 0
    x = y = None
    move = None
    moves = []
    dist = None
    flag = OK
    held = 0
    lost = 0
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

            if sensor == "motion":
                motions.append(value)
                frame_times.append(t)
                x = y = move = dist = None       # a new frame starts
            elif sensor == "dist":
                dist = value
            elif sensor == "flag":
                flag = int(value)
                if flag == HELD:
                    held += 1
                elif flag == LOST:
                    lost += 1
            elif sensor == "x":
                x = value
            elif sensor == "y":
                y = value
            elif sensor == "move":
                move = value
                moves.append(value)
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

            if sensor in ("objpx", "state", "bout_ms"):
                now = (t - freeze_start) / 1000 if state and freeze_start is not None else 0.0
                total = (sum(bouts) / 1000) + now
                label = GREEN + "FREEZING" + RESET if state else "moving  "
                where = "x {:5.1f} y {:5.1f}".format(x, y) if x is not None else "                "
                trust = {OK: "ok  ", HELD: YELLOW + "HELD" + RESET, LOST: YELLOW + "LOST" + RESET}.get(flag, "?   ")
                sys.stdout.write("\r\033[2K{:6.1f} s  {}  dist {:5.2f} px [{}]  {}  {}  now {:4.1f} s  total {:5.1f} s  bouts {} ".format(
                    t / 1000, where, dist or 0, bar(dist or 0, STAY_R), trust, label, now, total, len(bouts)))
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
    print("  recording length     {:.1f} s ({} frames)".format(duration, len(motions)))
    print("  rule                 still = within {} px of where the object stopped, minimum bout {:.1f} s".format(
        STAY_R, MIN_BOUT_MS / 1000))
    print("  freezing bouts       {}{}".format(len(all_bouts), " (last one still running at stop)" if ongoing else ""))
    if all_bouts:
        print("  bout lengths (s)     " + ", ".join("{:.1f}".format(b / 1000) for b in all_bouts))
        print("  median bout          {:.1f} s".format(statistics.median(all_bouts) / 1000))
    print("  total freezing       {:.1f} s = {:.0f}% of the recording".format(
        total, 100 * total / duration if duration else 0))
    if len(frame_times) > 2:
        gaps = [b - a for a, b in zip(frame_times, frame_times[1:])]
        med = statistics.median(gaps)
        print("  frame interval       median {:.0f} ms (min {}, max {}) = {:.1f} frames/s".format(
            med, min(gaps), max(gaps), 1000 / med))
        late = sum(1 for g in gaps if g > 1.5 * med)
        if late:
            print("                       {} gap(s) longer than 1.5x the median: frames were missed".format(late))
    if motions:
        print("  motion score         median {:,.0f}, max {:,.0f}".format(
            statistics.median(motions), max(motions)))
    if moves:
        print("  object movement      median {:.2f} px/frame, max {:.2f}; path length {:.0f} px".format(
            statistics.median(moves), max(moves), sum(moves)))
    n = len(motions)
    if n:
        print("  untrusted frames     held {} ({:.0f}%), lost {} ({:.0f}%)  - state kept for up to {:.1f} s".format(
            held, 100 * held / n, lost, 100 * lost / n, HOLD_MAX_MS / 1000))
    if outfile:
        print("  log saved            " + outfile)


if __name__ == "__main__":
    main()
