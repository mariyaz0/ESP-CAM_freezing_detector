#!/usr/bin/env python3
# cat_mouse.py  -  Cat & mouse game  ·  runs on the LAPTOP
# =============================================================================
# THE GAME
#   The mouse is the dark button in the arena; the player moves it with a stick.
#   The cat is a cardboard head on the servo next to the arena.
#
#   1. The cat sleeps (green light, 4-9 s, random). Move the mouse: every pixel
#      it travels is a point.
#   2. A warning tone. You have WARN_MS (1 s) to freeze.
#   3. The cat turns to the arena and watches (red light, 3-6 s, random).
#      Move more than CATCH_R px and you are CAUGHT: you lose a life.
#      Stay still and you are safe: +SAFE_BONUS points.
#   4. Next round. The game ends after MAX_ROUNDS rounds or when all lives are lost.
#
#   It is the cue-triggered freezing test as a game: tone -> freezing. For
#   every round it measures the FREEZE LATENCY (tone onset -> the mouse's last
#   movement), and it logs everything for the report.
#
# HOW IT WORKS
#   Camera board (runs board/shadow_log.py, unchanged): sends the mouse's
#   position every 100 ms.  Main board (runs board/cat_box.py): turns the cat,
#   plays the sounds, switches the LEDs.  This script runs the game between
#   them. Both boards are plugged into THIS laptop.
#
# BEFORE YOU RUN IT
#   - Camera board: board/shadow_log.py uploaded.  Main board: board/cat_box.py
#     uploaded (MicroPico: Upload project, once per board).
#   - MicroPico: Disconnect (only one program can hold a serial port).
#   - Only the mouse (dark button) in the camera's view at the start.
#
# RUN
#   python laptop\cat_mouse.py                              lists the serial ports
#   python laptop\cat_mouse.py COM9 COM5 data\game1         camera port, cat port, log name
#   Saves data\game1_camera.csv (all camera rows) and data\game1_events.csv,
#   and adds a line to data\leaderboard.csv.
#   Ctrl-C ends the game early.
# =============================================================================

import csv
import math
import os
import random
import re
import shutil
import statistics
import sys
import time

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    sys.exit("pyserial is missing - run:  pip install pyserial")

# ---- game settings ------------------------------------------------------------
SLEEP_S = (4.0, 9.0)     # the cat sleeps for a random time in this range
WARN_MS = 1000           # tone -> the cat turns after this long: time to freeze
TONE_HZ = 2800
TONE_MS = 600
WATCH_S = (3.0, 6.0)     # the cat watches for a random time in this range
CATCH_R = 2.0            # px: moving further than this from where the mouse was when
                         # the cat turned = caught (still objects jitter ~0.1-0.2 px)
MOVE_STOP = 0.5          # px per frame: below this the mouse counts as stopped (latency)
LIVES = 3
MAX_ROUNDS = 8
SAFE_BONUS = 20
CAT_AWAY_DEG = 20        # servo angle: cat looks away
CAT_WATCH_DEG = 130      # servo angle: cat looks at the arena (set 2 Dec)

CAMERA_PROGRAM = "shadow_log.py"
CAT_PROGRAM = "cat_box.py"
BAUD = 115200
ROW = re.compile(r"^(\d+),([A-Za-z_]\w*),(-?\d+(?:\.\d+)?)$")
HERE = os.path.dirname(os.path.abspath(__file__))
LEADERBOARD = os.path.join(HERE, "..", "data", "leaderboard.csv")

GREEN, YELLOW, RED, CYAN, BOLD, RESET = "\033[92m", "\033[93m", "\033[91m", "\033[96m", "\033[1m", "\033[0m"


def clock():
    return time.monotonic()


def pause(s):
    time.sleep(s)


# ---- serial helpers -----------------------------------------------------------
class Board:
    # One serial port with a non-blocking line reader.
    def __init__(self, port, name):
        self.name = name
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, BAUD, 0
        self.ser.dtr = False
        self.ser.rts = False
        try:
            self.ser.open()
        except serial.SerialException as e:
            sys.exit("cannot open {} ({}): {}\nIs MicroPico still connected? Disconnect it first.".format(
                port, name, e))
        self.buf = b""

    def wait_for_prompt(self):
        # Opening the port resets some boards; wait until MicroPython answers ">>>".
        boot = ""
        deadline = clock() + 15
        while True:
            self.ser.write(b"\x03\x02")
            pause(0.5)
            boot += self.ser.read(self.ser.in_waiting or 1).decode("utf-8", errors="replace")
            if ">>>" in boot:
                return
            if clock() > deadline:
                print("{} said:\n{}".format(self.name, boot.strip() or "(nothing at all)"))
                sys.exit("No MicroPython prompt from the {} after 15 s. Press RST, check the port, try again.".format(self.name))

    def start(self, program):
        self.wait_for_prompt()
        pause(0.3)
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
            pause(0.3)
            self.ser.close()
        except Exception:
            pass


def key_pressed():
    # Enter (or any key) pressed in the terminal? Does not block.
    if os.name == "nt":
        import msvcrt
        if msvcrt.kbhit():
            msvcrt.getch()
            return True
        return False
    import select
    if select.select([sys.stdin], [], [], 0)[0]:
        sys.stdin.readline()
        return True
    return False


# ---- the game -------------------------------------------------------------------
class Game:
    def __init__(self, cam, cat, player, events_file):
        self.cam, self.cat, self.player = cam, cat, player
        self.ev = open(events_file, "w", newline="") if events_file else None
        if self.ev:
            self.ev_csv = csv.writer(self.ev)
            self.ev_csv.writerow(["game_s", "camera_ms", "round", "event", "value"])
        self.t0 = clock()
        self.cam_ms = 0                  # board timestamp of the last camera frame
        self.x = self.y = None           # last trusted mouse position
        self.flag = 0
        self.move = None
        self.frame = {}
        self.frames = 0
        self.score = 0.0
        self.lives = LIVES
        self.round = 0
        self.phase = "start"
        self.phase_end = None
        self.tone_t = None
        self.watch_t = None
        self.last_moving_t = None        # last frame with move >= MOVE_STOP between tone and turn
        self.late = False                # still moving when the cat turned
        self.watch_anchor = None
        self.max_dist = 0.0
        self.results = []                # per round: dict(round, outcome, latency_ms, max_dist, points)
        self.round_points = 0.0

    # -- logging --
    def log(self, event, value=""):
        if self.ev:
            self.ev_csv.writerow(["{:.3f}".format(clock() - self.t0), self.cam_ms, self.round, event, value])

    def say(self, colour, text):
        sys.stdout.write("\r\033[2K{}{}{}\n".format(colour, text, RESET))
        sys.stdout.flush()

    # -- camera frames --
    def on_camera_line(self, line, camera_csv):
        m = ROW.match(line)
        if not m:
            return
        if camera_csv:
            camera_csv.write(line + "\n")
        t, sensor, value = int(m.group(1)), m.group(2), float(m.group(3))
        self.frame[sensor] = value
        if sensor == "objpx":           # last row of a frame
            self.cam_ms = t
            self.on_frame(self.frame)
            self.frame = {}

    def on_frame(self, f):
        self.frames += 1
        self.flag = int(f.get("flag", 0))
        self.move = f.get("move")
        trusted = self.flag == 0 and "x" in f
        if trusted:
            self.x, self.y = f["x"], f["y"]
        now = clock()
        if self.phase == "sleep" and trusted and self.move is not None:
            self.score += self.move
            self.round_points += self.move
        if self.phase == "warn" and trusted and self.move is not None and self.move >= MOVE_STOP:
            self.last_moving_t = now
        if self.phase == "watch" and trusted:
            if self.watch_anchor is None:
                self.watch_anchor = (self.x, self.y)
                if self.move is not None and self.move >= MOVE_STOP:
                    self.late = True     # first look: the mouse is still moving
            else:
                d = math.hypot(self.x - self.watch_anchor[0], self.y - self.watch_anchor[1])
                self.max_dist = max(self.max_dist, d)
                if d > CATCH_R:
                    self.caught(d)

    # -- phases --
    def latency_ms(self):
        # tone onset -> the mouse's last movement before the cat turned.
        # 0 = already still at the tone; None = still moving when the cat turned.
        if self.late:
            return None
        if self.last_moving_t is None:
            return 0
        return int(round((self.last_moving_t - self.tone_t) * 1000))

    def start_round(self):
        self.round += 1
        self.round_points = 0.0
        self.phase = "sleep"
        self.phase_end = clock() + random.uniform(*SLEEP_S)
        self.cat.send("S {}".format(CAT_AWAY_DEG))
        self.cat.send("L 0")
        self.cat.send("C 0 40 0")
        self.say(GREEN, "Round {}: the cat is asleep - move the mouse and collect points!".format(self.round))
        self.log("sleep")

    def start_warn(self):
        self.phase = "warn"
        self.tone_t = clock()
        self.watch_t = None
        self.last_moving_t = None
        self.late = False
        self.phase_end = self.tone_t + WARN_MS / 1000
        self.cat.send("T {} {}".format(TONE_HZ, TONE_MS))
        self.cat.send("C 60 40 0")
        self.say(YELLOW, "  ~ tone! FREEZE! ~")
        self.log("tone", TONE_HZ)

    def start_watch(self):
        self.phase = "watch"
        self.watch_t = clock()
        self.watch_anchor = None
        self.max_dist = 0.0
        self.phase_end = self.watch_t + random.uniform(*WATCH_S)
        self.cat.send("S {}".format(CAT_WATCH_DEG))
        self.cat.send("L 1")
        self.cat.send("C 60 0 0")
        self.say(RED, "  the cat is WATCHING")
        self.log("watch")

    def caught(self, d):
        lat = self.latency_ms()
        self.lives -= 1
        self.results.append(dict(round=self.round, outcome="caught", latency_ms=lat,
                                 max_dist=d, points=self.round_points))
        self.say(RED + BOLD, "  ** CAUGHT! the mouse moved {:.1f} px **   lives left: {}".format(d, self.lives))
        self.log("caught", "{:.2f}".format(d))
        self.cat.send("M lose")
        self.phase = "pause"
        self.phase_end = clock() + 1.5

    def safe(self):
        lat = self.latency_ms()
        self.score += SAFE_BONUS
        self.results.append(dict(round=self.round, outcome="safe", latency_ms=lat,
                                 max_dist=self.max_dist, points=self.round_points + SAFE_BONUS))
        froze = "already still at the tone" if lat == 0 else "froze {} ms after the tone".format(lat)
        self.say(GREEN, "  safe! +{}  ({}, moved at most {:.1f} px while watched)".format(SAFE_BONUS, froze, self.max_dist))
        self.log("safe", lat)
        self.cat.send("M safe")
        self.phase = "pause"
        self.phase_end = clock() + 1.0

    def step(self):
        now = clock()
        if self.phase == "sleep" and now >= self.phase_end:
            self.start_warn()
        elif self.phase == "warn" and now >= self.phase_end:
            self.start_watch()
        elif self.phase == "watch" and now >= self.phase_end:
            self.safe()
        elif self.phase == "pause" and now >= self.phase_end:
            if self.lives <= 0 or self.round >= MAX_ROUNDS:
                self.phase = "over"
            else:
                self.start_round()

    def status(self):
        # One short line, cut to the terminal width so it never wraps.
        left = max(0.0, (self.phase_end or clock()) - clock())
        if self.flag == 1:
            mouse = "mouse HELD (touched)"
        elif self.flag == 2 or self.x is None:
            mouse = "mouse not found"
        else:
            moving = "moving" if (self.move or 0) >= MOVE_STOP else "still"
            mouse = "mouse {:.0f},{:.0f} {}".format(self.x, self.y, moving)
        if self.phase == "start":
            colour = CYAN
            text = ">> press START or Enter to play | " + mouse
        else:
            colour, cat = {"sleep": (GREEN, "cat sleeps"), "warn": (YELLOW, "TONE - FREEZE!"),
                           "watch": (RED, "CAT WATCHES"), "pause": ("", "")}.get(self.phase, ("", ""))
            text = "R{}/{} {} {:.1f}s | {} | score {:.0f} | lives {}".format(
                self.round, MAX_ROUNDS, cat, left, mouse, self.score, self.lives)
        width = shutil.get_terminal_size((80, 20)).columns - 1
        sys.stdout.write("\r\033[2K" + colour + text[:width] + RESET)
        sys.stdout.flush()


def summary(game, duration):
    print("\n\n" + BOLD + "Game over - {}".format(game.player) + RESET)
    print("  score                {:.0f}".format(game.score))
    safe = [r for r in game.results if r["outcome"] == "safe"]
    print("  rounds               {} played, {} safe, {} caught".format(
        len(game.results), len(safe), len(game.results) - len(safe)))
    print("  round  outcome  freeze latency  max move while watched  points")
    for r in game.results:
        lat = r["latency_ms"]
        lat = "too late" if lat is None else "{} ms".format(lat)
        print("  {:5d}  {:7s}  {:>14s}  {:>19.1f} px  {:6.0f}".format(
            r["round"], r["outcome"], lat, r["max_dist"], r["points"]))
    lats = [r["latency_ms"] for r in game.results if r["latency_ms"] is not None]
    mean_lat = statistics.mean(lats) if lats else None
    if lats:
        print("  freeze latency       median {:.0f} ms, mean {:.0f} ms (tone -> last movement)".format(
            statistics.median(lats), mean_lat))
    print("  camera               {} frames in {:.0f} s".format(game.frames, duration))
    return len(safe), mean_lat


def leaderboard(game, n_safe, mean_lat):
    os.makedirs(os.path.dirname(LEADERBOARD), exist_ok=True)
    new = not os.path.exists(LEADERBOARD)
    with open(LEADERBOARD, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["player", "date", "score", "rounds", "safe", "mean_latency_ms"])
        w.writerow([game.player, time.strftime("%Y-%m-%d %H:%M"), int(round(game.score)), len(game.results),
                    n_safe, "" if mean_lat is None else int(round(mean_lat))])
    with open(LEADERBOARD, newline="") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: -int(r["score"]))
    print("\n" + BOLD + "Leaderboard" + RESET)
    for i, r in enumerate(rows[:5], 1):
        print("  {}. {:15s} {:5s} points   {} safe of {}   latency {} ms".format(
            i, r["player"][:15], r["score"], r["safe"], r["rounds"], r["mean_latency_ms"] or "-"))


def main():
    if os.name == "nt":
        os.system("")            # switch on colours in the Windows console
    if len(sys.argv) < 3:
        print("usage:  python laptop\\cat_mouse.py CAMERA_PORT CAT_PORT [data\\name]\n")
        print("serial ports now:")
        for p in serial.tools.list_ports.comports():
            print("  {:8s} {}".format(p.device, p.description))
        sys.exit(0)
    cam_port, cat_port = sys.argv[1], sys.argv[2]
    name = sys.argv[3] if len(sys.argv) > 3 else None

    player = input("Player name: ").strip() or "mouse"
    camera_csv = events_file = None
    if name:
        os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
        camera_csv = open(name + "_camera.csv", "w", newline="")
        camera_csv.write("timestamp_ms,sensor,value\n")
        events_file = name + "_events.csv"

    print("starting the cat (main board on {}) ...".format(cat_port))
    cat = Board(cat_port, "cat board")
    cat.start(CAT_PROGRAM)
    deadline = clock() + 10
    ready = False
    while clock() < deadline and not ready:
        ready = any(l == "READY" for l in cat.lines())
        pause(0.05)
    if not ready:
        sys.exit("The cat board did not say READY. Is board/cat_box.py uploaded to the main board?")
    cat.send("S {}".format(CAT_AWAY_DEG))

    print("starting the camera ({}): about 5 s for boot and warm-up ...".format(cam_port))
    cam = Board(cam_port, "camera board")
    cam.start(CAMERA_PROGRAM)

    game = Game(cam, cat, player, events_file)
    print("\nPut the mouse in the arena. When the line below shows the mouse,")
    print("press the START button on the cat box, or click in this terminal and press Enter.\n")
    try:
        # wait for the start button, showing where the mouse is
        while True:
            for line in cam.lines():
                game.on_camera_line(line, camera_csv)
            if any(l == "BTN" for l in cat.lines()) or key_pressed():
                break
            game.status()
            pause(0.02)
        game.say(CYAN, "Starting!")
        game.t0 = clock()
        game.log("start", player)
        cat.send("M start")
        game.start_round()
        while game.phase != "over":
            for line in cam.lines():
                game.on_camera_line(line, camera_csv)
            for line in cat.lines():
                if line.startswith("ERR"):
                    game.say(YELLOW, "[cat board] " + line)
            game.step()
            game.status()
            pause(0.01)
    except KeyboardInterrupt:
        game.say(YELLOW, "stopped early")
    duration = clock() - game.t0
    cat.send("L 0")
    cat.send("S {}".format(CAT_AWAY_DEG))
    cat.send("M {}".format("win" if game.lives > 0 else "lose"))
    game.log("end", int(round(game.score)))
    pause(1.5)
    n_safe, mean_lat = summary(game, duration)
    leaderboard(game, n_safe, mean_lat)
    if game.ev:
        game.ev.close()
    if camera_csv:
        camera_csv.close()
        print("\n  logs saved           {}_camera.csv, {}_events.csv".format(name, name))
    cam.stop()
    cat.stop()


if __name__ == "__main__":
    main()
