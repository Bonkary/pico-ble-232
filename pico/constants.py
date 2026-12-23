from machine import (
    Pin, RTC, 
    UART as _UART)
from settings import load_settings

# What settings.json starts out with; edit the file on the Pico to change them.
DEFAULT_SETTINGS = {
    "name": "BLE232",   # the Bluetooth name to connect to; 26 characters at most
    "baud": 115200,         # the serial link to the PC; match the other system
}
SETTINGS = load_settings(DEFAULT_SETTINGS)
BLE_NAME = SETTINGS["name"]

# Bytes pass straight through between Bluetooth and the serial port. 0xFF (which keyboards
# and UTF-8 text never produce) marks a message for the Pico itself, as in Telnet:
#   0xFF 0xFF          a real 0xFF data byte
#   0xFF 'C' text \n   a control message, e.g. "baud 9600"; the Pico replies the same way
IAC = 0xFF
IAC_CONTROL = 0x43          # 'C'
VERSION_FILE = "VERSION.txt"    # the installed version, for --update in the terminal
RESTART_DELAY_MS = 500          # after an update, wait this long (to send the reply) before restarting
# A marker in the Bluetooth broadcast, so the terminal can tell this adapter apart from
# other devices without knowing its name: manufacturer-specific data (see adapter_marker in
# logic.py) holding the company ID, the magic bytes, the firmware version and a unit ID.
MARKER_COMPANY_ID = 0xFFFF  # the Bluetooth SIG's ID for testing/internal use: no company's
MARKER_MAGIC = b"B232"
REPO_URL = "https://github.com/Bonkary/pico-ble-232"    # shown at startup: where to get the terminal app
STREAM_BATCH_MS = 3         # wait this long after serial data arrives, to send more of it per packet

### HARDWARE ###
UART_BAUD = SETTINGS["baud"]
UART = _UART(0, baudrate=UART_BAUD, tx=Pin(16), rx=Pin(17), rxbuf=8192)  # TX = GP16 (pin 21), RX = GP17 (pin 22)
LED = Pin("LED", Pin.OUT)  # the Pico W's on-board LED: blinks while waiting for a Bluetooth client, lit while one is connected
LED_BLINK_MS = 500         # how long the LED stays on, then off, while blinking
