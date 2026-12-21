"""
What the terminal (pico_terminal_ble.py) and the connection to the Pico (pico_link.py)
both need: the device's name, and the format of the bytes sent between PC and Pico.

Bytes pass straight through between Bluetooth and the PC's serial port. 0xFF (which
keyboards and UTF-8 text never produce) marks a message for the Pico itself, as in Telnet:
    0xFF 0xFF          a real 0xFF data byte
    0xFF 'C' text \n   a control message, e.g. "baud 9600"; the Pico replies the same way
"""

DEFAULT_NAME = "PicoSerial"     # must match the default "name" in the Pico's constants.py
DEVICE_LABEL = "PicoBLE-232"    # what the device is called in messages
MAX_NAME_BYTES = 26             # must match the name check in the Pico's settings.py
IAC = 0xFF                      # must match IAC in the Pico's constants.py
IAC_CONTROL = 0x43              # must match IAC_CONTROL in the Pico's constants.py


def encode_keys(data: bytes) -> bytes:
    """Double any 0xFF in typed bytes, so the Pico doesn't take it as a control message."""
    return data.replace(bytes([IAC]), bytes([IAC, IAC]))

def encode_control(text: str) -> bytes:
    """Wrap a control message for the Pico, e.g. "baud 9600"."""
    return bytes([IAC, IAC_CONTROL]) + text.encode() + b"\n"
