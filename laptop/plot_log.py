#!/usr/bin/env python3
# plot_log.py  -  runs on the LAPTOP, not the board  ·  used from Day 2 onward
# =============================================================================
# WHAT IT DOES
#   Reads any log in the workshop format
#
#       timestamp_ms,sensor,value
#       1022,ldr,43210
#       1072,pot,32860
#
#   and, for each sensor in it:
#     - plots value against time (one panel per sensor)
#     - plots the time between consecutive samples - the sampling rate you
#       actually got, not the one you asked for
#     - prints a summary: rows, duration, interval, mean, SD, min, max
#
#   The figure is also saved next to the CSV, as <file>.png.
#
#   Works on the file captured by d2-02-capture-laptop.py, and on d2_log.csv
#   copied off the board. Text after a '#' on a row is ignored, so the
#   beam-break and event-detector logs work too.
#
# BEFORE YOU RUN IT
#   Python 3 on the laptop, plus:   pip install matplotlib
#   (or: pip install -r requirements.txt)
#
# RUN
#   python plot_log.py pair07_ldr_lit.csv
#   python plot_log.py pair07_ldr_lit.csv --volts     ADC counts -> volts (approx.)
#   python plot_log.py a.csv b.csv                    several files, one figure each
# =============================================================================

import os
import statistics
import sys

try:
    import matplotlib.pyplot as plt
except ImportError:
    sys.exit("matplotlib is missing - run:  pip install matplotlib")

ADC_FULL_SCALE = 65535   # read_u16()
ADC_VOLTS = 3.3          # roughly; the ESP32-S3 ADC is not perfectly linear near the ends


def read_log(path):
    """Return {sensor: ([t_s, ...], [value, ...])} and a count of skipped lines."""
    data = {}
    skipped = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()      # drop comments
            if not line or line.startswith("timestamp_ms"):
                continue
            parts = line.split(",")
            if len(parts) != 3:
                skipped += 1
                continue
            try:
                t_ms = int(parts[0])
                value = float(parts[2])
            except ValueError:
                skipped += 1
                continue
            ts, vs = data.setdefault(parts[1].strip(), ([], []))
            ts.append(t_ms / 1000.0)
            vs.append(value)
    return data, skipped


def summarise(name, ts, vs, unit):
    n = len(vs)
    duration = ts[-1] - ts[0] if n > 1 else 0.0
    gaps = [(b - a) * 1000.0 for a, b in zip(ts, ts[1:])]
    sd = statistics.stdev(vs) if n > 1 else 0.0
    if gaps:
        gap_txt = "{:6.1f} {:6.1f} {:6.1f}".format(statistics.mean(gaps), min(gaps), max(gaps))
    else:
        gap_txt = "     -      -      -"
    print("{:14s} {:6d} {:8.1f}  {}  {:10.3f} {:9.3f} {:10.3f} {:10.3f}  {}".format(
        name, n, duration, gap_txt, statistics.mean(vs), sd, min(vs), max(vs), unit))
    return gaps


def plot_file(path, volts):
    data, skipped = read_log(path)
    if not data:
        print("{}: no rows in timestamp_ms,sensor,value format".format(path))
        return

    unit = "V" if volts else "counts"
    if volts:
        for name in data:
            ts, vs = data[name]
            data[name] = (ts, [v * ADC_VOLTS / ADC_FULL_SCALE for v in vs])

    print("")
    print(path + ("   ({} lines skipped)".format(skipped) if skipped else ""))
    print("{:14s} {:>6s} {:>8s}  {:>6s} {:>6s} {:>6s}  {:>10s} {:>9s} {:>10s} {:>10s}".format(
        "sensor", "rows", "dur_s", "dt_ms", "min", "max", "mean", "SD", "min", "max"))

    names = sorted(data)
    fig, axes = plt.subplots(len(names), 2, figsize=(11, 2.6 * len(names) + 0.6),
                             squeeze=False, gridspec_kw={"width_ratios": [3, 1]})
    for row, name in enumerate(names):
        ts, vs = data[name]
        gaps = summarise(name, ts, vs, unit)

        ax = axes[row][0]
        if row > 0:
            ax.sharex(axes[0][0])
        ax.plot(ts, vs, linewidth=1, marker="." if len(vs) < 200 else None)
        ax.set_ylabel("{}\n({})".format(name, unit))
        ax.grid(alpha=0.3)
        if row == len(names) - 1:
            ax.set_xlabel("time since start (s)")

        ax = axes[row][1]
        if gaps:
            ax.hist(gaps, bins=30)
        ax.set_ylabel("samples")
        ax.grid(alpha=0.3)
        if row == 0:
            ax.set_title("time between samples", fontsize=10)
        if row == len(names) - 1:
            ax.set_xlabel("interval (ms)")

    fig.suptitle(os.path.basename(path))
    fig.tight_layout()
    out = os.path.splitext(path)[0] + ".png"
    fig.savefig(out, dpi=120)
    print("figure saved to " + out)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    volts = "--volts" in sys.argv
    if not args:
        sys.exit("usage:  python plot_log.py LOGFILE.csv [more.csv ...] [--volts]")
    for path in args:
        plot_file(path, volts)
    plt.show()


if __name__ == "__main__":
    main()
