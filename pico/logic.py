from constants import *
import os
from machine import Timer, reset
from ubinascii import a2b_base64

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
    if parts == ["version"]:
        return read_version()
    if parts and parts[0] in UPDATER_COMMANDS:
        return UPDATER.handle(parts)
    return f"ERROR: unknown control command '{cmd}'"

def read_version() -> str:
    """Return the version in VERSION_FILE, or "0" if there is none."""
    try:
        with open(VERSION_FILE) as versionFile:
            version = versionFile.read().strip()
    except OSError:
        version = ""
    return version or "0"

class Updater:
    """
    Receives new program files from the client (user/update.py) and swaps them in.

    Each file is written to "<name>.new" first; only "commit" replaces the real files, so
    an update that stops part way leaves the current program untouched. The commands:
        fbegin          forget any earlier, unfinished update
        fopen NAME      start receiving the file NAME
        fdata BASE64    append to it
        fclose          finish it
        commit          replace every received file, then restart
    """

    def __init__(self):
        self._file = None       # the open "<name>.new" file
        self._fileName = None   # the name it will get on commit
        self._received = []     # names of the files received completely, in order
        self._restartTimer = None   # kept here so it isn't garbage collected before it fires

    def handle(self, parts: list) -> str:
        """
        Carry out one updater command and return the reply.

        Arguments:
            parts - The command split into words, e.g. ["fopen", "main.py"].
        """
        command = parts[0]
        try:
            if command == "fbegin" and len(parts) == 1:
                self._close()
                self._received = []
            elif command == "fopen" and len(parts) == 2:
                name = parts[1]
                if not self._valid_name(name):
                    return f"ERROR: bad file name '{name}'"
                self._close()
                self._file = open(name + ".new", "wb")
                self._fileName = name
            elif command == "fdata" and len(parts) == 2:
                if self._file is None:
                    return "ERROR: no file open"
                self._file.write(a2b_base64(parts[1]))
            elif command == "fclose" and len(parts) == 1:
                if self._file is None:
                    return "ERROR: no file open"
                self._close()
                if self._fileName not in self._received:
                    self._received.append(self._fileName)
            elif command == "commit" and len(parts) == 1:
                return self._commit()
            else:
                return f"ERROR: bad updater command '{' '.join(parts)}'"
        except Exception as e:
            self._close()
            return f"ERROR: {command} failed: {e}"
        return "OK"

    def _valid_name(self, name: str) -> bool:
        """Only plain file names in the top folder, and not hidden ones."""
        if not name or len(name) > 32 or name[0] == ".":
            return False
        for char in name:
            if not (char.isalpha() or char.isdigit() or char in "._-"):
                return False
        return True

    def _close(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    def _commit(self) -> str:
        if self._file is not None:
            return "ERROR: a file is still open"
        if not self._received:
            return "ERROR: no files received"
        for name in self._received:
            try:
                os.remove(name)
            except OSError:
                pass        # a file this version didn't have
            os.rename(name + ".new", name)
        count = len(self._received)
        self._received = []
        # Restart a moment from now, once this reply has gone out, to run the new files.
        self._restartTimer = Timer(period=RESTART_DELAY_MS, mode=Timer.ONE_SHOT, callback=lambda _: reset())
        return f"OK: updated {count} files, restarting"

UPDATER_COMMANDS = ("fbegin", "fopen", "fdata", "fclose", "commit")
UPDATER = Updater()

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

class ClientStream:
    """
    Splits the bytes from the Bluetooth client into data for the PC and control messages
    for the Pico (see IAC in constants.py). Keeps its place between calls, so a message
    split across two Bluetooth packets is still understood.
    """

    _DATA = 0
    _AFTER_IAC = 1
    _CONTROL = 2
    _MAX_CONTROL = 400      # a longer control message is garbage; drop it (fdata needs ~330)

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

