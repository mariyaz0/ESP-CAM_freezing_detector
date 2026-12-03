# cat_box_rgb.py  -  The CAT for the cheese game, with an external RGB light.
#                    Runs on the MAIN ESP32-S3 board (not the camera).
# =============================================================================
# WHAT IT DOES
#   Everything cat_box.py does (servo cat head, piezo, red LED, start button,
#   the board's own RGB LED), plus:
#     - an external RGB light shows the same colour as the built-in one
#     - a new command F makes the light blink (used when the mouse eats cheese)
#   The colours come from laptop\cat_cheese_web.py:
#     green  = the cat sleeps, just play          red    = the cat turns / watches / peeks
#     yellow = the warning beep (cat threat)      yellow blink = cheese eaten
#     blue   = waiting for START
#
# COMMANDS (one per line, sent by the laptop)
#   S 110          servo to 110 degrees
#   T 2800 800     tone of 2800 Hz for 800 ms (returns at once)
#   L 1 / L 0      red LED on / off
#   C 0 40 0       light colour (red green blue, 0-255)
#   F 60 50 0 120 2   blink this colour 2 times, 120 ms on / 120 ms off, then back
#   M start / M win / M lose / M safe    a short melody (blocks while it plays)
#   P              ping: answers PONG
#   It prints READY when it starts and BTN when the start button is pressed.
#
# WIRING (same as cat_box.py, plus the RGB light)
#   GPIO21 --- servo orange; servo red and brown to the 5 V module, grounds joined
#   GPIO7  ---[ 100 ohm ]--- piezo --- GND
#   GPIO5  ---[ 220-330 ohm ]--- red LED --- GND
#   GPIO4  --- button --- GND
#   GPIO48     the board's own RGB LED (nothing to wire)
#   RGB_TYPE = "led": a 4-leg RGB LED, the longest leg is the common one
#     GPIO15 ---[ 220-330 ohm ]--- red leg
#     GPIO16 ---[ 220-330 ohm ]--- green leg
#     GPIO17 ---[ 220-330 ohm ]--- blue leg
#     common leg --- GND (common cathode)  or  --- 3V3 (common anode: COMMON_ANODE = True)
#   RGB_TYPE = "strip": a WS2812 / NeoPixel strip or ring
#     DIN ---[ 330 ohm ]--- GPIO15,  5V --- 5 V of the power module,  GND --- GND
#
# TEST IT ALONE
#   MicroPico: Run current file, then type e.g.  C 0 40 0   or   F 60 50 0 120 3
# =============================================================================

SERVO_PIN = 21
PIEZO_PIN = 7
LED_PIN = 5
BUTTON_PIN = 4
RGB_PIN = 48             # the board's own RGB LED
MIN_PULSE_US = 500       # pulse the servo reads as 0 degrees
MAX_PULSE_US = 2500      # pulse the servo reads as 180 degrees
VOLUME_DUTY = 32768      # 50 % duty = loudest square wave

RGB_TYPE = "led"         # "led" = 4-leg RGB LED, "strip" = WS2812 strip/ring, "none" = built-in only
LED_PINS = (17, 16, 15)  # red, green, blue legs: GPIO17 = red leg, GPIO15 = blue leg (as wired on 3 Dec)
COMMON_ANODE = False     # True if the common leg goes to 3V3 instead of GND
LED_BRIGHTNESS = 1.0     # 0-1 for the 4-leg LED
STRIP_PIN = 15
STRIP_N = 8              # number of LEDs on the strip/ring
STRIP_GAIN = 3           # the game sends dim values (up to ~60); the strip shows them x3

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
flash_timer = Timer(1)

rgb_leds = []
strip = None
if RGB_TYPE == "led":
    for p in LED_PINS:
        pwm = PWM(Pin(p))
        pwm.freq(1000)
        pwm.duty_u16(65535 if COMMON_ANODE else 0)    # off
        rgb_leds.append(pwm)
elif RGB_TYPE == "strip":
    strip = neopixel.NeoPixel(Pin(STRIP_PIN), STRIP_N)

base = (0, 0, 0)         # the colour of the last C command
flash_col = (0, 0, 0)
flash_left = 0
flash_on = False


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


def show(r, g, b):
    # Puts one colour on the built-in LED and on the external light.
    pixel[0] = (r, g, b)
    pixel.write()
    if rgb_leds:
        m = max(r, g, b)
        for pwm, v in zip(rgb_leds, (r, g, b)):
            # full brightness with the same hue: the strongest channel = 100 %
            d = int(65535 * LED_BRIGHTNESS * v / m) if m else 0
            pwm.duty_u16(65535 - d if COMMON_ANODE else d)
    elif strip is not None:
        strip.fill((min(255, r * STRIP_GAIN), min(255, g * STRIP_GAIN), min(255, b * STRIP_GAIN)))
        strip.write()


def colour(r, g, b):
    # C command: the new steady colour. Stops a blink that is still running.
    global base, flash_left
    base = (r, g, b)
    flash_left = 0
    flash_timer.deinit()
    show(r, g, b)


def flash_step(_):
    # Timer callback: switch between the blink colour and the steady colour.
    global flash_left, flash_on
    flash_left -= 1
    if flash_left <= 0:
        flash_timer.deinit()
        show(*base)
        return
    flash_on = not flash_on
    show(*(flash_col if flash_on else base))


def blink(r, g, b, ms, count):
    # F command: blink count times (ms on, ms off), then back to the steady colour.
    global flash_col, flash_left, flash_on
    flash_timer.deinit()
    flash_col = (r, g, b)
    flash_left = 2 * count
    flash_on = True
    show(r, g, b)
    flash_timer.init(mode=Timer.PERIODIC, period=int(ms), callback=flash_step)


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
        elif cmd == "F":
            blink(int(parts[1]), int(parts[2]), int(parts[3]),
                  int(parts[4]) if len(parts) > 4 else 120, int(parts[5]) if len(parts) > 5 else 2)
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
        flash_timer.deinit()
        silence()
        led.value(0)
        colour(0, 0, 0)


run()
