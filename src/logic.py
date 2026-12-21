from constants import *


def set_baud(baud_text: str) -> str:
    """
    Change the speed of the serial link to the PC and return a message saying what
    happened. Stays in effect until the Pico restarts.

    Arguments:
        baud_text - The new baud rate, as text, e.g. "9600".
    """
    try:
        baud = int(baud_text)
    except ValueError:
        return f"ERROR: '{baud_text}' is not a baud rate"
    if baud <= 0:
        return f"ERROR: '{baud_text}' is not a baud rate"
    UART.init(baudrate=baud)
    UART.read()     # discard anything received at the old speed
    return f"Baud rate set to {baud}"

def handle_control(cmd: str) -> str:
    """
    Carry out a control message from the Bluetooth client (see IAC in constants.py) and
    return the reply for it. Nothing is sent to the PC.

    Arguments:
        cmd - The message, e.g. "baud 9600".
    """
    parts = cmd.split()
    if len(parts) == 2 and parts[0] == "baud":
        return set_baud(parts[1])
    return f"ERROR: unknown control command '{cmd}'"


class ClientStream:
    """
    Splits the bytes from the Bluetooth client into data for the PC and control messages
    for the Pico (see IAC in constants.py). Keeps its place between calls, so a message
    split across two Bluetooth packets is still understood.
    """

    _DATA = 0
    _AFTER_IAC = 1
    _CONTROL = 2
    _MAX_CONTROL = 64       # a longer control message is garbage; drop it

    def __init__(self):
        self._state = self._DATA
        self._control = bytearray()

    def feed(self, data: bytes) -> list:
        """
        Return what `data` contains, in order, as ("data", bytes) and ("control", str) items.

        Arguments:
            data - Bytes received from the client.
        """
        if self._state == self._DATA and data.find(b"\xff") < 0:
            return [("data", data)]     # the usual case: plain typing

        items = []
        out = bytearray()
        for byte in data:
            if self._state == self._DATA:
                if byte == IAC:
                    self._state = self._AFTER_IAC
                else:
                    out.append(byte)
            elif self._state == self._AFTER_IAC:
                if byte == IAC:
                    out.append(IAC)
                    self._state = self._DATA
                elif byte == IAC_CONTROL:
                    if out:
                        items.append(("data", bytes(out)))
                        out = bytearray()
                    self._control = bytearray()
                    self._state = self._CONTROL
                else:
                    self._state = self._DATA     # unknown: ignore
            else:
                if byte == 10:
                    items.append(("control", bytes(self._control).decode()))
                    self._state = self._DATA
                elif len(self._control) < self._MAX_CONTROL:
                    self._control.append(byte)
                else:
                    self._state = self._DATA
        if out:
            items.append(("data", bytes(out)))
        return items


def encode_for_client(data: bytes) -> bytes:
    """
    Prepare serial output for the client: double any 0xFF so it isn't taken as a control
    message.

    Arguments:
        data - Bytes received from the PC's serial port.
    """
    return data.replace(b"\xff", b"\xff\xff")


def encode_control_reply(text: str) -> bytes:
    """
    Wrap the answer to a control message for the client.

    Arguments:
        text - The answer, e.g. "Baud rate set to 9600".
    """
    return bytes((IAC, IAC_CONTROL)) + text.encode() + b"\n"
