#!/usr/bin/env python3
# live.py  -  P11 freezing detector  ·  runs on the LAPTOP
# =============================================================================
# WHAT IT DOES
#   Starts board/motion_log.py on the camera board and shows, live:
#
#     time   motion score + bar   state      current bout   total freezing   bouts
#     12.4 s  motion  18,342 [####|######----]  moving    now  0.0 s  total 14.2 s  bouts 1
#
#   The "|" in the bar is the THRESHOLD: left of it = still, right of it = moving.
#   A line is printed every time freezing starts or ends.
#   If you give a file name, every CSV row is also saved there (same format
#   as capture.py), so one run gives you the live view AND the M2 log.
#   Ctrl-C stops the board and prints a summary of the session.
#
#   DETECT, MOVE_T, THRESHOLD and MIN_BOUT_MS are read from board/motion_log.py, so they match
#   the board - as long as that file is uploaded (MicroPico: Upload project).
#
# BEFORE YOU RUN IT
#   MicroPico: Disconnect   (only one program can hold the serial port)
#
# RUN
#   python laptop\live.py COM9                          live view only
#   python laptop\live.py COM9 data\m2_trials.csv       live view + save the log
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

BOARD_PROGRAM = "motion_log.py"
BAUD = 115200
HEADER = "timestamp_ms,sensor,value"
ROW = re.compile(r"^(\d+),([A-Za-z_]\w*),(-?\d+(?:\.\d+)?)$")
HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_FILE = os.path.join(HERE, "..", "board", "motion_log.py")
BAR_LEN = 24
BAR_AT_THRESHOLD = 6          # the "|" sits here; full bar = 4x THRESHOLD

GREEN, YELLOW, BOLD, RESET = "\033[92m", "\033[93m", "\033[1m", "\033[0m"


def read_setting(name, default):
    # Read e.g. THRESHOLD = 5000, MOVE_T = 0.5 or DETECT = "track" from board/motion_log.py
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


THRESHOLD = read_setting("THRESHOLD", 10000)
MIN_BOUT_MS = read_setting("MIN_BOUT_MS", 2000)
DETECT = read_setting("DETECT", "motion")
MOVE_T = read_setting("MOVE_T", 0.5)


def bar(score, limit):
    n = int(round(score / limit * BAR_AT_THRESHOLD))
    n = max(0, min(BAR_LEN, n))
    cells = ["#" if i < n else "-" for i in range(BAR_LEN)]
    cells.insert(BAR_AT_THRESHOLD, "|")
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
        sys.exit("usage:  python laptop\\live.py COM9 [data\\name.csv]")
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

    if DETECT == "track":
        print("DETECT = track: still = object moves < {} px per frame, MIN_BOUT_MS = {} (from board/motion_log.py)".format(MOVE_T, MIN_BOUT_MS))
    else:
        print("DETECT = motion: THRESHOLD = {}, MIN_BOUT_MS = {} (from board/motion_log.py)".format(THRESHOLD, MIN_BOUT_MS))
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
    motion = 0
    changed = 0
    changes = []
    x = y = None
    move = None
    moves = []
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
                motion = value
                motions.append(value)
                frame_times.append(t)
            elif sensor == "changed":
                changed = value
                changes.append(value)
                x = y = move = None
            elif sensor == "x":
                x = value
            elif sensor == "y":
                y = value
            elif sensor == "move":
                move = value
                moves.append(value)
            elif sensor == "objpx" and value == 0:
                lost += 1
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
                if DETECT == "track":
                    if x is None:
                        where = "object lost     "
                    else:
                        where = "x {:5.1f} y {:5.1f}".format(x, y)
                    sys.stdout.write("\r\033[2K{:7.1f} s  {}  move {:5.2f} px [{}]  {}  now {:5.1f} s  total {:6.1f} s  bouts {} ".format(
                        t / 1000, where, move or 0, bar(move or 0, MOVE_T), label, now, total, len(bouts)))
                else:
                    sys.stdout.write("\r\033[2K{:7.1f} s  motion {:>8,} [{}]  changed {:>5,} px  {}  now {:5.1f} s  total {:6.1f} s  bouts {} ".format(
                        t / 1000, int(motion), bar(motion, THRESHOLD), int(changed), label, now, total, len(bouts)))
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
    if DETECT == "track":
        print("  rule                 object moves < {} px per frame = still, minimum bout {:.1f} s".format(
            MOVE_T, MIN_BOUT_MS / 1000))
    else:
        print("  threshold            {} (motion score below = still), minimum bout {:.1f} s".format(
            THRESHOLD, MIN_BOUT_MS / 1000))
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
    if lost:
        print("  object not found     in {} frame(s)".format(lost))
    if changes:
        print("  changed pixels       median {:,.0f}, max {:,.0f} (of 9,216)".format(
            statistics.median(changes), max(changes)))
    if outfile:
        print("  log saved            " + outfile)


if __name__ == "__main__":
    main()
