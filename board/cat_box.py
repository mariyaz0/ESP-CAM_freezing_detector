# cat_box.py  -  Cat & mouse game: the CAT. Runs on the MAIN ESP32-S3 board (not the camera)
# =============================================================================
# WHAT IT DOES
#   The cat: a servo that turns a cardboard cat head towards the arena, a piezo
#   for the warning tone and the win/lose sounds, the red LED (on = the cat is
#   watching), the board's RGB LED (game status) and a start button.
#   It does nothing on its own: laptop\cat_mouse.py sends it one command per
#   line over USB and runs the game. The camera board (shadow_log.py) watches
#   the mouse.
#
# COMMANDS (one per line, sent by the laptop)
#   S 110          servo to 110 degrees
#   T 2800 800     tone of 2800 Hz for 800 ms (returns at once)
#   L 1 / L 0      red LED on / off
#   C 0 40 0       RGB LED colour (red green blue, 0-255)
#   M start / M win / M lose / M safe    a short melody (blocks while it plays)
#   P              ping: answers PONG
#   It prints READY when it starts and BTN when the start button is pressed.
#
# WIRING (same pins as the workshop exercises)
#   GPIO21 --- servo orange; servo red and brown to the 5 V module, grounds joined
#   GPIO7  ---[ 100 ohm ]--- piezo --- GND
#   GPIO5  ---[ 220-330 ohm ]--- red LED --- GND
#   GPIO4  --- button --- GND
#   GPIO48     the board's own RGB LED (nothing to wire)
#
# TEST IT ALONE
#   MicroPico: Run current file, then type in the terminal, e.g.  S 110  or  M win
# =============================================================================

SERVO_PIN = 21
PIEZO_PIN = 7
LED_PIN = 5
BUTTON_PIN = 4
RGB_PIN = 48
MIN_PULSE_US = 500       # pulse the servo reads as 0 degrees
MAX_PULSE_US = 2500      # pulse the servo reads as 180 degrees
VOLUME_DUTY = 32768      # 50 % duty = loudest square wave

import sys
import time
import select
from machine import Pin, PWM, Timer
import neopixel

MELODIES = {             # (frequency Hz, ms); 0 Hz = rest
    "start": [(784, 120), (988, 120), (1175, 120), (1568, 250)],
    "safe": [(1319, 90), (1760, 140)],
    "win": [(1047, 120), (1319, 120), (1568, 120), (2093, 350)],
    "lose": [(523, 200), (0, 40), (392, 200), (0, 40), (262, 450)],
}

servo = PWM(Pin(SERVO_PIN), freq=50)     # one pulse every 20 ms
piezo = PWM(Pin(PIEZO_PIN))
piezo.duty_u16(0)
led = Pin(LED_PIN, Pin.OUT, value=0)
button = Pin(BUTTON_PIN, Pin.IN, Pin.PULL_UP)
pixel = neopixel.NeoPixel(Pin(RGB_PIN), 1)
tone_timer = Timer(0)


def set_angle(deg):
    deg = max(0, min(180, deg))
    pulse_us = MIN_PULSE_US + (MAX_PULSE_US - MIN_PULSE_US) * deg / 180
    servo.duty_u16(int(pulse_us * 65535 / 20000))


def silence(_=None):
    piezo.duty_u16(0)


def tone(freq, ms):
    # Starts the tone and returns at once; a one-shot timer switches it off.
    piezo.freq(int(freq))
    piezo.duty_u16(VOLUME_DUTY)
    tone_timer.init(mode=Timer.ONE_SHOT, period=int(ms), callback=silence)


def melody(name):
    for freq, ms in MELODIES.get(name, []):
        if freq:
            piezo.freq(freq)
            piezo.duty_u16(VOLUME_DUTY)
        else:
            silence()
        time.sleep_ms(ms)
        silence()
        time.sleep_ms(20)


def colour(r, g, b):
    pixel[0] = (r, g, b)
    pixel.write()


def handle(line):
    parts = line.split()
    cmd = parts[0].upper()
    try:
        if cmd == "S":
            set_angle(float(parts[1]))
        elif cmd == "T":
            tone(float(parts[1]), float(parts[2]))
        elif cmd == "L":
            led.value(1 if parts[1] == "1" else 0)
        elif cmd == "C":
            colour(int(parts[1]), int(parts[2]), int(parts[3]))
        elif cmd == "M":
            melody(parts[1])
        elif cmd == "P":
            print("PONG")
        else:
            print("ERR unknown command: " + line)
    except (IndexError, ValueError):
        print("ERR bad command: " + line)


def run():
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    buf = ""
    last_btn = 1
    last_change = time.ticks_ms()
    colour(0, 0, 30)                     # blue = ready
    print("READY")
    try:
        while True:
            if poll.poll(10):            # a character from the laptop?
                ch = sys.stdin.read(1)
                if ch in "\r\n":
                    if buf.strip():
                        handle(buf.strip())
                    buf = ""
                else:
                    buf += ch
            b = button.value()           # start button, debounced
            if b != last_btn and time.ticks_diff(time.ticks_ms(), last_change) > 50:
                last_change = time.ticks_ms()
                last_btn = b
                if b == 0:
                    print("BTN")
    except KeyboardInterrupt:
        pass
    finally:
        silence()
        led.value(0)
        colour(0, 0, 0)


run()
