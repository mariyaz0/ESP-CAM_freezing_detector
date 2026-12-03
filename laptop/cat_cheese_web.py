#!/usr/bin/env python3
# cat_cheese_web.py  -  Cat & mouse: the cheese hunt, with a game screen in the browser
#                       runs on the LAPTOP
# =============================================================================
# THE GAME (3 rounds)
#   Players look at the game screen in the browser. Cheese appears there, and
#   only there. They move the paper mouse on the white sheet with a stick; the
#   dot on the screen follows it. Reach the cheese: +10 points, a chirp, and a
#   new piece appears somewhere else.
#
#   Every round:
#     1. The cat sleeps. Collect cheese. After CHEESE_TO_WAKE pieces in this round
#        it wakes up at a random moment (or after SLEEP_MAX_S anyway).
#     2. A warning tone: FREEZE! The warning gets shorter every round:
#        0.7 s, 0.5 s, 0.3 s (WARN_MS).
#     3. The cat watches. Move more than CATCH_R px and you are caught: game over.
#        Stay still: +20 points.
#   Survive all 3 rounds: you WIN.
#
#   The tricky cat (more often in later rounds):
#     - double look: it turns away for a moment, then turns back WITHOUT a tone
#       and watches again. Survive it: +10 extra.
#     - peek: in the middle of its sleep it looks for half a second WITHOUT a
#       tone. A peek only catches a mouse that runs (moves more than PEEK_CATCH_R).
#
#   Leaderboard: winners first, then more points, then the faster game.
#   For science: every round logs the freeze latency (tone -> last movement).
#
# HOW TO START
#   Double-click start_game.bat in the project folder. Or in a terminal:
#     python laptop\cat_cheese_web.py                finds both boards by their USB chips
#     python laptop\cat_cheese_web.py COM9 COM10     camera port, cat port
#     python laptop\cat_cheese_web.py --sim          no boards: the computer mouse is the
#                                                    paper mouse, Space = the START button
#   The game opens in the browser at http://localhost:8765  (F11 = full screen).
#   The game starts ONLY with the START button on the cat box.
#
# BEFORE YOU START (with the boards)
#   Camera board has board/shadow_log.py, main board has board/cat_box.py
#   (both already uploaded). MicroPico: Disconnect. Only the paper mouse in view.
#
# FILES
#   laptop\cheese_web\index.html                the game page
#   data\cheese_leaderboard.csv                 all games
#   data\cheese_<date_time>_camera.csv          every camera row of one game
#   data\cheese_<date_time>_events.csv          tones, looks, cheese, catches, latencies
# =============================================================================

import csv
import json
import math
import os
import random
import re
import statistics
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---- game settings ------------------------------------------------------------
ROUNDS = 3
WARN_MS = [700, 500, 300]        # warning before the cat turns, per round
CHEESE_TO_WAKE = 2               # cheese to collect in a round before the cat may wake
WAKE_DELAY_S = (1.0, 4.0)        # ...then it wakes after a random delay in this range
SLEEP_MAX_S = 25                 # the cat wakes after this long anyway
WATCH_S = (2.5, 4.0)             # the cat watches this long
CATCH_R = 2.0                    # px: moving further than this while watched = caught
P_DOUBLE = [0.2, 0.4, 0.6]       # chance of a double look, per round
SETTLE_S = (0.4, 0.8)            # after a look the cat turns away for this long before
                                 # either looking again (double look) or ending the round
DOUBLE_WATCH_S = (1.5, 2.5)      # the second look lasts this long
P_PEEK = [0.3, 0.5, 0.7]         # chance of a peek during the sleep, per round
PEEK_AT_S = (2.0, 5.0)           # when the peek happens, seconds into the sleep
PEEK_MS = 500                    # how long the peek lasts
PEEK_CATCH_R = 5.0               # px: a peek only catches a mouse that moves this far
CHEESE_R = 6.0                   # px: the mouse eats the cheese when it gets this close
CHEESE_MIN_DIST = 25             # px: new cheese appears at least this far from the mouse
ARENA = (10, 86)                 # cheese appears inside this square of the 96x96 frame
CHEESE_POINTS = 10
SAFE_POINTS = 20
DOUBLE_POINTS = 10
MOVE_STOP = 0.5                  # px per frame: below this the mouse counts as stopped
TONE_HZ = 2800
CAT_AWAY_DEG = 20                # servo angle: the cat looks away
CAT_WATCH_DEG = 130              # servo angle: the cat looks at the arena
# Make the dot on the screen move like the paper mouse. Try the game screen before
# playing: if the dot goes left when the mouse goes right, set FLIP_X = True, etc.
FLIP_X = False
FLIP_Y = True
SWAP_XY = False

WEB_PORT = 8765
CAMERA_PROGRAM = "shadow_log.py"
CAT_PROGRAM = "cat_box_rgb.py"     # board/cat_box_rgb.py: cat_box.py + external RGB light
BAUD = 115200
FRAME = 96
ROW = re.compile(r"^(\d+),([A-Za-z_]\w*),(-?\d+(?:\.\d+)?)$")
HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "cheese_web")
DATA_DIR = os.path.normpath(os.path.join(HERE, "..", "data"))
LEADERBOARD = os.path.join(DATA_DIR, "cheese_leaderboard.csv")
LB_FIELDS = ["player", "date", "result", "score", "time_s", "rounds", "cheese", "mean_latency_ms"]
PLAYING = ("sleep", "peek", "warn", "watch", "settle", "watch2", "between")


def clock():
    return time.monotonic()


def to_screen(x, y):
    if SWAP_XY:
        x, y = y, x
    if FLIP_X:
        x = FRAME - x
    if FLIP_Y:
        y = FRAME - y
    return x, y


# ---- the boards ---------------------------------------------------------------
class Board:
    # One serial port with a non-blocking line reader.
    def __init__(self, port, name):
        import serial
        self.name = name
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, BAUD, 0
        self.ser.dtr = False
        self.ser.rts = False
        self.ser.open()
        self.buf = b""

    def start(self, program):
        # Wait for the MicroPython prompt, then run the program.
        boot = ""
        deadline = clock() + 15
        while ">>>" not in boot:
            if clock() > deadline:
                raise RuntimeError("{}: no MicroPython prompt after 15 s (press RST, close MicroPico)".format(self.name))
            self.ser.write(b"\x03\x02")
            time.sleep(0.5)
            boot += self.ser.read(self.ser.in_waiting or 1).decode("utf-8", errors="replace")
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self.buf = b""
        self.ser.write("exec(open('{}').read())\r".format(program).encode())

    def lines(self):
        n = self.ser.in_waiting
        if n:
            self.buf += self.ser.read(n)
        out = []
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            out.append(line.decode("utf-8", errors="replace").strip())
        return out

    def send(self, text):
        self.ser.write((text + "\n").encode())

    def stop(self):
        try:
            self.ser.write(b"\x03")
            time.sleep(0.3)
            self.ser.close()
        except Exception:
            pass


class SimCamera:
    # Pretends to be the camera board: 10 frames per second at the position the
    # computer mouse has on the game page.
    def __init__(self, sim):
        self.sim = sim
        self.t0 = clock()
        self.n = 0
        self.prev = None

    def lines(self):
        out = []
        now = clock()
        if now - (self.t0 + 0.1 * self.n) > 1.0:          # fell far behind: skip ahead
            self.n = int((now - self.t0) / 0.1)
        while now >= self.t0 + 0.1 * self.n:
            t = self.n * 100
            self.n += 1
            pos = self.sim["mouse"]
            if pos is None:
                out += ["{},motion,0".format(t), "{},flag,2".format(t), "{},objpx,0".format(t)]
                self.prev = None
                continue
            x = pos[0] + random.gauss(0, 0.05)
            y = pos[1] + random.gauss(0, 0.05)
            out += ["{},motion,2000".format(t), "{},bright,140".format(t),
                    "{},x,{:.2f}".format(t, x), "{},y,{:.2f}".format(t, y)]
            if self.prev is not None:
                out.append("{},move,{:.3f}".format(t, math.hypot(x - self.prev[0], y - self.prev[1])))
            self.prev = (x, y)
            out += ["{},flag,0".format(t), "{},objpx,30".format(t)]
        return out

    def stop(self):
        pass


class SimCat:
    # Pretends to be the cat board. Space on the page = the START button.
    def __init__(self, sim):
        self.sim = sim

    def lines(self):
        out = ["BTN"] * self.sim["presses"]
        self.sim["presses"] = 0
        return out

    def send(self, text):
        pass

    def stop(self):
        pass


# ---- leaderboard ----------------------------------------------------------------
def load_leaderboard():
    if not os.path.exists(LEADERBOARD):
        return []
    with open(LEADERBOARD, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lb_key)
    return rows


def lb_key(r):
    # winners first, then more points, then faster
    try:
        return (0 if r["result"] == "won" else 1, -int(r["score"]), float(r["time_s"]))
    except (KeyError, ValueError):
        return (2, 0, 0)


def best_score(rows):
    # The highest score of all games, won or lost; equal scores: the faster game.
    best = None
    for r in rows:
        try:
            key = (int(r["score"]), -float(r["time_s"]))
        except (KeyError, ValueError):
            continue
        if best is None or key > best[0]:
            best = (key, r)
    if best is None:
        return None
    r = best[1]
    return {"player": r["player"], "score": int(r["score"]), "time_s": float(r["time_s"]),
            "result": r["result"], "date": r["date"]}


def add_to_leaderboard(row):
    os.makedirs(DATA_DIR, exist_ok=True)
    new = not os.path.exists(LEADERBOARD)
    with open(LEADERBOARD, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LB_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    rows = load_leaderboard()
    rank = next((i + 1 for i, r in enumerate(rows) if r["date"] == row["date"] and r["player"] == row["player"]), None)
    return rows, rank


# ---- the game -------------------------------------------------------------------
class Game:
    def __init__(self, sim):
        self.lock = threading.Lock()
        self.sim = sim                   # None, or the shared dict of the simulation
        self.cat = None
        self.phase = "connecting"
        self.status = {"camera": "connecting…", "cat": "connecting…", "error": ""}
        self.pending_name = ""
        self.events = deque(maxlen=40)
        self.event_id = 0
        self.later = []                  # (time, cat command) to send later
        self.x = self.y = None           # last trusted mouse position (screen coordinates)
        self.flag = 2
        self.move = None
        self.seen_t = 0                  # time the mouse was last seen
        self.frame = {}
        self.result = None
        self.leaderboard = load_leaderboard()
        self.btn_block_until = 0
        self.cam_csv = None
        self.ev_file = None
        self.ev_csv = None
        self.reset()

    def reset(self):
        self.round = 0
        self.score = 0
        self.cheese_total = 0
        self.cheese_round = 0
        self.cheese = None
        self.trail = deque(maxlen=150)
        self.start_t = None
        self.end_t = None
        self.name = ""
        self.phase_end = None
        self.sleep_t = None
        self.wake_at = None
        self.peek_at = None
        self.double = False
        self.anchor = None
        self.max_dist = 0.0
        self.tone_t = None
        self.last_moving_t = None
        self.late = False
        self.latencies = []              # per round: ms, 0 = already still, None = too late
        self.rounds_survived = 0
        self.lb_rank = None

    # -- helpers --
    def send(self, *cmds):
        for c in cmds:
            if self.cat:
                try:
                    self.cat.send(c)
                except Exception:
                    pass

    def event(self, kind, text, value="", **extra):
        self.event_id += 1
        e = {"id": self.event_id, "kind": kind, "text": text}
        e.update(extra)
        self.events.append(e)
        if self.ev_csv:
            t = clock() - self.start_t if self.start_t else 0
            self.ev_csv.writerow(["{:.3f}".format(t), self.round, kind, value])

    def game_time(self):
        if self.start_t is None:
            return 0.0
        return (self.end_t or clock()) - self.start_t

    def new_cheese(self):
        best = None
        for _ in range(60):
            c = (random.uniform(*ARENA), random.uniform(*ARENA))
            if self.x is None or math.hypot(c[0] - self.x, c[1] - self.y) >= CHEESE_MIN_DIST:
                return c
            best = c
        return best

    # -- input from the boards --
    def on_camera_line(self, line):
        m = ROW.match(line)
        if not m:
            return
        if self.cam_csv:
            self.cam_csv.write(line + "\n")
        sensor, value = m.group(2), float(m.group(3))
        self.frame[sensor] = value
        if sensor == "objpx":                # last row of a frame
            self.on_frame(self.frame)
            self.frame = {}

    def on_frame(self, f):
        now = clock()
        self.flag = int(f.get("flag", 0 if "x" in f else 2))
        self.move = f.get("move")
        if self.flag != 0 or "x" not in f:
            return
        x, y = (f["x"], f["y"]) if self.sim else to_screen(f["x"], f["y"])
        self.x, self.y = x, y
        self.seen_t = now
        if self.phase in PLAYING:
            self.trail.append((round(x, 1), round(y, 1)))
        moving = self.move is not None and self.move >= MOVE_STOP
        # cheese
        if self.cheese and self.phase in ("sleep", "peek", "warn", "settle") and \
                math.hypot(x - self.cheese[0], y - self.cheese[1]) <= CHEESE_R:
            self.eat_cheese(now)
        # freeze latency: the last movement after the tone
        if self.phase == "warn" and moving:
            self.last_moving_t = now
        # the cat is watching
        if self.phase in ("watch", "watch2", "peek"):
            radius = PEEK_CATCH_R if self.phase == "peek" else CATCH_R
            if self.anchor is None:
                self.anchor = (x, y)
                if self.phase == "watch" and moving:
                    self.late = True         # still moving when the cat turned
            else:
                d = math.hypot(x - self.anchor[0], y - self.anchor[1])
                self.max_dist = max(self.max_dist, d)
                if d > radius:
                    self.caught(now, d)

    def on_button(self):
        now = clock()
        if now < self.btn_block_until:
            return
        self.btn_block_until = now + 0.7
        if self.phase == "idle":
            self.start_countdown(now)
        elif self.phase == "over":
            self.to_idle()

    # -- phases --
    def to_idle(self):
        self.reset()
        self.result = None
        self.phase = "idle"
        self.send("S {}".format(CAT_AWAY_DEG), "L 0", "C 0 0 30")

    def start_countdown(self, now):
        self.reset()
        self.leaderboard = load_leaderboard()
        self.name = self.pending_name.strip() or "Mouse #{}".format(len(self.leaderboard) + 1)
        self.phase = "countdown"
        self.phase_end = now + 3.0
        self.open_logs()
        self.send("S {}".format(CAT_AWAY_DEG), "L 0", "C 0 0 40")
        for i in range(3):
            self.later.append((now + i, "T 1200 120"))
        self.event("countdown", "Get ready!")

    def start_round(self, now, r):
        self.round = r
        self.cheese_round = 0
        self.wake_at = None
        self.sleep_t = now
        self.phase = "sleep"
        self.double = random.random() < P_DOUBLE[r - 1]
        self.peek_at = now + random.uniform(*PEEK_AT_S) if random.random() < P_PEEK[r - 1] else None
        if self.cheese is None:
            self.cheese = self.new_cheese()
        self.send("S {}".format(CAT_AWAY_DEG), "L 0", "C 0 40 0")
        self.event("round", "Round {}: the cat is asleep. Collect cheese!".format(r), WARN_MS[r - 1])

    def eat_cheese(self, now):
        where = self.cheese
        self.score += CHEESE_POINTS
        self.cheese_total += 1
        self.cheese_round += 1
        self.send("T 1568 60", "F 60 50 0 120 2")      # chirp + the light blinks yellow twice
        self.later.append((now + 0.08, "T 2093 120"))
        self.event("cheese", "+{} cheese!".format(CHEESE_POINTS), self.cheese_total, x=where[0], y=where[1])
        self.cheese = self.new_cheese()
        if self.phase in ("sleep", "peek") and self.cheese_round >= CHEESE_TO_WAKE and self.wake_at is None:
            self.wake_at = now + random.uniform(*WAKE_DELAY_S)

    def start_peek(self, now):
        self.phase = "peek"
        self.phase_end = now + PEEK_MS / 1000
        self.peek_at = None
        self.anchor = None
        self.send("S {}".format(CAT_WATCH_DEG), "L 1", "C 60 0 0")
        self.event("peek", "The cat is peeking!")

    def end_peek(self, now):
        self.phase = "sleep"
        self.anchor = None
        self.send("S {}".format(CAT_AWAY_DEG), "L 0", "C 0 40 0")
        self.event("peek_end", "Phew, asleep again")

    def start_warn(self, now):
        w = WARN_MS[self.round - 1]
        self.phase = "warn"
        self.phase_end = now + w / 1000
        self.peek_at = None
        self.tone_t = now
        self.last_moving_t = None
        self.late = False
        self.send("T {} {}".format(TONE_HZ, w), "C 60 20 0")      # orange = the cat threatens
        self.event("tone", "FREEZE!", w, ms=w)

    def start_watch(self, now, first):
        self.phase = "watch" if first else "watch2"
        self.anchor = None
        if first:
            self.max_dist = 0.0
        self.phase_end = now + random.uniform(*(WATCH_S if first else DOUBLE_WATCH_S))
        self.send("S {}".format(CAT_WATCH_DEG), "L 1", "C 60 0 0")
        if first:
            self.event("watch", "The cat is watching!")
        else:
            self.event("watch2", "The cat looked back!")

    def start_settle(self, now):
        # The cat turns away. It looks the same whether a double look follows or not.
        self.phase = "settle"
        self.anchor = None
        self.phase_end = now + random.uniform(*SETTLE_S)
        self.send("S {}".format(CAT_AWAY_DEG), "L 0", "C 0 40 0")

    def latency_ms(self):
        if self.late:
            return None
        if self.last_moving_t is None:
            return 0
        return int(round((self.last_moving_t - self.tone_t) * 1000))

    def round_survived(self, now):
        lat = self.latency_ms()
        self.latencies.append(lat)
        pts = SAFE_POINTS + (DOUBLE_POINTS if self.phase == "watch2" else 0)
        self.score += pts
        self.rounds_survived += 1
        self.event("safe", "The mouse survived! +{}".format(pts), lat, latency=lat)
        if self.round >= ROUNDS:
            self.finish(now, won=True)
            return
        self.send("M safe", "S {}".format(CAT_AWAY_DEG), "L 0", "C 0 40 0")
        self.phase = "between"
        self.phase_end = now + 2.0
        self.event("next", "Round {}: warning {:.1f} s".format(self.round + 1, WARN_MS[self.round] / 1000))

    def caught(self, now, d):
        how = self.phase
        if how in ("watch", "watch2"):
            self.latencies.append(self.latency_ms())
        text = "The cat peeked and caught the mouse!" if how == "peek" else "Caught! The mouse moved {:.1f} px".format(d)
        self.event("caught", text, "{:.2f}".format(d), how=how)
        self.finish(now, won=False)

    def finish(self, now, won):
        self.end_t = now
        self.phase = "over"
        self.cheese = None
        self.btn_block_until = now + 2.5
        if won:
            self.send("M win", "S {}".format(CAT_AWAY_DEG), "L 0", "C 0 40 0")
            self.event("win", "YOU WIN!")
        else:
            self.send("M lose")
            self.later.append((now + 2.0, "S {}".format(CAT_AWAY_DEG)))
            self.later.append((now + 2.0, "L 0"))
            self.later.append((now + 2.0, "C 0 0 30"))
            self.event("lose", "Game over")
        lats = [l for l in self.latencies if l is not None]
        mean_lat = int(round(statistics.mean(lats))) if lats else None
        prev_best = best_score(self.leaderboard)
        new_record = prev_best is None or self.score > prev_best["score"]
        row = {"player": self.name, "date": time.strftime("%Y-%m-%d %H:%M:%S"),
               "result": "won" if won else "lost", "score": self.score,
               "time_s": "{:.1f}".format(self.game_time()), "rounds": self.rounds_survived,
               "cheese": self.cheese_total, "mean_latency_ms": "" if mean_lat is None else mean_lat}
        try:
            self.leaderboard, self.lb_rank = add_to_leaderboard(row)
        except OSError as e:
            print("cannot write the leaderboard:", e)
        self.result = {"won": won, "score": self.score, "time_s": round(self.game_time(), 1),
                       "rounds": self.rounds_survived, "cheese": self.cheese_total,
                       "latencies": self.latencies, "mean_latency_ms": mean_lat,
                       "rank": self.lb_rank, "date": row["date"], "name": self.name,
                       "new_record": new_record}
        self.pending_name = ""
        self.close_logs()
        print("{}: {} - {} points, {:.1f} s, rank {}".format(
            self.name, "WON" if won else "caught", self.score, self.game_time(), self.lb_rank))

    def step(self, now):
        due = [c for t, c in self.later if t <= now]
        self.later = [(t, c) for t, c in self.later if t > now]
        self.send(*due)
        ph = self.phase
        if ph == "countdown" and now >= self.phase_end:
            self.start_t = now
            self.send("M start")
            self.start_round(now, 1)
        elif ph == "between" and now >= self.phase_end:
            self.start_round(now, self.round + 1)
        elif ph == "sleep":
            if self.peek_at is not None and now >= self.peek_at:
                self.start_peek(now)
            elif (self.wake_at is not None and now >= self.wake_at) or now - self.sleep_t >= SLEEP_MAX_S:
                self.start_warn(now)
        elif ph == "peek" and now >= self.phase_end:
            self.end_peek(now)
        elif ph == "warn" and now >= self.phase_end:
            self.start_watch(now, first=True)
        elif ph == "watch" and now >= self.phase_end:
            self.start_settle(now)
        elif ph == "settle" and now >= self.phase_end:
            if self.double:
                self.double = False
                self.start_watch(now, first=False)
            else:
                self.round_survived(now)
        elif ph == "watch2" and now >= self.phase_end:
            self.round_survived(now)

    # -- logs --
    def open_logs(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            stem = os.path.join(DATA_DIR, "cheese_" + time.strftime("%Y%m%d_%H%M%S"))
            self.cam_csv = open(stem + "_camera.csv", "w", newline="")
            self.cam_csv.write("timestamp_ms,sensor,value\n")
            self.ev_file = open(stem + "_events.csv", "w", newline="", encoding="utf-8")
            self.ev_csv = csv.writer(self.ev_file)
            self.ev_csv.writerow(["game_s", "round", "event", "value"])
        except OSError as e:
            print("cannot open the logs:", e)

    def close_logs(self):
        for f in (self.cam_csv, self.ev_file):
            if f:
                f.close()
        self.cam_csv = self.ev_file = self.ev_csv = None

    # -- what the page shows --
    def snapshot(self):
        now = clock()
        found = self.x is not None and now - self.seen_t < 0.6
        trail = list(self.trail)[-80:]
        return {
            "phase": self.phase, "sim": bool(self.sim), "status": self.status,
            "round": self.round, "rounds": ROUNDS, "warn_ms": WARN_MS,
            "score": self.score, "cheese_total": self.cheese_total,
            "cheese_to_wake": CHEESE_TO_WAKE, "cheese_round": self.cheese_round,
            "time_s": round(self.game_time(), 1), "name": self.name, "pending_name": self.pending_name,
            "countdown": max(0, math.ceil((self.phase_end or now) - now)) if self.phase == "countdown" else 0,
            "mouse": {"x": self.x, "y": self.y, "found": found, "held": self.flag == 1,
                      "moving": bool(self.move is not None and self.move >= MOVE_STOP)},
            "trail": trail, "cheese": self.cheese,
            "anchor": self.anchor, "catch_r": PEEK_CATCH_R if self.phase == "peek" else CATCH_R,
            "cheese_r": CHEESE_R, "frame": FRAME,
            "events": list(self.events)[-12:],
            "result": self.result,
            "leaderboard": self.leaderboard[:8],
            "best": best_score(self.leaderboard),
        }


# ---- web server ---------------------------------------------------------------
GAME = None
SIM = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            try:
                with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                    body = f.read()
            except OSError:
                self.send_error(404, "laptop/cheese_web/index.html is missing")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                while True:
                    with GAME.lock:
                        snap = GAME.snapshot()
                    self.wfile.write(("data: " + json.dumps(snap, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                    time.sleep(1 / 15)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
        elif self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        else:
            self.send_error(404)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, json.JSONDecodeError):
            data = {}
        with GAME.lock:
            if self.path == "/name":
                GAME.pending_name = str(data.get("name", ""))[:20]
            elif self.path == "/sim/mouse" and SIM is not None:
                if data.get("x") is None:
                    SIM["mouse"] = None
                else:
                    SIM["mouse"] = (max(0.0, min(FRAME, float(data["x"]))), max(0.0, min(FRAME, float(data["y"]))))
            elif self.path == "/sim/button" and SIM is not None:
                SIM["presses"] += 1
        self.send_response(204)
        self.end_headers()


def find_ports():
    # The camera board talks through a CH340 chip, the main ESP32-S3 through a CH343.
    from serial.tools import list_ports
    cam = cat = None
    for p in list_ports.comports():
        info = "{} {}".format(p.description or "", p.hwid or "").upper()
        if ("CH340" in info or "1A86:7523" in info) and cam is None:
            cam = p.device
        elif ("CH343" in info or "1A86:55D3" in info) and cat is None:
            cat = p.device
    return cam, cat


def main():
    global GAME, SIM
    if os.name == "nt":
        os.system("")
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sim = "--sim" in sys.argv
    SIM = {"mouse": None, "presses": 0} if sim else None
    GAME = Game(SIM)

    server = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://localhost:{}".format(WEB_PORT)
    print("Game screen: {}   (F11 = full screen, Ctrl-C here = quit)".format(url))
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)

    cam = cat = None
    if sim:
        cam, cat = SimCamera(SIM), SimCat(SIM)
        with GAME.lock:
            GAME.cat = cat
            GAME.status = {"camera": "simulation", "cat": "simulation", "error": ""}
            GAME.to_idle()
        print("SIMULATION: move the computer mouse over the arena, Space = START button")
    else:
        try:
            if len(args) >= 2:
                cam_port, cat_port = args[0], args[1]
            else:
                cam_port, cat_port = find_ports()
            if not cat_port:
                raise RuntimeError("Main board (CH343 chip) not found. Check its USB cable.")
            if not cam_port:
                raise RuntimeError("Camera board (CH340 chip) not found. Check its USB cable.")
            print("camera on {}, cat on {}".format(cam_port, cat_port))
            with GAME.lock:
                GAME.status["cat"] = "starting ({})".format(cat_port)
            cat = Board(cat_port, "cat board")
            cat.start(CAT_PROGRAM)
            deadline = clock() + 10
            said = []                            # what the board printed, for the error message
            while True:
                got = cat.lines()
                said += [l for l in got if l]
                if "READY" in got:
                    break
                if clock() > deadline:
                    text = " | ".join(said)[-500:] or "(nothing)"
                    if "ENOENT" in text:
                        raise RuntimeError("{} is not on the main board. Upload it with MicroPico "
                                           "(Upload current file to Pico). The board said: {}".format(CAT_PROGRAM, text))
                    raise RuntimeError("The main board did not answer READY after running {}. "
                                       "The board said: {}".format(CAT_PROGRAM, text))
                time.sleep(0.05)
            with GAME.lock:
                GAME.cat = cat
                GAME.status["cat"] = "ready ({})".format(cat_port)
                GAME.status["camera"] = "starting ({})".format(cam_port)
            cam = Board(cam_port, "camera board")
            cam.start(CAMERA_PROGRAM)
            with GAME.lock:
                GAME.status["camera"] = "ready ({})".format(cam_port)
                GAME.to_idle()
        except Exception as e:
            msg = str(e)
            if "PermissionError" in repr(e) or "Access is denied" in msg or "Отказано" in msg:
                msg = "The port is busy. Click MicroPico: Disconnect and start the game again."
            print("ERROR:", msg)
            with GAME.lock:
                GAME.phase = "error"
                GAME.status["error"] = msg

    try:
        while True:
            if cam is not None and cat is not None:
                with GAME.lock:
                    cam_lines = cam.lines()
                    cat_lines = cat.lines()
                    for line in cam_lines:
                        GAME.on_camera_line(line)
                    for line in cat_lines:
                        if line == "BTN":
                            GAME.on_button()
                    GAME.step(clock())
            time.sleep(0.01)
    except KeyboardInterrupt:
        print("bye")
    finally:
        with GAME.lock:
            GAME.close_logs()
        for b in (cam, cat):
            if b is not None:
                b.stop()
        server.shutdown()


if __name__ == "__main__":
    main()
