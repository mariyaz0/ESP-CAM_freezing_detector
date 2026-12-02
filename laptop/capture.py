#!/usr/bin/env python3
# capture.py  -  P11 freezing detector  ·  runs on the LAPTOP, not the board
# Adapted from the workshop tool laptop-tools/d2-02-capture-laptop.py:
# it now starts board/motion_log.py instead of d2-02-csv-logging.py.
# =============================================================================
# WHAT IT DOES
#   Starts the logging program on the board and saves every CSV row the board
#   prints into a file on the laptop:
#
#       timestamp_ms,sensor,value
#       1022,ldr,43210
#       1072,pot,32860
#
#   Same three columns as the board's own d2_log.csv, so the same plotting
#   script reads either file.  Anything else the board prints (errors, the
#   ">>>" prompt, "stopped - ...") goes to the screen, not into the file.
#
# WHEN TO USE THIS INSTEAD OF THE FILE ON THE BOARD
#   - long recordings that would fill the board's flash
#   - you want the data on the laptop as soon as you stop
#   The cable must stay plugged in and the laptop awake for the whole run.
#
# BEFORE YOU RUN IT
#   1. Python 3 on the laptop, plus:   pip install pyserial
#   2. Upload the board program once:  MicroPico: Upload project
#      (uploads everything in board/, including motion_log.py)
#   3. MicroPico: Disconnect  -  only one program can hold the serial port.
#
# RUN
#   python laptop\capture.py                           lists the serial ports
#   python laptop\capture.py COM8 data\NAME.csv       records until Ctrl-C
#
#   PORT is e.g.  COM5  (Windows)  or  /dev/cu.usbmodem1101  /  /dev/cu.wchusbserial1101  (Mac)
#   Name the file after what you recorded:  data\empty_arena_1min.csv
#
#   Ctrl-C on the laptop stops the recording AND the program on the board.
# =============================================================================

BOARD_PROGRAM = "motion_log.py"   # must already be on the board
BAUD = 115200
HEADER = "timestamp_ms,sensor,value"

import re
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial is missing - run:  pip install pyserial")

# A data row: integer time, one-word label, a number.
ROW = re.compile(r"^\d+,[A-Za-z_]\w*,-?\d+(\.\d+)?$")


def show_ports():
    print("Serial ports on this laptop:")
    for p in list_ports.comports():
        print("   {:28s} {}".format(p.device, p.description))
    print("")
    print("Unplug and replug the board: the port that disappears and comes back is yours.")
    print("Then:  python {} PORT OUTFILE.csv".format(sys.argv[0]))


def main():
    if len(sys.argv) < 3:
        show_ports()
        return
    port, outfile = sys.argv[1], sys.argv[2]

    # Open with DTR and RTS released. On ESP32 boards with a USB-to-serial chip
    # (CH343, CP2102) those two lines drive the reset and BOOT pins: left
    # asserted, they can hold the board in reset or restart it in download mode,
    # and then MicroPython never runs.
    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, BAUD, 0.2
    ser.dtr = False
    ser.rts = False
    try:
        ser.open()
    except serial.SerialException as e:
        sys.exit("cannot open {}: {}\n"
                 "Is MicroPico (or another terminal) still connected? Disconnect it first.".format(port, e))

    # Opening the port resets this camera board (its CH340 chip drives the
    # reset line), and MicroPython then needs several seconds to boot. So do not
    # wait a fixed time: keep sending Ctrl-C (stop a running program) and
    # Ctrl-B (leave MicroPico's raw REPL, whose prompt is ">" not ">>>") until
    # the normal REPL answers with ">>>", and only then start the logger.
    boot = ""
    deadline = time.time() + 15
    while True:
        ser.write(b"\x03\x02")
        time.sleep(0.5)
        boot += ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace")
        if "DOWNLOAD" in boot or "waiting for download" in boot:
            ser.close()
            sys.exit("The board started in download mode, not MicroPython.\n"
                     "Press its RST (reset) button once - not BOOT - and run this again.")
        if ">>>" in boot:
            break
        if time.time() > deadline:
            ser.close()
            print("Board said:\n" + (boot.strip() or "(nothing at all)"))
            sys.exit("No MicroPython prompt after 15 s.\n"
                     "Press RST on the board, check MicroPico is disconnected, and run this again.")
    time.sleep(0.3)
    ser.reset_input_buffer()
    ser.write("exec(open('{}').read())\r".format(BOARD_PROGRAM).encode())

    rows = 0
    t0 = time.time()
    hinted = False
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    print("recording {} -> {}   (started {}, Ctrl-C to stop)".format(port, outfile, started))

    with open(outfile, "w", newline="") as f:
        f.write(HEADER + "\n")
        try:
            while True:
                line = ser.readline().decode("utf-8", errors="replace").strip()
                if rows == 0 and not hinted and time.time() - t0 > 5:
                    hinted = True
                    print("\nNo data rows after 5 s. Check: is {} on the board? Press RST once, "
                          "then run this again.".format(BOARD_PROGRAM))
                # Keep data rows that carry a trailing comment ("1022,beam,0   # broken"),
                # saving only the three columns.
                if "#" in line and ROW.match(line.split("#", 1)[0].strip()):
                    line = line.split("#", 1)[0].strip()
                if not line or line == HEADER or "exec(open(" in line or line == ">>>":
                    continue                     # blank, header, or our own command echoed back
                if ROW.match(line):
                    f.write(line + "\n")
                    rows += 1
                    if rows % 40 == 0:
                        f.flush()
                        print("\r{:7d} rows   last: {:30s}".format(rows, line), end="", flush=True)
                else:
                    # Errors, prompts and messages from the board: show, do not save.
                    print("\n[board] " + line)
                    if "No such file" in line or "ENOENT" in line:
                        print("        -> upload {} to the board first (see the top of this file)".format(BOARD_PROGRAM))
        except KeyboardInterrupt:
            pass
        finally:
            f.flush()

    # Stop the board's loop too, so it flushes and closes its own d2_log.csv.
    ser.write(b"\x03")
    time.sleep(0.5)
    tail = ser.read(ser.in_waiting or 1).decode("utf-8", errors="replace").strip()
    ser.close()
    print("")
    if tail:
        print("[board] " + tail.replace("\n", "\n[board] "))
    print("saved {} rows to {}".format(rows, outfile))


if __name__ == "__main__":
    main()
